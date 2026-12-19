"""Storages (18.0.11.0.0): the folders new photos are proposed from.

A storage is a folder that a check reads, at the frequency it is given, to propose the photos
it has never seen in To consider. Two kinds for now:

* Nextcloud: a folder of the person's own Nextcloud, read with their connection (the
  ``bf_nextcloud_browser`` module: Login Flow, an app password per person). Checked by Odoo
  itself, every few minutes, as soon as it is due.
* Server script: a folder a script of the server reads by itself (the household's Events
  folder, with rules of its own). The script registers it, asks whether it is due, and says
  what it found; Odoo only keeps its frequency and its last result.
* WebDAV and SFTP (18.0.13.0.0): a folder on another server, another Nextcloud most often. Read
  only; a photo kept from there is copied into the household's Nextcloud (see photo_remote).

A photo is known by its file id in its storage (it survives a rename or a move), then by the
SHA-1 of its content: the same photo in two storages, or twice in one, is proposed once.
Nextcloud gives the SHA-1 of most files (the desktop and phone clients send it); the others
are read once to compute it.
"""
import base64
import hashlib
import json
import logging
import posixpath
import re
import time
import xml.etree.ElementTree as ET
from datetime import datetime, timedelta, timezone
from urllib.parse import quote, unquote, urlsplit
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

import requests

from odoo import _, api, fields, models
from odoo.exceptions import AccessError, UserError, ValidationError
from odoo.tools import SQL

from . import photo_remote
from .bf_photo_contribution import PLATFORMS, clean_filename
from .photo_remote import REMOTE_KINDS, RemoteRefused

_logger = logging.getLogger(__name__)

KINDS = [
    ("nextcloud", "Nextcloud (my connection)"),
    ("webdav", "Another Nextcloud (WebDAV)"),
    ("sftp", "SFTP server"),
    ("script", "Server script"),
]
INTERVAL_TYPES = [("minutes", "Minutes"), ("hours", "Hours"), ("days", "Days"), ("weeks", "Weeks")]
INTERVAL_MINUTES = {"minutes": 1, "hours": 60, "days": 1440, "weeks": 10080}
# The check of a storage runs every 5 minutes; a script's every 15: no storage more often.
MIN_MINUTES = 15
# a check is due this much before its time: the crons tick at the frequency itself, and a check
# counted from the end of the last one would otherwise wait one tick more (15 min read every 30)
EARLY = timedelta(minutes=2)
FIRST_SCAN = [
    ("propose", "Propose them in To consider"),
    ("archive", "Set them aside and archive them: only the photos added later are proposed"),
]
PHOTO_RE = re.compile(r"\.(jpe?g|heic|heif|png|webp)$", re.IGNORECASE)
# Photos found new in one check, past which nothing is proposed until the person says so: a
# reorganised folder, or a storage pointed at the wrong place, would flood To consider.
GUARD = 2000
# Photos created per check and per storage (each with its preview); the rest at the next run.
PER_RUN = 300
# A server often runs one cron worker, killed at limit_time_real (1200 s is common): a check stops
# taking photos after SCAN_SECONDS (the rest is its backlog, read at the next tick), and a cron run
# starts no storage after CRON_SECONDS
SCAN_SECONDS = 240
SCAN_AT_LEAST = 25
# Reads failing one after another: the server refuses them all, the check stops there
UNREAD_STOP = 5
# ... but never past this, whatever was read: a slow server (200 MB a photo) holds the cron worker
SCAN_MAX_SECONDS = 2 * SCAN_SECONDS
CRON_SECONDS = 600
# Set aside and archived without preview: cheap, many per run.
ARCHIVE_PER_RUN = 5000
# A file without a SHA-1 in Nextcloud is read to compute it, up to this size.
HASH_MAX_BYTES = 200 * 1024 ** 2
TIMEOUT = 60
LIST_TIMEOUT = 900
# A capture time in a file name: 20261202_190910 (Pixel, most phones and cameras).
NAME_TIME = re.compile(r"(20\d{6})[_-]?(\d{6})")
# The place a file name carries after two underscores: PXL_20261202_190910476__Lakeside.jpg
NAME_PLACE = re.compile(r"__([^._]+)")
SHA1_RE = re.compile(r"^[0-9a-f]{40}$")
OC = "{http://owncloud.org/ns}"
NC = "{http://nextcloud.org/ns}"
LIST_BODY = (
    '<?xml version="1.0"?><d:propfind xmlns:d="DAV:" xmlns:oc="http://owncloud.org/ns" '
    'xmlns:nc="http://nextcloud.org/ns"><d:prop><d:resourcetype/><d:getcontentlength/><oc:fileid/>'
    "<oc:checksums/><nc:metadata-photos-original_date_time/><nc:metadata-photos-gps/>"
    "<nc:metadata-photos-size/></d:prop></d:propfind>"
)
SERVICE_USER_PARAM = "bf_photos.nc_user"


# A storage could not be read: its message is shown on the storage. One exception for every kind.
NcStorageError = RemoteRefused


def clean_folder(path):
    """An absolute folder path, normalised, or False. `..` and control characters refused."""
    path = (path or "").strip()
    if not path or any(ord(c) < 32 for c in path) or "\\" in path:
        return False
    parts = [p for p in path.split("/") if p]
    if any(p in (".", "..") for p in parts):
        return False
    return "/" + "/".join(parts) if parts else "/"


def excluded(path, patterns):
    low = path.lower()
    return any(p in low for p in patterns)


def sha1_of(checksums):
    """The SHA-1 among Nextcloud's checksums ("SHA1:… MD5:… ADLER32:…"), or False."""
    for item in (checksums or "").split():
        kind, _sep, value = item.partition(":")
        if kind.upper() == "SHA1" and SHA1_RE.match(value.lower()):
            return value.lower()
    return False


def taken_from(name, exif_epoch, tz):
    """(instant in UTC, naive, or False ; day taken, or False).

    Nextcloud gives the EXIF time as an epoch, but reads the camera's wall clock as if it were
    UTC (measured on the household's library, 2026-12-14): the epoch is the local time of the
    place. It is read back as the person's own time zone. Without it, the time in the file name,
    as local time too.
    """
    local = None
    epoch = photo_remote.to_int(str(exif_epoch)) if exif_epoch else None
    if epoch is not None:
        try:
            local = datetime.fromtimestamp(epoch, timezone.utc).replace(tzinfo=None)
        except (OverflowError, OSError, ValueError):  # a time no camera wrote
            local = None
    else:
        m = NAME_TIME.search(name or "")
        if m:
            try:
                local = datetime.strptime(m.group(1) + m.group(2), "%Y%m%d%H%M%S")
            except ValueError:  # "20374310_101555": a number, not a date
                local = None
    if not local or not (1990 <= local.year <= 2100):
        return False, False
    instant = local.replace(tzinfo=tz).astimezone(timezone.utc).replace(tzinfo=None)
    return instant, local.date()


