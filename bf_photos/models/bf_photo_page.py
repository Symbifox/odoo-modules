import io
import logging
import posixpath
import re
import secrets
import xml.etree.ElementTree as ET
from datetime import datetime, timezone
from urllib.parse import quote, unquote, urlsplit

import requests
from PIL import Image

from odoo import SUPERUSER_ID, _, api, fields, models
from odoo.exceptions import AccessError, UserError, ValidationError

from .bf_photo_contribution import GONE_STATES, PLATFORMS, SYNCED, valid_public_url

# The service account the public pages read Nextcloud with (an app password of
# the household's account). System parameters: only an administrator reads them.
NC_USER_PARAM = "bf_photos.nc_user"
NC_PASSWORD_PARAM = "bf_photos.nc_app_password"
# The service account sees the household's folders as shares, at other paths:
# one "household path = service path" per line, e.g.
# "/Photos/Events = /Events". When set, a path outside it is not read.
MAP_PARAM = "bf_photos.nc_path_map"
# The pages answer on this host only (e.g. photos.example.com); without it, nowhere.
HOST_PARAM = "bf_photos.pages_host"
# Folders a page may show, one per line. The relay reads the household's
# Nextcloud with the service account: without this bound, a page could serve
# any file of that account.
ROOTS_PARAM = "bf_photos.page_roots"
DEFAULT_ROOTS = "/Photos\n/Documents/Pexels"
RAW_ROOT_PARAM = "bf_photos.raw_root"
DEFAULT_RAW_ROOT = "/Photos/RAW"
# A public page waits for the privacy impact assessment (EFVP) of the household.
PUBLIC_PARAM = "bf_photos.public_pages_allowed"

_logger = logging.getLogger(__name__)

PHOTO_EXT = (".jpg", ".jpeg", ".heic", ".png", ".webp")
RAW_EXT = (".dng", ".arw", ".cr2", ".cr3", ".nef", ".raf", ".orf", ".rw2", ".pef", ".srw")
SIZES = (512, 2048)
TIMEOUT = 30


def clean_path(path, roots, extensions):
    """A normalised absolute path under one of `roots` with one of `extensions`, or False."""
    path = (path or "").strip()
    if not path or any(ord(c) < 32 for c in path) or "\\" in path:
        return False
    norm = posixpath.normpath("/" + path.lstrip("/"))
    if norm != "/" + path.lstrip("/") or not norm.lower().endswith(extensions):
        return False  # "..", "//" or "./" were in the path: refused rather than rewritten
    for root in roots:
        root = "/" + root.strip().strip("/")
        if root != "/" and norm.startswith(root + "/"):
            return norm
    return False


