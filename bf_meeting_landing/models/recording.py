"""The meeting's recording on the meeting page.

The rules:

- the recording stays in Nextcloud; ticking « Show the recording » on the
  report creates a public, read-only Nextcloud share of the file, download
  hidden, with the Nextcloud connection of the person who ticks;
- the share lives until the box is unticked: unticking removes it in
  Nextcloud after the save (never before: a rollback cannot bring a link
  back), once Nextcloud has shown, before the save, that it holds that link
  for its maker; otherwise the untick is refused;
- the page shows a player, never a download button, and only to a
  recognised visitor (code, or an internal session), sensitive meeting or
  not.

Measured on a real Nextcloud: with `hideDownload`, the share's
`/s/<token>/download` answers 404, while `/public.php/dav/files/<token>/`
still serves the file in byte ranges. That second address feeds the player.
It is a brake, not a lock: whoever holds it can still save the stream.
"""

import logging
import posixpath
import re
from urllib.parse import unquote as url_unquote
from urllib.parse import urlsplit
from xml.sax.saxutils import escape as xml_escape

import requests

from odoo import _, api, fields, models
from odoo.exceptions import UserError, ValidationError

_logger = logging.getLogger(__name__)

OCS_SHARES = "/ocs/v2.php/apps/files_sharing/api/v1/shares"
# What a browser plays in a <video> or <audio> element.
PLAYABLE = {
    ".mp4": "video", ".m4v": "video", ".webm": "video", ".mov": "video",
    ".mp3": "audio", ".m4a": "audio", ".ogg": "audio", ".oga": "audio",
    ".opus": "audio", ".wav": "audio",
}
SHARE_TOKEN = re.compile(r"[A-Za-z0-9]{6,64}")


def recording_kind(path):
    """'video', 'audio' or None, from the file's extension."""
    return PLAYABLE.get(posixpath.splitext((path or "").lower())[1])


def clean_recording_path(env, path):
    """The path as Nextcloud expects it (`/folder/file.mp4`), or raise."""
    path = (path or "").strip()
    if not path:
        return ""
    if any(ord(c) < 32 for c in path) or "\\" in path:
        raise ValidationError(env._("The recording's path holds characters Nextcloud refuses."))
    path = "/" + path.lstrip("/")
    if any(part in ("..", ".") for part in path.split("/")):
        raise ValidationError(env._("The recording's path may not climb out of a folder."))
    if not recording_kind(path):
        raise ValidationError(env._(
            "The recording must be a file a browser plays: %s.",
            ", ".join(sorted(PLAYABLE))))
    return path