def position(resp):
    gps = resp.find(f".//{NC}metadata-photos-gps")
    if gps is None:
        return None
    try:
        lat, lon = float(gps.findtext("latitude")), float(gps.findtext("longitude"))
    except (TypeError, ValueError):
        return None
    if not (-90 <= lat <= 90 and -180 <= lon <= 180) or (lat == 0 and lon == 0):
        return None
    try:
        alt = round(float(gps.findtext("altitude")), 1)
    except (TypeError, ValueError):
        alt = 0.0
    if not -20000 <= alt <= 100000:  # also nan and infinity, which a server may write
        alt = 0.0
    return round(lat, 7), round(lon, 7), alt


class BfPhotoStorage(models.Model):
    _name = "bf.photo.storage"
    _description = "Photo storage"
    _order = "sequence, name, id"

    name = fields.Char(required=True)
    active = fields.Boolean(default=True)
    sequence = fields.Integer(default=10)
    kind = fields.Selection(KINDS, string="Kind", required=True, default="nextcloud")
    user_id = fields.Many2one(
        "res.users", string="Owner", required=True, index=True, readonly=True,
        default=lambda self: self.env.user, ondelete="cascade",
        help="The person whose photos these are: the storage is read with their connection.")
    path = fields.Char(
        string="Folder", required=True,
        help="The folder read, and everything under it, e.g. /Pictures/Camera.")
    nc_config = fields.Selection(
        selection="_selection_nc_config", string="Nextcloud",
        help="The Nextcloud server, read with your own connection to it.")
    platform = fields.Selection(
        PLATFORMS, required=True, default="pexels",
        help="The platform the photos of this storage are proposed for.")
    exclude = fields.Text(
        string="Leave out",
        help="One per line: a photo whose folder or name contains one of these words (case "
             "ignored) is never proposed.")
    interval_number = fields.Integer(string="Check every", required=True, default=1)
    interval_type = fields.Selection(INTERVAL_TYPES, string="Unit", required=True, default="hours")
    next_check = fields.Datetime(string="Next check", copy=False)
    last_check = fields.Datetime(string="Last check", readonly=True, copy=False)
    last_result = fields.Char(string="Last result", readonly=True, copy=False)
    last_error = fields.Char(string="Problem", readonly=True, copy=False)
    first_scan = fields.Selection(
        FIRST_SCAN, string="Photos already there", required=True, default="propose",
        help="What the first check does with the photos the folder holds already. Afterwards, "
             "every photo added to the folder is proposed.")
    first_scan_done = fields.Boolean(readonly=True, copy=False)
    force_once = fields.Boolean(
        readonly=True, copy=False,
        help="The person asked to propose them all the same, past the guard of the next check.")
    backlog = fields.Integer(
        readonly=True, copy=False,
        help="Photos found but not yet proposed: the next checks go on with them.")
    seen_duplicates = fields.Text(
        readonly=True, copy=False,
        help="File ids found to be a photo already in the register (same content): not read again.")
    service_path = fields.Char(
        string="Seen by the service account as", readonly=True, copy=False,
        help="Where the household's service account sees this folder once it is shared with it: "
             "the viewer's large previews, the downloads and the batches read it there.")
    share_id = fields.Char(readonly=True, copy=False)
    photo_count = fields.Integer(compute="_compute_photo_count", string="Photos")
    status = fields.Selection(
        [("never", "Not checked yet"), ("ok", "Up to date"), ("busy", "Catching up"),
         ("refused", "Waiting for you"), ("error", "Problem"), ("paused", "Paused")],
        compute="_compute_status")
    nextcloud_available = fields.Boolean(compute="_compute_nextcloud_available")

    # 18.0.13.0.0: a folder on another server (WebDAV, SFTP). The secrets are readable by the
    # administrators only: the owner types them in, and never reads them back.
    remote_url = fields.Char(
        string="WebDAV address",
        help="The WebDAV address of the account's files on the other server. For another Nextcloud: "
             "https://cloud.example.org/remote.php/dav/files/<user name>.")
    remote_host = fields.Char(string="Server", help="The SFTP server's name or address.")
    remote_port = fields.Integer(string="Port", default=22)
    remote_user = fields.Char(string="User name")
    remote_secret = fields.Char(string="Stored password", groups="base.group_system", copy=False)
    remote_key = fields.Text(string="Stored private key", groups="base.group_system", copy=False)
    remote_secret_input = fields.Char(
        string="Password", compute="_compute_secret_inputs", inverse="_inverse_secret_input",
        help="For another Nextcloud, an app password made for this use (Settings › Security). For an "
             "SFTP server with a private key, the key's passphrase. Saved, never shown again.")
    # a Char shown masked (password="True"): a Text field would show the key while it is pasted
    remote_key_input = fields.Char(
        string="Private key", compute="_compute_secret_inputs", inverse="_inverse_key_input",
        help="For an SFTP server: the private key, OpenSSH or PEM, pasted whole. Saved, never shown again.")
    remote_secret_set = fields.Boolean(string="Password saved", compute="_compute_secret_set")
    remote_key_set = fields.Boolean(string="Private key saved", compute="_compute_secret_set")
    host_key = fields.Char(
        string="Server key",
        help="The fingerprint of the SFTP server's key (SHA256:…), as ssh-keygen -l shows it. Nothing is "
             "sent to a server whose key is another: check it with the person who runs the server.")
    remote_verify_tls = fields.Boolean(
        string="Check the certificate", default=True,
        help="Refuse a server whose HTTPS certificate is not valid. Turn off only for a server of your "
             "own with a certificate it signed itself.")
    copy_folder = fields.Char(
        string="Copy kept photos to",
        help="The folder of the household's Nextcloud a kept photo of this storage is copied into, with "
             "the folders it had on the server. The photo on the server is never changed or deleted.")
    sftp_available = fields.Boolean(string="SFTP available", compute="_compute_sftp_available")

    _sql_constraints = [
        ("path_user_kind_unique", "unique(user_id, kind, path)", "This folder is already a storage of yours."),
    ]

    # --- definition -----------------------------------------------------------------

    @api.model
    def _selection_nc_config(self):
        if "nextcloud.document.config" not in self.env:
            return []
        configs = self.env["nextcloud.document.config"].sudo().search([])
        return [(str(c.id), c.display_name) for c in configs]

    @api.depends_context("uid")
    def _compute_nextcloud_available(self):
        available = bool(self._connected_configs())
        for rec in self:
            rec.nextcloud_available = available

    @api.model
    def _connected_configs(self):
        """The Nextcloud servers the caller is connected to (bf_nextcloud_browser), as ids."""
        if "bf.nc.user.credential" not in self.env:
            return []
        creds = self.env["bf.nc.user.credential"].sudo().search(
            [("user_id", "=", self.env.uid), ("state", "=", "connected")])
        return creds.mapped("config_id").ids

    @api.model
    def default_get(self, fields_list):
        vals = super().default_get(fields_list)
        if "nc_config" in fields_list and not vals.get("nc_config"):
            configs = self._connected_configs()
            if configs:
                vals["nc_config"] = str(configs[0])
        return vals

    def _compute_secret_inputs(self):
        for rec in self:
            rec.remote_secret_input = False
            rec.remote_key_input = False

    def _inverse_secret_input(self):
        for rec in self:
            if rec.remote_secret_input:
                rec.sudo().remote_secret = rec.remote_secret_input
        # what was typed is not kept in the cache: the form read after saving shows it empty
        self.invalidate_recordset(["remote_secret_input"])

    def _inverse_key_input(self):
        for rec in self:
            if rec.remote_key_input and rec.remote_key_input.strip():
                rec.sudo().remote_key = photo_remote.clean_private_key(rec.remote_key_input)
        self.invalidate_recordset(["remote_key_input"])

    def _compute_secret_set(self):
        for rec in self:
            secrets = rec.sudo()
            rec.remote_secret_set = bool(secrets.remote_secret)
            rec.remote_key_set = bool(secrets.remote_key)

    @api.depends("kind")  # without a dependency, a new storage's form never computes it
    def _compute_sftp_available(self):
        try:
            photo_remote.paramiko_module(self.env)
            available = True
        except RemoteRefused:
            available = False
        for rec in self:
            rec.sftp_available = available

    def action_forget_secrets(self):
        """Forget the saved password and private key (another one is typed in afterwards)."""
        # the secrets are written as superuser: the caller's right on the storage is checked first
        self.check_access("write")
        self.sudo().write({"remote_secret": False, "remote_key": False})
        return True

    def _compute_photo_count(self):
        counts = dict(self.env["bf.photo.contribution"]._read_group(
            [("storage_id", "in", self.ids)], ["storage_id"], ["__count"]))
        for rec in self:
            rec.photo_count = counts.get(rec, 0)

    @api.depends("active", "last_check", "last_error", "backlog", "force_once")
    def _compute_status(self):
        for rec in self:
            if not rec.active:
                rec.status = "paused"
            elif rec.last_error and rec.backlog and not rec.force_once:
                rec.status = "refused"
            elif rec.last_error:
                rec.status = "error"
            elif rec.backlog:
                rec.status = "busy"
            elif rec.last_check:
                rec.status = "ok"
            else:
                rec.status = "never"

    def _interval(self):
        self.ensure_one()
        return timedelta(minutes=self.interval_number * INTERVAL_MINUTES[self.interval_type])

    @api.constrains("interval_number", "interval_type")
    def _check_interval(self):
        for rec in self:
            if rec.interval_number < 1 or rec._interval() < timedelta(minutes=MIN_MINUTES):
                raise ValidationError(_("A storage is checked at most every %s minutes.", MIN_MINUTES))

    @api.constrains("path")
    def _check_path(self):
        for rec in self:
            if clean_folder(rec.path) != rec.path:
                raise ValidationError(_("A folder starts with / and has no .. in it: %s", rec.path))

    @api.constrains("kind", "nc_config", "remote_url", "remote_host", "remote_port", "remote_user", "copy_folder")
    def _check_kind(self):
        for rec in self:
            if rec.kind == "nextcloud" and not rec.nc_config:
                raise ValidationError(_("Choose the Nextcloud this folder is in."))
            if rec.kind == "webdav":
                parts = urlsplit(rec.remote_url or "")
                if parts.scheme not in ("https", "http") or not parts.hostname:
                    raise ValidationError(_("The WebDAV address starts with https:// and names a server."))
                if parts.username or parts.password or parts.query or parts.fragment:
                    raise ValidationError(_(
                        "The WebDAV address carries no user name, password or parameter: give them in "
                        "their own fields."))
            if rec.kind == "sftp":
                if not (rec.remote_host or "").strip() or not (0 < rec.remote_port < 65536):
                    raise ValidationError(_("Give the SFTP server's name and its port."))
            if rec.kind in REMOTE_KINDS:
                if not (rec.remote_user or "").strip():
                    raise ValidationError(_("Give the user name on the other server."))
                if not rec.copy_folder or clean_folder(rec.copy_folder) != rec.copy_folder or rec.copy_folder == "/":
                    raise ValidationError(_("Choose the folder of the household's Nextcloud kept photos are copied to."))
                if not rec._under_copy_root(rec.copy_folder):
                    # the service account writes there: never beside the household's own folders
                    raise ValidationError(_("Kept photos are copied under %s: choose a folder there.",
                                            rec._copy_root()))
                if rec._copy_folder_taken(rec.copy_folder, rec.id):
                    # two storages in one folder: one photo's copy could be taken for another's
                    raise ValidationError(_("This folder already receives the copies of another storage: choose another one."))

    @api.constrains("kind")
    def _check_sftp_available(self):
        for rec in self.filtered(lambda r: r.kind == "sftp"):
            try:
                photo_remote.paramiko_module(self.env)
            except RemoteRefused as e:
                raise ValidationError(str(e)) from e

    def _clean_vals(self, vals):
        if "path" in vals:
            vals["path"] = clean_folder(vals["path"]) or vals["path"]
        if "copy_folder" in vals and vals["copy_folder"]:
            vals["copy_folder"] = clean_folder(vals["copy_folder"]) or vals["copy_folder"]
        if vals.get("remote_url"):
            vals["remote_url"] = vals["remote_url"].strip().rstrip("/")
        if "host_key" in vals and vals["host_key"]:
            # a fingerprint is kept only in its plain form: anything else would never match
            vals["host_key"] = photo_remote.clean_fingerprint(vals["host_key"]) or vals["host_key"]
        return vals

    @api.constrains("host_key")
    def _check_host_key(self):
        for rec in self:
            if rec.host_key and photo_remote.clean_fingerprint(rec.host_key) != rec.host_key:
                raise ValidationError(_("The server key is a SHA-256 fingerprint: SHA256: followed by 43 characters."))

    @api.model
    def _copy_root(self):
        """The folder of the household's Nextcloud every copy goes under (set by the administrator)."""
        return clean_folder(self.env["ir.config_parameter"].sudo().get_param(photo_remote.COPY_ROOT_PARAM)
                            or photo_remote.DEFAULT_COPY_ROOT) or photo_remote.DEFAULT_COPY_ROOT

    def _under_copy_root(self, folder):
        """Strictly under the copy root: the root itself would mix every storage's copies."""
        root = self._copy_root().rstrip("/")
        return bool(folder) and folder.startswith(root + "/")

    def _copy_folder_taken(self, folder, exclude_id=None):
        """Is `folder` already the copy folder of another storage (anyone's, archived too)?"""
        folder = (folder or "").rstrip("/")
        return bool(self.sudo().with_context(active_test=False).search_count([
            ("id", "!=", exclude_id or 0), ("copy_folder", "in", [folder, folder + "/"])]))

    def _default_copy_folder(self, name):
        root = self._copy_root()
        leaf = "".join(c if c.isalnum() or c in " -_.'" else "-" for c in (name or "").strip()).strip(" .") or "Storage"
        folder = clean_folder(f"{root}/{leaf}")
        for n in range(2, 1000):
            if not self._copy_folder_taken(folder):
                return folder
            folder = clean_folder(f"{root}/{leaf} {n}")
        return folder

    @api.model_create_multi
    def create(self, vals_list):
        for vals in vals_list:
            self._clean_vals(vals)
            if vals.get("kind") == "script" and not self.env.context.get("bf_photos_script"):
                raise UserError(_("A server script storage is registered by its script."))
            if "user_id" in vals and vals["user_id"] != self.env.uid and not self.env.is_superuser():
                raise AccessError(_("A storage is always its owner's: you cannot make one for someone else."))
            if (vals.get("service_path") or vals.get("share_id")) and not self.env.su:
                raise AccessError(_("Only sharing the folder sets where the service account sees it."))
            if (vals.get("remote_secret") or vals.get("remote_key")) and not self.env.su:
                raise AccessError(_("A password or a key is typed in its own field."))
            if vals.get("kind") in REMOTE_KINDS and not vals.get("copy_folder"):
                vals["copy_folder"] = self._default_copy_folder(vals.get("name"))
            vals.setdefault("next_check", fields.Datetime.now())
        return super().create(vals_list)

    def write(self, vals):
        self._clean_vals(vals)
        if {"service_path", "share_id"} & set(vals) and not self.env.su:
            # where the service account sees the folder: set by the share itself, never by hand
            # (it maps the owner's paths to the service account's files)
            raise AccessError(_("Only sharing the folder sets where the service account sees it."))
        if "user_id" in vals and not self.env.is_superuser():
            raise AccessError(_("A storage cannot be handed to someone else."))
        if "kind" in vals and any(r.kind != vals["kind"] for r in self):
            raise UserError(_("The kind of a storage does not change: make another one."))
        if {"remote_secret", "remote_key"} & set(vals) and not self.env.su:
            raise AccessError(_("A password or a key is typed in its own field."))
        moving = {"path", "nc_config", "remote_url", "remote_host", "remote_port"} & set(vals)
        if moving and any(r.first_scan_done or r.photo_count for r in self):
            raise UserError(_("This storage has proposed photos already: its folder does not change. "
                              "Archive it and make another one."))
        if ("path" in vals or "nc_config" in vals) and self.filtered("service_path"):
            # the share was of the folder before: it says nothing of the new one
            res = super().write(vals)
            self.sudo().write({"service_path": False, "share_id": False})
            return res
        if {"interval_number", "interval_type"} & set(vals) and "next_check" not in vals:
            res = super().write(vals)
            # the next check follows the new frequency, from the last one (due at once if past)
            for rec in self.filtered(lambda r: r.last_check and not r.backlog):
                rec.next_check = rec.last_check + rec._interval()
            return res
        return super().write(vals)

    # --- buttons ---------------------------------------------------------------------

    def action_check_now(self):
        self.write({"next_check": fields.Datetime.now()})
        if any(r.kind != "script" for r in self):
            self.env.ref("bf_photos.cron_scan_storages")._trigger()
        message = (_("The server script reads it at its next run, within 15 minutes.")
                   if all(r.kind == "script" for r in self)
                   else _("It is read within a few minutes. Come back to see what it found."))
        return self._notify(_("Check asked"), message)

    def action_propose_anyway(self):
        """Past the guard: the photos found are proposed all the same, a batch per check."""
        self.write({"force_once": True, "last_error": False, "next_check": fields.Datetime.now()})
        if any(r.kind != "script" for r in self):
            self.env.ref("bf_photos.cron_scan_storages")._trigger()
        return self._notify(_("They will be proposed"), _("By batches of %s, at each check.", PER_RUN))

    def action_open_photos(self):
        self.ensure_one()
        return {
            "type": "ir.actions.client",
            "tag": "bf_photos.candidates_mosaic",
            "name": self.name,
            "params": {"storage_id": self.id},
        }

    def _notify(self, title, message, kind="info"):
        return {
            "type": "ir.actions.client",
            "tag": "display_notification",
            "params": {"title": title, "message": message, "type": kind,
                       "next": {"type": "ir.actions.client", "tag": "soft_reload"}},
        }

    # --- the server script's side -------------------------------------------------------

    @api.model
    def register_script_storage(self, path, name):
        """The caller's server-script storage of `path`, made the first time. What the script
        needs to know: {id, due, active, interval_minutes}."""
        path = clean_folder(path)
        if not path:
            raise UserError(_("A folder starts with /."))
        storage = self.with_context(active_test=False).search(
            [("user_id", "=", self.env.uid), ("kind", "=", "script"), ("path", "=", path)], limit=1)
        if not storage:
            storage = self.with_context(bf_photos_script=True).create({
                "name": name or posixpath.basename(path) or path, "kind": "script", "path": path,
                "interval_number": MIN_MINUTES, "interval_type": "minutes", "first_scan": "archive",
                "first_scan_done": True})
        now = fields.Datetime.now()
        return {
            "id": storage.id,
            "active": storage.active,
            "due": storage.active and (not storage.next_check or storage.next_check <= now + EARLY),
            "interval_minutes": int(storage._interval().total_seconds() // 60),
            # given back to script_done: the next check is counted from the start of this one
            "started": fields.Datetime.to_string(now),
        }

    def script_done(self, result, error=False, started=False):
        """The script read its storage: what it found (shown on the storage), and when next.

        `started`: the instant register_script_storage gave this run; the next check is counted
        from it (from now when it is missing, or not a past instant of the last day).
        """
        for rec in self:
            if rec.kind != "script" or rec.user_id != self.env.user:
                raise AccessError(_("Only the script of a storage says what it found."))
            now = fields.Datetime.now()
            try:
                start = fields.Datetime.to_datetime(started) if started else now
            except ValueError:
                start = now
            if not start or not now - timedelta(days=1) <= start <= now:
                start = now
            rec.write({"last_check": now, "next_check": start + rec._interval(),
                       "last_result": (result or "")[:500] or False, "last_error": (error or "")[:500] or False,
                       "force_once": False})
        return True

    def adopt_photos(self):
        """The caller's photos under this storage's folder that belong to no storage yet are its
        own (made before storages existed). Returns how many."""
        self.ensure_one()
        if self.user_id != self.env.user:
            raise AccessError(_("Only the owner of a storage gives it photos."))
        recs = self.env["bf.photo.contribution"].with_context(active_test=False).search([
            ("user_id", "=", self.env.uid), ("storage_id", "=", False),
            ("source_path", "=like", self.path.rstrip("/").replace("%", r"\%").replace("_", r"\_") + "/%")])
        if recs:
            # in SQL: tying a photo to its storage is not an edit of the photo. Its write date
            # stays, which the server script reads as « changed after it was trashed »
            recs.flush_recordset()
            self.env.cr.execute(SQL("UPDATE bf_photo_contribution SET storage_id = %s WHERE id IN %s",
                                    self.id, tuple(recs.ids)))
            recs.invalidate_recordset(["storage_id"])
        return len(recs)

    # --- Nextcloud -----------------------------------------------------------------------

    def _nc_cfg(self):
        """The storage's Nextcloud configuration, speaking as its owner (their connection)."""
        self.ensure_one()
        if "nextcloud.document.config" not in self.env or not self.nc_config:
            raise NcStorageError(_("The Nextcloud connection module is not installed."))
        owner = self.user_id
        cfg = self.env["nextcloud.document.config"].with_user(owner).sudo().browse(int(self.nc_config)).exists()
        if not cfg:
            raise NcStorageError(_("This Nextcloud configuration no longer exists."))
        return cfg.with_context(bf_nc_as_user=owner.id)

    def _nc_session(self):
        """(WebDAV root of the owner's files, requests session, Nextcloud base URL)."""
        cfg = self._nc_cfg()
        try:
            dav = cfg.webdav_url.rstrip("/")
            auth = cfg._get_auth()
        except Exception as e:  # noqa: BLE001 - not connected, connection revoked: said on the storage
            raise NcStorageError(str(e) or _("Connect your Nextcloud account first.")) from e
        session = requests.Session()
        session.auth = auth
        session.verify = cfg._tls_verify
        session.bf_base = cfg.nextcloud_base_url.rstrip("/")  # read once per check, not once per photo
        return dav, session, session.bf_base

    def _nc_propfind(self, session, url, depth, timeout=LIST_TIMEOUT):
        remote = getattr(session, "bf_remote", False)
        try:
            # another server never redirects the request, nor its credentials, elsewhere
            r = session.request("PROPFIND", url, headers={"Depth": depth}, data=LIST_BODY, timeout=timeout,
                                allow_redirects=not remote, stream=remote)
        except requests.RequestException as e:
            if remote:
                raise NcStorageError(_("The server did not answer: %s", type(e).__name__)) from e
            raise NcStorageError(_("Nextcloud did not answer: %s", e)) from e
        if remote:
            if 300 <= r.status_code < 400:
                raise NcStorageError(_("The server sends this folder elsewhere (%s): give the address it ends up at.",
                                       r.status_code))
            if r.status_code == 404:
                raise NcStorageError(_("This folder is not on the server: %s", unquote(urlsplit(url).path)))
            if r.status_code in (401, 403):
                raise NcStorageError(_("The server refused the user name or the password (%s).", r.status_code))
            if r.status_code != 207:
                raise NcStorageError(_("The server refused to list the folder (%s).", r.status_code))
        if r.status_code == 404:
            raise NcStorageError(_("This folder is not in your Nextcloud: %s", self.path))
        if r.status_code in (401, 403):
            raise NcStorageError(_("Nextcloud refused your connection (%s): reconnect your account.", r.status_code))
        if r.status_code != 207:
            raise NcStorageError(_("Nextcloud refused to list the folder (%s).", r.status_code))
        try:
            if remote:
                return ET.fromstring(photo_remote.bounded_body(self.env, r, photo_remote.LIST_MAX_BYTES))
            return ET.fromstring(r.content)
        except ET.ParseError as e:
            if remote:
                raise NcStorageError(_("The server's answer could not be read.")) from e
            raise NcStorageError(_("Nextcloud's answer could not be read.")) from e

    def _nc_list(self):
        """Every file under the storage's folder: [{path, fileid, sha1, size, exif, gps, ratio}].

        The folder itself at depth 1, then each of its folders at infinite depth: one listing of a
        whole tree of tens of thousands of photos would be too long for one answer.
        """
        dav, session, _base = self._nc_session()
        prefix = unquote(urlsplit(dav).path).rstrip("/")
        files, folders = [], []

        def read(root, skip):
            for resp in root.findall("{DAV:}response"):
                path = unquote(urlsplit(resp.findtext("{DAV:}href") or "").path)
                if not path.startswith(prefix + "/") and path.rstrip("/") != prefix:
                    continue
                path = path[len(prefix):] or "/"
                is_dir = resp.find(".//{DAV:}collection") is not None
                if path.rstrip("/") == skip:
                    continue
                if is_dir:
                    folders.append(path.rstrip("/"))
                    continue
                size = resp.findtext(".//{DAV:}getcontentlength") or ""
                w, h = resp.findtext(f".//{NC}metadata-photos-size/width"), resp.findtext(f".//{NC}metadata-photos-size/height")
                try:
                    ratio = int(w) / int(h)
                except (TypeError, ValueError, ZeroDivisionError):
                    ratio = 0.0
                files.append({
                    "path": path,
                    "fileid": resp.findtext(f".//{OC}fileid") or "",
                    "sha1": sha1_of(resp.findtext(f".//{OC}checksum") or ""),
                    "size": photo_remote.to_int(size) or 0,
                    "exif": resp.findtext(f".//{NC}metadata-photos-original_date_time") or "",
                    "gps": position(resp),
                    "ratio": ratio,
                })

        read(self._nc_propfind(session, dav + quote(self.path) + "/", "1", timeout=120), self.path.rstrip("/"))
        top = list(folders)
        folders.clear()
        for folder in top:
            read(self._nc_propfind(session, dav + quote(folder) + "/", "infinity"), folder)
        return files, session, dav

    # --- another server (18.0.13.0.0) ------------------------------------------------------

    def _webdav_session(self):
        """(WebDAV root of the account's files, requests session) on another server, checked."""
        self.ensure_one()
        secrets = self.sudo()
        parts = urlsplit(self.remote_url or "")
        if parts.scheme not in ("https", "http") or not parts.hostname:
            raise NcStorageError(_("The WebDAV address starts with https:// and names a server."))
        if parts.scheme == "http" and not photo_remote.private_allowed(self.env):
            raise NcStorageError(_("The WebDAV address must start with https://: the password would travel in clear."))
        photo_remote.check_host(self.env, parts.hostname, parts.port or (443 if parts.scheme == "https" else 80))
        if not secrets.remote_secret:
            raise NcStorageError(_("Give the password (an app password) of the account on the other server."))
        # every connection is checked again on the address it reached (a name may resolve
        # otherwise the second time): photo_remote.guarded_session
        session = photo_remote.guarded_session(self.env)
        session.auth = (self.remote_user or "", secrets.remote_secret)
        session.verify = bool(self.remote_verify_tls)
        session.bf_remote = True
        return self.remote_url.rstrip("/"), session

    def _webdav_walk(self, dav, session):
        """Every file under the folder on another WebDAV server, one folder at a time (Depth 1):
        a plain WebDAV server may refuse a listing of a whole tree."""
        prefix = unquote(urlsplit(dav).path).rstrip("/")
        files, todo, seen = [], [self.path.rstrip("/") or "/"], 0
        while todo:
            folder = todo.pop()
            seen += 1
            if seen > photo_remote.MAX_FOLDERS or len(files) > photo_remote.MAX_ENTRIES:
                raise NcStorageError(_(
                    "More than %(folders)s folders or %(entries)s files under this folder: choose a "
                    "narrower one.", folders=photo_remote.MAX_FOLDERS, entries=photo_remote.MAX_ENTRIES))
            root = self._nc_propfind(session, dav + quote(folder.rstrip("/")) + "/", "1", timeout=120)
            for resp in root.findall("{DAV:}response"):
                path = unquote(urlsplit(resp.findtext("{DAV:}href") or "").path)
                if not path.startswith(prefix + "/"):
                    continue  # an answer about another place is not read
                path = clean_folder(path[len(prefix):])
                if not path or path.rstrip("/") == folder.rstrip("/"):
                    continue
                if resp.find(".//{DAV:}collection") is not None:
                    if path.startswith(folder.rstrip("/") + "/"):
                        todo.append(path)
                    continue
                if not path.startswith((folder.rstrip("/") or "") + "/"):
                    continue
                size = resp.findtext(".//{DAV:}getcontentlength") or ""
                w = resp.findtext(f".//{NC}metadata-photos-size/width")
                h = resp.findtext(f".//{NC}metadata-photos-size/height")
                try:
                    ratio = int(w) / int(h)
                except (TypeError, ValueError, ZeroDivisionError):
                    ratio = 0.0
                files.append({
                    "path": path,
                    # another Nextcloud gives its file id; a plain server, the path only
                    "fileid": resp.findtext(f".//{OC}fileid") or path,
                    "sha1": sha1_of(resp.findtext(f".//{OC}checksum") or ""),
                    "size": photo_remote.to_int(size) or 0,
                    "exif": resp.findtext(f".//{NC}metadata-photos-original_date_time") or "",
                    "gps": position(resp),
                    "ratio": ratio,
                })
        return files

    def _sftp_session(self):
        self.ensure_one()
        secrets = self.sudo()
        if not (secrets.remote_secret or secrets.remote_key):
            raise NcStorageError(_("Give the password or the private key of the account on the server."))
        client, transport = photo_remote.sftp_open(
            self.env, self.remote_host.strip(), self.remote_port, self.remote_user or "",
            secrets.remote_secret, secrets.remote_key, self.host_key)
        client.bf_transport = transport
        return client

    def _list(self):
        """(files, session, dav) of the storage's folder, whatever its kind. The session is closed
        by _close_session."""
        if self.kind in REMOTE_KINDS:
            if self.kind == "webdav":
                dav, session = self._webdav_session()
            else:
                dav, session = False, self._sftp_session()
            try:
                if self.kind == "webdav":
                    return self._webdav_walk(dav, session), session, dav
                return photo_remote.sftp_walk(self.env, session, self.path), session, dav
            except BaseException:
                self._close_session(session)  # the SSH transport too
                raise
        return self._nc_list()

    @staticmethod
    def _close_session(session):
        for thing in (session, getattr(session, "bf_transport", None)):
            close = getattr(thing, "close", None)
            if close:
                try:
                    close()
                except Exception:  # noqa: BLE001 - closing what is already gone
                    pass

    def _remote_chunks(self, session, dav, path):
        """The bytes of a file on another server, by pieces."""
        if self.kind == "sftp":
            return photo_remote.sftp_chunks(session, path)
        return self._webdav_chunks(session, dav, path)

    @staticmethod
    def _webdav_chunks(session, dav, path):
        r = session.get(dav + quote(path), stream=True, timeout=photo_remote.READ_TIMEOUT, allow_redirects=False)
        try:
            if r.status_code != 200:
                raise RemoteRefused(f"HTTP {r.status_code}")
            yield from r.iter_content(photo_remote.CHUNK)
        finally:
            r.close()

    def _remote_read(self, session, dav, f):
        """{sha1, thumbnail, exif, gps} of a file on another server, read once; empty when it is
        too large to be read, None when the read failed (the photo is then proposed at a later
        check, read whole, rather than now without its SHA-1 and never read again)."""
        nothing = {"sha1": False, "thumbnail": False, "exif": "", "gps": None}
        if f["size"] > photo_remote.READ_MAX_BYTES:
            return nothing
        try:
            chunks = photo_remote.within(self._remote_chunks(session, dav, f["path"]), photo_remote.READ_SECONDS)
            return photo_remote.read_photo(chunks, f["size"])
        except Exception as e:  # noqa: BLE001 - a refused or cut read: tried again at the next check
            _logger.info("bf_photos: storage %s, %s not read: %s", self.id, f["path"], type(e).__name__)
            return None

    def _connection_lost(self, session):
        """Is the SSH connection of an SFTP storage gone (the rest of the check would fail too)?"""
        transport = getattr(session, "bf_transport", None)
        return self.kind == "sftp" and transport is not None and not transport.is_active()

    def action_test_connection(self):
        """Read the folder once, without proposing anything: says how many photos are there."""
        self.ensure_one()
        self.check_access("write")  # the owner's: it reads with the saved password
        if self.kind not in REMOTE_KINDS:
            raise UserError(_("Only a storage on another server is tested this way."))
        try:
            files, session, _dav = self._list()
            self._close_session(session)
        except NcStorageError as e:
            raise UserError(str(e)) from e
        except Exception as e:  # noqa: BLE001 - said in a word, never as a trace
            _logger.info("bf_photos: storage %s, test of the connection: %s", self.id, type(e).__name__)
            raise UserError(_("The server did not answer: %s", type(e).__name__)) from e
        photos = sum(1 for f in files if PHOTO_RE.search(f["path"]))
        return self._notify(_("Connected"), _("%(n)s photo(s) in this folder and the folders under it.", n=photos),
                            "success")

    def _nc_preview(self, fileid, size):
        """(bytes, content type) of the owner's Nextcloud preview of a file, or False."""
        try:
            _dav, session, base = self._nc_session()
            r = session.get(f"{base}/index.php/core/preview", timeout=TIMEOUT,
                            params={"fileId": fileid, "x": size, "y": size, "a": 1})
        except (NcStorageError, UserError, requests.RequestException):
            # UserError: the owner's connection refused or revoked (raised by its auth): no preview
            return False
        ctype = r.headers.get("Content-Type", "").split(";")[0].strip().lower()
        if r.status_code != 200 or ctype not in ("image/jpeg", "image/png", "image/webp"):
            return False
        return r.content, ctype

    def _nc_hash(self, session, dav, path, size):
        """The SHA-1 of a file Nextcloud has no checksum for: read once, in pieces."""
        if size > HASH_MAX_BYTES:
            return False
        digest = hashlib.sha1()  # noqa: S324 - an identity, the one Nextcloud's clients use
        try:
            with session.get(dav + quote(path), stream=True, timeout=TIMEOUT) as r:
                if r.status_code != 200:
                    return False
                for chunk in r.iter_content(1024 * 1024):
                    digest.update(chunk)
        except requests.RequestException:
            return False
        return digest.hexdigest()

    def action_share_with_service(self):
        """Share the folder, read only, with the household's service account: the viewer's large
        previews, the downloads and the batches read the photos through it."""
        self.ensure_one()
        if self.kind != "nextcloud":
            raise UserError(_("Only a Nextcloud folder is shared this way."))
        service = (self.env["ir.config_parameter"].sudo().get_param(SERVICE_USER_PARAM) or "").strip()
        if not service:
            raise UserError(_("The household's service account is not set."))
        try:
            _dav, session, base = self._nc_session()
            r = session.post(f"{base}/ocs/v2.php/apps/files_sharing/api/v1/shares", timeout=TIMEOUT,
                             headers={"OCS-APIRequest": "true", "Accept": "application/json"},
                             data={"path": self.path, "shareType": 0, "shareWith": service, "permissions": 1})
            data = r.json().get("ocs", {})
        except NcStorageError as e:
            raise UserError(str(e)) from e
        except (requests.RequestException, ValueError) as e:
            raise UserError(_("Nextcloud did not answer: %s", e)) from e
        share = data.get("data") or {}
        target = clean_folder(share.get("file_target") or "")
        if r.status_code != 200 or not target:
            raise UserError(_("Nextcloud refused the share: %s",
                              (data.get("meta") or {}).get("message") or r.status_code))
        self.sudo().write({"service_path": target, "share_id": str(share.get("id") or "")})
        return self._notify(_("Shared"), _("The service account sees it as %s.", target), "success")

    # --- the check -----------------------------------------------------------------------

    @api.model
    def _cron_scan(self, limit_storages=20):
        """Every storage Odoo reads, when it is due. One storage at a time, each committed."""
        now = fields.Datetime.now()
        due = self.sudo().search([("kind", "in", ("nextcloud", *REMOTE_KINDS)), ("active", "=", True), "|",
                                  ("next_check", "=", False), ("next_check", "<=", now + EARLY)],
                                 order="next_check", limit=limit_storages)
        t0 = time.monotonic()
        for storage in due:
            if time.monotonic() - t0 > CRON_SECONDS:
                break  # the others stay due: the next tick
            storage = storage.with_user(storage.user_id)
            # pushed back before it is read: a check killed with its worker (a listing past the
            # 1200 s) waits its turn instead of coming first, and failing first, at every tick
            storage.sudo().write({"next_check": fields.Datetime.now() + storage._interval()})
            self.env.cr.commit()
            try:
                storage._scan()
            except NcStorageError as e:
                self.env.cr.rollback()
                self.env.invalidate_all()  # the ORM's cache does not roll back with the cursor
                storage.sudo()._checked(error=str(e))
            except Exception as e:  # noqa: BLE001 - one storage must not stop the others
                self.env.cr.rollback()
                self.env.invalidate_all()
                _logger.exception("bf_photos: storage %s could not be checked", storage.id)
                storage.sudo()._checked(error=_("Unexpected problem: %s", e))
            self.env.cr.commit()

    def _checked(self, result=False, error=False, backlog=0, soon=False, **vals):
        now = fields.Datetime.now()
        self.write({"last_check": now, "last_result": result or False, "last_error": error or False,
                    "backlog": backlog, "next_check": now if soon else now + self._interval(), **vals})

    def _owner_tz(self):
        try:
            return ZoneInfo(self.user_id.tz or "UTC")
        except (ZoneInfoNotFoundError, ValueError):
            return ZoneInfo("UTC")

    def _scan(self):
        """Read the folder, propose what was never seen. Runs as the owner."""
        self.ensure_one()
        t0 = time.monotonic()
        files, session, dav = self._list()
        try:
            self._scan_files(files, session, dav, t0)
        finally:
            if self.kind in REMOTE_KINDS:
                self._close_session(session)

    def _scan_files(self, files, session, dav, t0):
        remote = self.kind in REMOTE_KINDS
        # a photo of another server is not in the household's Nextcloud until it is copied there:
        # its place on the server is kept apart, and source_path waits for the copy
        path_field = "remote_path" if remote else "source_path"
        Contribution = self.env["bf.photo.contribution"].with_context(active_test=False)
        # the storage, the place on the server and the file id are written by the scan only
        # (as superuser, for the owner it runs as): bf_photo_copy refuses them to anyone else
        Writer = Contribution.sudo()
        patterns = [p.strip().lower() for p in (self.exclude or "").splitlines() if p.strip()]
        known = Contribution.search_read([("storage_id", "=", self.id)], ["source_fileid", path_field])
        by_fid = {r["source_fileid"]: r for r in known if r["source_fileid"]}
        moved = 0
        for f in files:
            rec = by_fid.get(f["fileid"])
            if rec and rec[path_field] != f["path"]:
                Writer.browse(rec["id"]).write({path_field: f["path"],
                                                      "batch": posixpath.basename(posixpath.dirname(f["path"]))})
                moved += 1
        dupes = set(json.loads(self.seen_duplicates or "[]"))
        new = sorted((f for f in files if f["fileid"] and f["fileid"] not in by_fid and f["fileid"] not in dupes
                      and PHOTO_RE.search(f["path"]) and not excluded(f["path"], patterns)),
                     key=lambda f: f["path"])
        archive = not self.first_scan_done and self.first_scan == "archive"
        if not archive and len(new) > GUARD and not self.force_once:
            self._checked(
                result=_("%s photos found that were never proposed.", len(new)), backlog=len(new),
                error=_("More than %(guard)s new photos at once (%(n)s): nothing proposed. Was the folder "
                        "reorganised? Propose them anyway, or archive the storage.", guard=GUARD, n=len(new)))
            return
        sha_known = set(Contribution.search(
            [("user_id", "=", self.env.uid), ("platform", "=", self.platform), ("content_sha1", "!=", False)]
        ).mapped("content_sha1"))
        tz = self._owner_tz()
        made, same, refused, unread, unread_row, lost = 0, 0, 0, 0, 0, False
        batch_size = ARCHIVE_PER_RUN if archive else PER_RUN
        taken = 0
        for f in new[:batch_size]:
            elapsed = time.monotonic() - t0
            if (taken >= SCAN_AT_LEAST and elapsed > SCAN_SECONDS) or (taken and elapsed > SCAN_MAX_SECONDS):
                break  # the rest at the next tick, in this transaction's time
            taken += 1
            name = clean_filename(posixpath.basename(f["path"]))
            if not name:
                refused += 1
                dupes.add(f["fileid"])
                continue
            read = {"sha1": False, "thumbnail": False, "exif": "", "gps": None}
            if remote:
                # the listing's SHA-1 (another Nextcloud gives it) spares reading a known photo
                if not archive and not (f["sha1"] and f["sha1"] in sha_known):
                    read = self._remote_read(session, dav, f)
                    if read is None:
                        unread += 1
                        unread_row += 1
                        lost = self._connection_lost(session)
                        if lost or unread_row >= UNREAD_STOP:
                            break  # the server is gone, or refuses every read: the rest later
                        continue
                    unread_row = 0
                sha1 = f["sha1"] or read["sha1"]
            else:
                sha1 = f["sha1"] or (not archive and self._nc_hash(session, dav, f["path"], f["size"]))
            if sha1 and sha1 in sha_known:
                same += 1
                dupes.add(f["fileid"])
                continue
            instant, day = taken_from(name, f["exif"] or read["exif"], tz)
            place = NAME_PLACE.search(name)
            vals = {
                "filename": name, "platform": self.platform, "storage_id": self.id,
                "state": "dismissed" if archive else "to_consider",
                "batch": posixpath.basename(posixpath.dirname(f["path"])) or False,
                path_field: f["path"], "source_fileid": f["fileid"], "content_sha1": sha1 or False,
                "taken_at": instant, "taken_on": day,
                "location": place.group(1).replace("-", " ") if place else False,
            }
            gps = f["gps"] or read["gps"]
            if gps:
                vals.update(latitude=gps[0], longitude=gps[1], altitude=gps[2])
            if archive:
                vals["active"] = False
            elif remote:
                vals["thumbnail"] = read["thumbnail"]
            else:
                vals["thumbnail"] = self._fetch_thumbnail(session, f["fileid"])
            try:
                with self.env.cr.savepoint():
                    Writer.create(vals)
            except Exception as e:  # noqa: BLE001 - the same content, written meanwhile: left out
                _logger.info("bf_photos: %s not proposed: %s", f["path"], e)
                same += 1
                dupes.add(f["fileid"])
                continue
            if sha1:
                sha_known.add(sha1)
            made += 1
        left = len(new) - taken + unread
        parts = [_("%(n)s proposed", n=made) if not archive else _("%(n)s set aside and archived", n=made)]
        if same:
            parts.append(_("%s already in the register (same content)", same))
        if refused:
            parts.append(_("%s with a name the register refuses", refused))
        if moved:
            parts.append(_("%s moved or renamed, followed", moved))
        if left:
            parts.append(_("%s more at the next checks", left))
        error = False
        if lost:
            error = _("The connection to the server was lost while reading the photos: the rest at the next check.")
        elif unread:
            error = _("%s photo(s) could not be read on the server: tried again at the next check.", unread)
        self._checked(result=", ".join(parts), error=error, backlog=left, soon=bool(left),
                      seen_duplicates=json.dumps(sorted(dupes)) if dupes else False,
                      first_scan_done=self.first_scan_done or not left,
                      force_once=self.force_once and bool(left))

    def _fetch_thumbnail(self, session, fileid):
        base = getattr(session, "bf_base", None) or self._nc_cfg().nextcloud_base_url.rstrip("/")
        try:
            r = session.get(f"{base}/index.php/core/preview", timeout=TIMEOUT,
                            params={"fileId": fileid, "x": 256, "y": 256, "a": 1})
        except requests.RequestException:
            return False
        if r.status_code != 200 or not r.headers.get("Content-Type", "").startswith("image/"):
            return False
        return base64.b64encode(r.content)