class BfPhotoPage(models.Model):
    _name = "bf.photo.page"
    _description = "Photo page"
    _order = "write_date desc, id desc"

    name = fields.Char(required=True, translate=False)
    slug = fields.Char(
        required=True, copy=False,
        help="The page's address: photos.example.com/photos/<slug>. Letters, digits and dashes.")
    intro = fields.Text(string="Introduction")
    lang = fields.Selection(
        [("en_US", "English"), ("fr_CA", "French (Canada)")], default="en_US", required=True,
        string="Language of the page")
    visibility = fields.Selection(
        [("private", "Private link"), ("public", "Public")], default="private", required=True,
        help="Private link: only people who have the secret link see the page, and search "
             "engines are told not to index it. Public: anyone, once published.")
    published = fields.Boolean(copy=False)
    access_token = fields.Char(copy=False, readonly=True, groups="bf_photos.group_photo_pages")
    user_id = fields.Many2one(
        "res.users", string="Author", required=True, readonly=True, index=True,
        default=lambda self: self.env.user, ondelete="cascade")
    line_ids = fields.One2many("bf.photo.page.line", "page_id", string="Photos", copy=True)
    follow_platform = fields.Selection(
        PLATFORMS, string="Follows my published photos on",
        help="The page shows, by itself, every photo of yours marked Published on this platform, "
             "with its page there: a photo marked Published joins it, one sent back to another "
             "status leaves it. Photos added by hand, without a contribution, stay.")
    photo_count = fields.Integer(compute="_compute_photo_count")
    url = fields.Char(string="Address", compute="_compute_url")
    active = fields.Boolean(default=True)

    _sql_constraints = [
        ("slug_unique", "unique(slug)", "Another page already has this address."),
    ]

    @api.depends("line_ids")
    def _compute_photo_count(self):
        for page in self:
            page.photo_count = len(page.line_ids)

    @api.depends("slug", "visibility", "access_token")
    def _compute_url(self):
        host = (self.env["ir.config_parameter"].sudo().get_param(HOST_PARAM) or "").strip()
        for page in self:
            if not host or not page.slug:
                page.url = False
            elif page.visibility == "private":
                page.url = f"https://{host}/photos/s/{page.sudo().access_token}"
            else:
                page.url = f"https://{host}/photos/{page.slug}"

    @api.constrains("slug")
    def _check_slug(self):
        for page in self:
            if not re.fullmatch(r"[a-z0-9]+(?:-[a-z0-9]+)*", page.slug or "") or len(page.slug) > 80:
                raise ValidationError(_("The address takes lowercase letters, digits and single dashes: %s",
                                        page.slug))

    @api.constrains("visibility", "published")
    def _check_public_allowed(self):
        allowed = self.env["ir.config_parameter"].sudo().get_param(PUBLIC_PARAM)
        for page in self:
            if page.visibility == "public" and page.published and not allowed:
                raise ValidationError(_(
                    "Public pages are not open yet: the privacy impact assessment of the "
                    "household comes first. Share it by private link meanwhile."))

    @api.model_create_multi
    def create(self, vals_list):
        for vals in vals_list:
            if self.env.uid != SUPERUSER_ID:
                vals["user_id"] = self.env.uid
            vals["access_token"] = secrets.token_urlsafe(24)
        pages = super().create(vals_list)
        pages.filtered("follow_platform").sudo()._sync_followed()
        return pages

    def write(self, vals):
        if "user_id" in vals and self.env.uid != SUPERUSER_ID and any(
                page.user_id.id != vals["user_id"] for page in self):
            raise AccessError(_("A page cannot be handed to someone else."))
        if "access_token" in vals:
            raise AccessError(_("The secret link is changed with its button only."))
        res = super().write(vals)
        if "follow_platform" in vals:
            self.filtered("follow_platform").sudo()._sync_followed()
        return res

    def _sync_followed(self, before=None):
        """Lines of a following page = its author's photos marked Published on the platform.

        Only lines tied to a contribution of that platform are touched; a photo added by hand,
        or from another platform, stays. A photo no longer published is archived off the page,
        never deleted: its caption, order and RAW link (a live Nextcloud share) stay on record.
        A value is copied onto a line when the line has none, or still holds the photo's value
        from before the change (`before`: {contribution id: {field: old value}}): an edit made
        on the page is never overwritten. Called as superuser, by the writes that change it.
        """
        Line = self.env["bf.photo.page.line"].with_context(active_test=False)
        before = before or {}
        for page in self.filtered("follow_platform"):
            roots = page._roots()
            published = self.env["bf.photo.contribution"].search([
                ("user_id", "=", page.user_id.id), ("platform", "=", page.follow_platform),
                ("state", "=", "published"), ("nc_path", "!=", False)])
            published = published.filtered(lambda c, roots=roots: clean_path(c.nc_path, roots, PHOTO_EXT) == c.nc_path)
            tied = Line.search([("page_id", "=", page.id), ("contribution_id", "!=", False)])
            tied.filtered(lambda line, keep=published, p=page.follow_platform: line.active
                          and line.contribution_id.platform == p
                          and line.contribution_id not in keep).write({"active": False})
            by_contrib = {}
            for line in tied:
                by_contrib.setdefault(line.contribution_id.id, line)
            new = []
            for c in published:
                url = c.public_url if valid_public_url(c.public_url) else False
                line = by_contrib.get(c.id)
                if not line:
                    new.append({"page_id": page.id, "nc_path": c.nc_path, "contribution_id": c.id,
                                "caption": c.location or False, "alt_text": c.alt_text or False,
                                "public_url": url})
                    continue
                vals = {} if line.active else {"active": True}
                if line.nc_path != c.nc_path:
                    vals["nc_path"] = c.nc_path
                old = before.get(c.id, {})
                for cfield, lfield in SYNCED.items():
                    value = url if cfield == "public_url" else c[cfield]
                    if value and line[lfield] != value and (
                            not line[lfield] or (cfield in old and line[lfield] == old[cfield])):
                        vals[lfield] = value
                if vals:
                    line.write(vals)
            if new:
                Line.create(new)

    def action_new_link(self):
        """A new secret link: whoever had the old one loses the page."""
        for page in self:
            super(BfPhotoPage, page).write({"access_token": secrets.token_urlsafe(24)})
        return True

    def action_open(self):
        self.ensure_one()
        if not self.url:
            raise UserError(_("Photo pages have no address yet: the host is not set."))
        return {"type": "ir.actions.act_url", "url": self.url, "target": "new"}

    def action_refresh_from_nextcloud(self):
        self.line_ids._ensure_meta(force=True)
        return True

    def action_add_contributions(self):
        """Add the photos the author sent to the platform of the page's name: Pexels page, etc."""
        self.ensure_one()
        return {
            "type": "ir.actions.act_window",
            "res_model": "bf.photo.page.add",
            "view_mode": "form",
            "target": "new",
            "context": {"default_page_id": self.id},
        }

    # --- Nextcloud, through the service account ----------------------------

    def _nc(self):
        """(base URL, user, app password) of the household's Nextcloud, or a UserError."""
        get = self.env["ir.config_parameter"].sudo().get_param
        base = self.env["bf.photo.contribution"]._nextcloud_base()
        user, password = (get(NC_USER_PARAM) or "").strip(), get(NC_PASSWORD_PARAM) or ""
        if not (base and user and password):
            raise UserError(_("Photo pages cannot read Nextcloud yet: the service account is not set."))
        return base, user, password

    def _nc_path(self, path):
        """The household path as the service account sees it, or False when it cannot."""
        pairs = []
        for row in (self.env["ir.config_parameter"].sudo().get_param(MAP_PARAM) or "").splitlines():
            src, sep, dst = row.partition("=")
            if sep and src.strip() and dst.strip():
                pairs.append(("/" + src.strip().strip("/"), "/" + dst.strip().strip("/")))
        # 18.0.11.0.0: a storage shared with the service account (Share with the service account)
        pairs += [(st.path.rstrip("/"), st.service_path.rstrip("/")) for st in self._shared_storages()]
        if not pairs:
            return path
        src, dst = max(((s, d) for s, d in pairs if path.startswith(s + "/")),
                       key=lambda pair: len(pair[0]), default=(None, None))
        return dst + path[len(src):] if src else False

    def _roots(self):
        roots = (self.env["ir.config_parameter"].sudo().get_param(ROOTS_PARAM) or DEFAULT_ROOTS).splitlines()
        return roots + [st.path for st in self._shared_storages() if st.path not in roots]

    def _photo_owner(self):
        """Whose Nextcloud a path is in: the `bf_photos_owner` of the context, the page's owner on a
        page, else the user (sudo keeps them)."""
        owner_id = self.env.su and self.env.context.get("bf_photos_owner")  # never from a caller's RPC
        if owner_id:
            return self.env["res.users"].browse(owner_id)
        if self._name == "bf.photo.page" and len(self) == 1 and self.user_id:
            return self.user_id
        return self.env.user

    def _shared_storages(self):
        """The Nextcloud storages of the path's owner that the service account sees (shared with
        it from the storage). A storage's path is in its owner's Nextcloud: never anyone else's."""
        # a paused (archived) storage is not checked any more; its photos are still read through it
        return self.env["bf.photo.storage"].sudo().with_context(active_test=False).search(
            [("kind", "=", "nextcloud"), ("service_path", "!=", False), ("path", "!=", "/"),
             ("user_id", "=", self._photo_owner().id)])

    @api.model
    def _raw_root(self):
        return self.env["ir.config_parameter"].sudo().get_param(RAW_ROOT_PARAM) or DEFAULT_RAW_ROOT

    def _nc_meta(self, path, measure=True):
        """{fileid, taken_at, ratio} of a photo in Nextcloud, or {} when it is not found.

        Nextcloud gives the capture instant (EXIF, as a true UTC epoch) for every photo,
        and the size of JPEGs only: the ratio of the others is read on their preview.
        """
        base, user, password = self._nc()
        path = self._nc_path(path)
        if not path:
            return {}
        body = ('<?xml version="1.0"?><d:propfind xmlns:d="DAV:" xmlns:oc="http://owncloud.org/ns" '
                'xmlns:nc="http://nextcloud.org/ns"><d:prop><oc:fileid/><nc:metadata-photos-size/>'
                "<nc:metadata-photos-original_date_time/></d:prop></d:propfind>")
        r = requests.request(
            "PROPFIND", f"{base}/remote.php/dav/files/{quote(user, safe='')}{quote(path)}",
            auth=(user, password), headers={"Depth": "0"}, data=body, timeout=TIMEOUT)
        if r.status_code != 207:
            return {}
        root = ET.fromstring(r.content)
        node = root.find(".//{http://owncloud.org/ns}fileid")
        fid = node.text if node is not None and (node.text or "").isdigit() else False
        if not fid:
            return {}
        meta = {"fileid": fid, "taken_at": False, "ratio": 0.0}
        when = root.find(".//{http://nextcloud.org/ns}metadata-photos-original_date_time")
        if when is not None and (when.text or "").isdigit():
            meta["taken_at"] = datetime.fromtimestamp(int(when.text), timezone.utc).replace(tzinfo=None)
        width = root.find(".//{http://nextcloud.org/ns}metadata-photos-size/width")
        height = root.find(".//{http://nextcloud.org/ns}metadata-photos-size/height")
        try:
            meta["ratio"] = int(width.text) / int(height.text)
        except (AttributeError, TypeError, ValueError, ZeroDivisionError):
            preview = measure and self._nc_preview(fid, 512)
            if preview:
                try:
                    w, h = Image.open(io.BytesIO(preview[0])).size
                    meta["ratio"] = w / h
                except Exception as e:  # noqa: BLE001 - laid out as 3:2
                    _logger.info("bf_photos: shape of file %s unreadable: %s", fid, e)
        return meta

    @api.model
    def _nc_sizes(self, paths):
        """{household path: size in bytes} of the files of `paths` found in Nextcloud.

        One PROPFIND per folder (Depth 1) rather than one per file: a selection of a few
        hundred photos lives in a handful of event folders. A path the service account
        cannot see, or a file that is not there, is left out.
        """
        base, user, password = self._nc()
        dav = f"/remote.php/dav/files/{quote(user, safe='')}"
        # the hrefs carry the path of a Nextcloud served below the root of its host, if it is
        prefix = unquote(urlsplit(base).path.rstrip("/") + dav)
        by_folder = {}
        for path in set(paths):
            mapped = self._nc_path(path)
            if mapped:
                by_folder.setdefault(posixpath.dirname(mapped), {})[mapped] = path
        body = ('<?xml version="1.0"?><d:propfind xmlns:d="DAV:"><d:prop><d:getcontentlength/>'
                "</d:prop></d:propfind>")
        sizes = {}
        for folder, wanted in by_folder.items():
            try:
                r = requests.request("PROPFIND", f"{base}{dav}{quote(folder)}/", auth=(user, password),
                                     headers={"Depth": "1"}, data=body, timeout=TIMEOUT)
            except requests.RequestException:
                continue
            if r.status_code != 207:
                continue
            try:
                root = ET.fromstring(r.content)
            except ET.ParseError:
                continue
            for resp in root.findall("{DAV:}response"):
                href = resp.findtext("{DAV:}href") or ""
                length = resp.findtext(".//{DAV:}getcontentlength") or ""
                mapped = unquote(urlsplit(href).path).removeprefix(prefix)
                if mapped in wanted and length.isdigit():
                    sizes[wanted[mapped]] = int(length)
        return sizes

    def _nc_dav_url(self, path):
        """(WebDAV URL of a household path for the service account, auth), or (False, False)."""
        base, user, password = self._nc()
        mapped = self._nc_path(path)
        if not mapped:
            return False, False
        return f"{base}/remote.php/dav/files/{quote(user, safe='')}{quote(mapped)}", (user, password)

    def _nc_preview(self, fileid, size):
        """(bytes, content type) of Nextcloud's preview of a file: re-encoded, without metadata."""
        base, user, password = self._nc()
        try:
            r = requests.get(f"{base}/index.php/core/preview", auth=(user, password), timeout=TIMEOUT,
                             params={"fileId": fileid, "x": size, "y": size, "a": 1})
        except requests.RequestException:
            return False
        ctype = r.headers.get("Content-Type", "").split(";")[0].strip().lower()
        if r.status_code != 200 or ctype not in ("image/jpeg", "image/png", "image/webp"):
            return False
        return r.content, ctype