class MeetingRecord(models.Model):
    _inherit = "meeting.record"

    bf_recording_path = fields.Char(
        string="Recording (Nextcloud path)",
        copy=False,
        help="Path of the recording in your Nextcloud, e.g. "
             "/Recordings/Recorded Meetings/2026/2026-12-15 18-56-51 - Meeting.webm.",
    )
    bf_recording_on = fields.Boolean(
        string="Show the recording to the guests",
        copy=False,
        tracking=True,
        help="Creates a read-only Nextcloud link to the recording, download "
             "hidden, with your own Nextcloud connection. Guests watch it on "
             "the meeting page after their code, once this report is the one "
             "the page shows. Unticking removes the link in Nextcloud.",
    )
    bf_recording_url = fields.Char(groups="base.group_system", copy=False, readonly=True)
    bf_recording_share_id = fields.Integer(
        groups="base.group_system", copy=False, readonly=True)
    bf_recording_owner_id = fields.Many2one(
        "res.users", groups="base.group_system", copy=False, readonly=True,
        ondelete="set null")
    bf_recording_shared_path = fields.Char(
        groups="base.group_system", copy=False, readonly=True)
    bf_recording_live = fields.Boolean(
        string="Recording link live", compute="_compute_bf_recording_live")

    def _compute_bf_recording_live(self):
        for rec in self:
            rec.bf_recording_live = bool(rec.sudo().bf_recording_share_id)

    # ------------------------------------------------------------------
    # Life of the share: follows the box
    #
    # Removing a link in Nextcloud cannot be undone by a rollback, so it
    # happens only AFTER the commit, once Nextcloud has shown, before the
    # commit, that the link is the one Odoo made.
    # A new link is made before the commit, and dropped if the transaction
    # is rolled back.
    # ------------------------------------------------------------------
    @api.model_create_multi
    def create(self, vals_list):
        if any(vals.get("bf_recording_on") for vals in vals_list):
            self._bf_recording_not_in_import()
        records = super().create(vals_list)
        records.filtered("bf_recording_on")._bf_recording_sync()
        return records

    def write(self, vals):
        if vals.get("bf_recording_on") or (vals.get("bf_recording_path")
                                           and any(self.mapped("bf_recording_on"))):
            self._bf_recording_not_in_import()
        result = super().write(vals)
        if {"bf_recording_on", "bf_recording_path"} & set(vals):
            self._bf_recording_sync()
        return result

    def unlink(self):
        # Only what still exists (bf_meeting deletes an id already gone
        # without error), and access FIRST: the removal must never run for
        # someone who may not delete the report (super() checks too late).
        existing = self.exists()
        linked = existing.sudo().filtered("bf_recording_share_id")
        if linked:
            existing.check_access("unlink")
        removals = [rec._bf_recording_removal() for rec in existing.filtered(
            lambda r: r in linked)]
        result = super().unlink()
        for removal in removals:
            if removal:
                self.env.cr.postcommit.add(removal)
        return result

    def _bf_recording_not_in_import(self):
        """An import rolls back rows by savepoint, which runs no rollback
        hook: a link made there would outlive its row."""
        if self.env.context.get("import_file"):
            raise UserError(_(
                "Show the recording from the report's form, not through an import."))

    def _bf_recording_sync(self):
        for rec in self:
            shared = rec.sudo()
            if rec.bf_recording_on and not (rec.bf_recording_path or "").strip():
                # Ticked without a path: the box asks for the recording, so
                # look for it first.
                found = rec._bf_recording_find()
                if found:
                    super(MeetingRecord, rec).write({"bf_recording_path": found})
            wanted = clean_recording_path(self.env, rec.bf_recording_path) \
                if rec.bf_recording_on else ""
            if rec.bf_recording_on and not wanted:
                raise UserError(_(
                    "Give the path of the recording in your Nextcloud first."))
            old = bool(shared.bf_recording_share_id) and shared.bf_recording_shared_path != wanted
            if not old and (not wanted or shared.bf_recording_share_id):
                continue
            # Asked before anything changes: refused here, nothing happened.
            removal = rec._bf_recording_removal() if old else None
            if old:
                super(MeetingRecord, shared).write({
                    "bf_recording_url": False, "bf_recording_share_id": 0,
                    "bf_recording_owner_id": False, "bf_recording_shared_path": False,
                })
            if wanted:
                rec._bf_recording_publish(wanted)
            if removal:
                self.env.cr.postcommit.add(removal)
            if old and not wanted:
                rec.message_post(
                    body=_("Recording withdrawn from the meeting page: its Nextcloud "
                           "link is removed."),
                    message_type="notification", subtype_xmlid="mail.mt_note")

    # ------------------------------------------------------------------
    # Nextcloud
    # ------------------------------------------------------------------
    def _bf_recording_endpoint(self, user):
        """(base URL, auth, TLS verify) of `user`'s own Nextcloud connection.

        Never the storage configuration's account: the link must be made, and
        removed, by someone who can read the file in Nextcloud.
        """
        if "bf.nc.browser" not in self.env or "bf.nc.user.credential" not in self.env:
            raise UserError(_(
                "Showing a recording needs the Nextcloud browser "
                "(bf_nextcloud_browser) and your Nextcloud connection."))
        if not user or user.share:
            raise UserError(_("Only an internal user can publish a recording."))
        config = self._bf_recording_config(user)
        # Raises NcNotConnected (« connect your Nextcloud ») when there is none.
        auth = config._get_auth()
        return config.nextcloud_base_url.rstrip("/"), auth, config._tls_verify

    def _bf_recording_config(self, user):
        """The Nextcloud configuration, speaking as `user`'s own connection."""
        config = self.env["bf.nc.browser"].sudo()._default_config()
        if not config:
            raise UserError(_("No Nextcloud configuration is available."))
        # sudo for the system-only connection fields, under `user`'s uid: the
        # connection used is that person's (`_nc_person` checks the uid).
        return config.with_user(user).sudo().with_context(bf_nc_as_user=user.id)

    # ------------------------------------------------------------------
    # Finding the recording (« pre-fill the path »)
    #
    # Reports seldom carry a path, while the meeting processor keeps
    # the recording's exact file name and the file sits in the organizer's
    # Nextcloud (Recordings/Recorded Meetings/<year>). The path is searched
    # in the Nextcloud of whoever asks, by that exact name, never guessed
    # from `source_nc_path` (another account's path).
    # Ticking the box stays a person's choice.
    # ------------------------------------------------------------------
    def _bf_recording_names(self):
        """File names this report's recording may carry, most precise first."""
        self.ensure_one()
        names = []
        for field in ("processing_filename", "source_filename"):
            name = (self[field] or "").strip() if field in self._fields else ""
            name = posixpath.basename(name)
            if name and recording_kind(name) and name not in names:
                names.append(name)
        return names

    def _bf_recording_find(self, user=None):
        """Path of this report's recording in `user`'s own Nextcloud, or ''.
        Two files of that name and none is chosen: the one shown to the
        guests is never a guess."""
        self.ensure_one()
        user = user or self.env.user
        names = self._bf_recording_names()
        if not names:
            return ""
        if not user or user.share or "bf.nc.browser" not in self.env:
            return ""
        config = self._bf_recording_config(user)
        _endpoint, account = config._dav_search_target()
        paths = []
        for name in names:
            where = ("<d:eq><d:prop><d:displayname/></d:prop>"
                     f"<d:literal>{xml_escape(name)}</d:literal></d:eq>")
            for entry in config._webdav_search("/", where, limit=10):
                if entry.get("is_dir") or entry.get("name") != name:
                    continue
                path = self._bf_recording_path_of(entry.get("href") or "", account)
                if path and recording_kind(path) and path not in paths:
                    paths.append(path)
        if len(paths) > 1:
            raise UserError(_(
                "Several files in your Nextcloud bear this name: %s. Give the path "
                "of this meeting's recording by hand.", " ; ".join(paths)))
        return paths[0] if paths else ""

    @staticmethod
    def _bf_recording_path_of(href, account):
        """`/Recordings/…/file.webm` from a DAV href under `account`
        (`/files/<user>`), or '' when the href is elsewhere."""
        href = url_unquote(urlsplit(href).path)
        cut = href.find(account.rstrip("/") + "/")
        if cut < 0:
            return ""
        return "/" + href[cut + len(account.rstrip("/")) + 1:].lstrip("/")

    def action_bf_recording_find(self):
        """« Find in my Nextcloud »: fill the path, never tick the box."""
        self.ensure_one()
        self.check_access("write")
        path = self._bf_recording_find()
        if not path:
            raise UserError(_(
                "No recording named %s in your Nextcloud. Give its path by hand.",
                " / ".join(self._bf_recording_names()) or _("(no file name on this report)")))
        self.write({"bf_recording_path": path})
        return True

    def _bf_recording_ocs(self, endpoint, method, suffix="", data=None):
        base, auth, verify = endpoint
        try:
            return requests.request(
                method, base + OCS_SHARES + suffix,
                params={"format": "json"}, data=data,
                headers={"OCS-APIRequest": "true", "Accept": "application/json"},
                auth=auth, timeout=30, verify=verify)
        except requests.RequestException as e:
            raise UserError(_("Nextcloud cannot be reached: %s", e)) from None

    @staticmethod
    def _bf_recording_data(response):
        try:
            data = response.json()["ocs"]["data"]
        except (ValueError, KeyError, TypeError):
            return {}
        if isinstance(data, list):
            data = data[0] if data else {}
        return data if isinstance(data, dict) else {}

    def _bf_recording_publish(self, path):
        self.ensure_one()
        user = self.env.user
        endpoint = self._bf_recording_endpoint(user)
        response = self._bf_recording_ocs(endpoint, "POST", data={
            "path": path, "shareType": 3, "permissions": 1})
        data = self._bf_recording_data(response)
        if response.status_code == 404:
            raise UserError(_(
                "Your Nextcloud does not find this recording: %s. Check the path, "
                "and that the file is yours or shared with you.", path))
        share_id, token = data.get("id"), str(data.get("token") or "")
        if response.status_code != 200 or not share_id:
            raise UserError(_(
                "Nextcloud refused the link (HTTP %(status)s): %(message)s",
                status=response.status_code,
                message=self._bf_recording_message(response) or "-"))

        def drop():
            try:
                self._bf_recording_ocs(endpoint, "DELETE", "/%d" % int(share_id))
            except Exception:  # logged, never raised from a rollback hook
                _logger.exception("bf_meeting_landing: share %s of report %s not removed",
                                  share_id, self.id)

        if not SHARE_TOKEN.fullmatch(token):
            drop()
            raise UserError(_("Nextcloud answered a link Odoo does not recognise: none kept."))
        if data.get("expiration"):
            # The box promises « until unticked »: a link that dies on its own
            # would leave a dead player on the page.
            drop()
            raise UserError(_(
                "Your Nextcloud gives public links an end date (%s): the recording "
                "would vanish from the page on its own. No link was kept.",
                data.get("expiration")))
        # Download hidden, then READ BACK: a server that ignores the flag
        # would hand out a download link (measured 404 with the flag).
        try:
            update = self._bf_recording_ocs(endpoint, "PUT", "/%d" % int(share_id),
                                            data={"hideDownload": "true"})
            hidden = str(self._bf_recording_data(update).get("hide_download")) in (
                "1", "True", "true")
        except Exception:
            drop()
            raise
        if update.status_code != 200 or not hidden:
            drop()
            raise UserError(_(
                "Nextcloud did not hide the download of the recording: no link was kept."))
        # The box is ticked in THIS transaction: if it is rolled back, the
        # link must not survive in Nextcloud.
        self.env.cr.postrollback.add(drop)
        super(MeetingRecord, self.sudo()).write({
            "bf_recording_url": f"{endpoint[0]}/public.php/dav/files/{token}/",
            "bf_recording_share_id": int(share_id),
            "bf_recording_owner_id": user.id,
            "bf_recording_shared_path": path,
        })
        self.message_post(
            body=_("Recording shown on the meeting page: %s (Nextcloud link, "
                   "download hidden, made with %s's connection).", path, user.name),
            message_type="notification", subtype_xmlid="mail.mt_note")

    @staticmethod
    def _bf_recording_message(response):
        try:
            return str(response.json()["ocs"]["meta"]["message"] or "")[:300]
        except (ValueError, KeyError, TypeError):
            return ""

    def _bf_recording_removal(self):
        """Check, now, that the stored link is the one Nextcloud holds for its
        maker; return what removes it, to run after the commit.

        Raises UserError (nothing changed) when the maker's connection does
        not answer, or when Nextcloud does not show this link to the maker:
        a 404 also means « not visible to this account », and Odoo must not
        forget a link that may still be public.
        """
        self.ensure_one()
        shared = self.sudo()
        owner = shared.bf_recording_owner_id
        share_id = shared.bf_recording_share_id
        token = (shared.bf_recording_url or "").rstrip("/").rsplit("/", 1)[-1]
        if not owner:
            raise UserError(_(
                "The person who made the recording's link is gone: remove the "
                "link in Nextcloud, then an administrator uses « Forget the link »."))
        try:
            endpoint = self.with_user(owner)._bf_recording_endpoint(owner)
            response = self._bf_recording_ocs(endpoint, "GET", "/%d" % share_id)
        except UserError as e:
            raise UserError(_(
                "The recording's link was made with %(name)s's Nextcloud "
                "connection, which does not answer (%(error)s). %(name)s must "
                "reconnect, or remove the link in Nextcloud and ask an "
                "administrator to use « Forget the link ».",
                name=owner.name or "?", error=e)) from None
        if response.status_code != 200 or str(
                self._bf_recording_data(response).get("token") or "") != token:
            raise UserError(_(
                "Nextcloud does not show %(name)s the recording's link Odoo made "
                "(HTTP %(status)s): nothing was changed. If the link is gone, an "
                "administrator uses « Forget the link ».",
                name=owner.name or "?", status=response.status_code))
        report_id = self.id

        def remove():
            try:
                done = self._bf_recording_ocs(endpoint, "DELETE", "/%d" % share_id)
                if done.status_code not in (200, 404):
                    _logger.error("bf_meeting_landing: share %s of report %s NOT removed "
                                  "(HTTP %s): still public", share_id, report_id,
                                  done.status_code)
            except Exception:  # after the commit: logged, never raised
                _logger.exception("bf_meeting_landing: share %s of report %s NOT "
                                  "removed: still public", share_id, report_id)
        return remove

    def action_bf_recording_forget(self):
        """Administrators: forget a link whose maker can no longer remove it,
        after removing it by hand in Nextcloud. Nextcloud is not called."""
        if not self.env.user.has_group("base.group_system"):
            raise UserError(_("Only an administrator can forget a recording's link."))
        for rec in self:
            super(MeetingRecord, rec.sudo()).write({
                "bf_recording_on": False,
                "bf_recording_url": False, "bf_recording_share_id": 0,
                "bf_recording_owner_id": False, "bf_recording_shared_path": False,
            })
            rec.message_post(
                body=_("Recording's link forgotten by %s, without asking Nextcloud: "
                       "it must have been removed there by hand.", self.env.user.name),
                message_type="notification", subtype_xmlid="mail.mt_note")
        return True

    def _bf_recording_for_page(self):
        """What the page needs to play the recording, or None (sudo)."""
        shared = self.sudo()
        if not (shared and shared.bf_recording_on and shared.bf_recording_url):
            return None
        return {"url": shared.bf_recording_url,
                "kind": recording_kind(shared.bf_recording_shared_path) or "video"}