class BfPhotoPageLine(models.Model):
    _name = "bf.photo.page.line"
    _description = "Photo of a page"
    _order = "sequence, id"

    page_id = fields.Many2one("bf.photo.page", required=True, ondelete="cascade", index=True)
    user_id = fields.Many2one(related="page_id.user_id", store=True, index=True)
    sequence = fields.Integer(default=10)
    nc_path = fields.Char(
        string="Photo in Nextcloud", required=True,
        help="Path of the photo in your Nextcloud files. The page shows Nextcloud's preview of it, "
             "without its metadata; the file itself is never served.")
    nc_fileid = fields.Char(readonly=True, copy=False)
    taken_at = fields.Datetime(string="Taken at", readonly=True, copy=False,
                               help="Capture instant, read in Nextcloud (EXIF).")
    ratio = fields.Float(readonly=True, copy=False, digits=(6, 4))
    caption = fields.Char()
    alt_text = fields.Text(string="Alt text")
    public_url = fields.Char(string="Page on a platform", help="E.g. the photo's page on Pexels.")
    contribution_id = fields.Many2one("bf.photo.contribution", ondelete="set null")
    active = fields.Boolean(
        default=True,
        help="Archived by a page that follows published photos when its photo is no longer "
             "published: off the page, with its caption and RAW link kept, back if it is again.")
    raw_path = fields.Char(
        string="RAW in Nextcloud",
        help="Path of the RAW kept for this photo (DNG and the like). Its link is permanent and "
             "anyone who has it downloads the file as it is, location included.")
    raw_url = fields.Char(string="RAW link", readonly=True, copy=False)

    @api.constrains("nc_path")
    def _check_nc_path(self):
        for line in self:
            roots = line.page_id._roots()
            if clean_path(line.nc_path, roots, PHOTO_EXT) != line.nc_path:
                raise ValidationError(_(
                    "A page shows photos from these folders only (JPEG, HEIC, PNG or WebP): %(roots)s. "
                    "Refused: %(path)s", roots=", ".join(roots), path=line.nc_path))

    @api.constrains("raw_path")
    def _check_raw_path(self):
        root = self.env["bf.photo.page"]._raw_root()
        for line in self.filtered("raw_path"):
            if clean_path(line.raw_path, [root], RAW_EXT) != line.raw_path:
                raise ValidationError(_("A RAW comes from %(root)s. Refused: %(path)s",
                                        root=root, path=line.raw_path))

    @api.constrains("contribution_id", "page_id")
    def _check_contribution_owner(self):
        for line in self.filtered("contribution_id"):
            if line.contribution_id.sudo().user_id != line.page_id.user_id:
                raise ValidationError(_("A page shows its author's contributions only."))

    @api.constrains("public_url")
    def _check_public_url(self):
        for line in self.filtered("public_url"):
            if not valid_public_url(line.public_url):
                raise ValidationError(_("A page on a platform starts with http:// or https://."))

    def write(self, vals):
        if "nc_path" in vals:
            # another file: its id, date and shape are looked up again
            vals.update(nc_fileid=False, taken_at=False, ratio=0.0)
        if "raw_path" in vals:
            vals["raw_url"] = False  # the old link stays in Nextcloud until removed there
        return super().write(vals)

    def _ensure_meta(self, force=False):
        """Look the photos up in Nextcloud once: id, capture instant, shape. Kept afterwards."""
        for line in self:
            if line.nc_fileid and line.ratio and not force:
                continue
            try:
                meta = line.page_id._nc_meta(line.nc_path)
            except (requests.RequestException, ET.ParseError, UserError):
                continue
            if meta:
                line.sudo().write({"nc_fileid": meta["fileid"], "taken_at": meta["taken_at"],
                                   "ratio": meta["ratio"]})

    def _fileid(self):
        self.ensure_one()
        self._ensure_meta()
        return self.nc_fileid

    def action_create_raw_link(self):
        """A permanent, read-only Nextcloud link to the RAW."""
        for line in self:
            if not line.raw_path:
                raise UserError(_("Give the path of the RAW first."))
            base, user, password = line.page_id._nc()
            path = line.page_id._nc_path(line.raw_path)
            if not path:
                raise UserError(_("The service account does not see this RAW: its folder is not shared with it."))
            r = requests.post(
                f"{base}/ocs/v2.php/apps/files_sharing/api/v1/shares",
                auth=(user, password), timeout=TIMEOUT,
                headers={"OCS-APIRequest": "true", "Accept": "application/json"},
                data={"path": path, "shareType": 3, "permissions": 1})
            try:
                token = r.json()["ocs"]["data"]["token"]
            except (ValueError, KeyError, TypeError):
                raise UserError(_("Nextcloud refused the link (%s). Is the RAW at this path?",
                                  r.status_code)) from None
            if not re.fullmatch(r"[A-Za-z0-9]+", token or ""):
                raise UserError(_("Nextcloud answered an unexpected link."))
            line.raw_url = f"{base}/s/{token}/download"
        return True


class BfPhotoPageAdd(models.TransientModel):
    _name = "bf.photo.page.add"
    _description = "Add contributions to a photo page"

    page_id = fields.Many2one("bf.photo.page", required=True, ondelete="cascade")
    platform = fields.Selection(PLATFORMS, required=True, default="pexels")

    def action_add(self):
        self.ensure_one()
        page = self.page_id
        known = set(page.line_ids.mapped("contribution_id").ids)
        contribs = self.env["bf.photo.contribution"].search([
            ("platform", "=", self.platform), ("state", "in", GONE_STATES),
            ("nc_path", "!=", False), ("id", "not in", list(known)),
        ], order="date_submitted, filename")
        roots = page._roots()
        lines, skipped = [], 0
        for c in contribs:
            if clean_path(c.nc_path, roots, PHOTO_EXT) != c.nc_path:
                skipped += 1
                continue
            lines.append({"page_id": page.id, "nc_path": c.nc_path, "contribution_id": c.id,
                          "caption": c.location or False, "alt_text": c.alt_text or False,
                          "public_url": c.public_url or False})
        self.env["bf.photo.page.line"].create(lines)._ensure_meta()
        message = _("%(n)s photo(s) added.", n=len(lines))
        if skipped:
            message += " " + _("%(n)s left out: outside the folders a page may show.", n=skipped)
        return {"type": "ir.actions.client", "tag": "display_notification",
                "params": {"message": message, "type": "success", "sticky": False,
                           "next": {"type": "ir.actions.act_window_close"}}}
