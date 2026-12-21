import base64
import hashlib
import io
import logging
import posixpath
import re
import secrets
import tempfile
import time
import unicodedata
import warnings
import xml.etree.ElementTree as ET
from datetime import datetime, timedelta, timezone
from urllib.parse import quote, unquote, urlsplit

import psycopg2.errors
import requests
from PIL import Image, ImageCms, ImageOps
from PIL import WebPImagePlugin  # noqa: F401 - registers WebP: Odoo loads the common formats only (preinit)

from odoo import SUPERUSER_ID, _, api, fields, models
from odoo.exceptions import AccessError, UserError, ValidationError

from .bf_photo_contribution import GONE_STATES, PLATFORMS, RETOUCHED_STATES, SYNCED, valid_public_url
from .bf_photo_page_theme import check_moved_to_own
from .bf_photo_storage import position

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
# Seconds of Nextcloud reading a request may spend on a page's photos (one PROPFIND each, and a
# preview for a photo without a size): a large page is read over several visits, never in one
# request that the worker's time limit would kill, rolled back, again and again.
RENDER_BUDGET = 8
REFRESH_BUDGET = 40
# 18.0.12.0.0: how a page groups its photos, and in which order (the author's default; a visitor
# changes it on their side, nothing written).
GROUPINGS = [("day", "Day"), ("month", "Month"), ("year", "Year"), ("place", "Place")]
ORDERS = [("asc", "Oldest first"), ("desc", "Newest first")]
# A page's map never knows where a photo was taken to better than this many decimal places of a
# degree: 0.01 is about 1 km. The line stores the rounded value only.
MAP_DECIMALS = 2
# 18.0.13.1.0: the page keeps its own reduced copy of each photo, made once from
# Nextcloud's preview (already without metadata) and written again without any: a visit no
# longer waits on Nextcloud for every photo. "t" is the photo in its row, "c" the cover of a
# page that has one. (box it fits in, preview asked of Nextcloud, WebP quality)
REDUCED = {"t": ((1600, 640), 1536, 78), "c": ((2400, 1600), 2048, 80), "v": ((2048, 2048), 2048, 82)}
REDUCED_FIELD = {"t": "thumb", "c": "cover", "v": "view"}  # the line's fields: <name>, <name>_key, <name>_etag
# every field of every copy, emptied together when the file changes
COPY_FIELDS = tuple(f"{name}{suffix}" for name in REDUCED_FIELD.values() for suffix in ("", "_key", "_etag"))
# 18.0.13.2.0: a photo Nextcloud refuses a preview of (a 404: above its limits, a 108 MP JPEG
# needs 432 MB where it allows 192 by default, a file over 50 MB is not even tried) is read whole
# and reduced here; Nextcloud down or slow (no answer, a 5xx) never sends a visit to the original.
# A baseline JPEG is decoded at a reduced scale (draft): about the memory of the reduced size. A
# progressive one keeps the whole image's coefficients while it decodes: smaller, it is refused
# above ORIGINAL_MAX_PROGRESSIVE_PIXELS. "v" is the viewer's large photo, kept only for such a
# photo: the others' still come from Nextcloud's preview, as before.
ORIGINAL_EXT = (".jpg", ".jpeg")
ORIGINAL_FORMATS = ("JPEG",)  # a JPEG that carries a second image (MPO) opens as a JPEG too
ORIGINAL_MAX_BYTES = 128 * 1024 * 1024
ORIGINAL_MAX_PIXELS = 120_000_000  # a 108 MP photo, not a 200 MP one (Pillow refuses those anyway)
ORIGINAL_MAX_PROGRESSIVE_PIXELS = 50_000_000
ORIGINAL_HEAD = 256 * 1024  # enough for a phone JPEG's size to be read before the rest
# An original that could not be reduced is not read again for that version of the file before
# this delay: a visitor cannot make Odoo read it again and again
ORIGINAL_RETRY = timedelta(hours=6)
ORIGINAL_FIELDS = ("original_refused_on", "original_refused_etag")
# A photo Nextcloud no longer finds is not looked for again by a visit before this delay
# (Refresh looks at once): a page used to ask for it at every visit, and every image request.
MISSING_RETRY = timedelta(hours=6)
TEMPLATES = [("mosaic", "Mosaic"), ("journal", "Travel journal"), ("gallery", "Gallery")]
# The place in a photo's name, as the household's routine writes it: Name__Neighbourhood.jpg
PLACE_RE = re.compile(r"__([^._/]+)")


def map_round(value):
    return round(value or 0.0, MAP_DECIMALS)


def place_of(path):
    """The place written in a photo's file name (…__Pine-Hill.jpg → Pine Hill), or False."""
    m = PLACE_RE.search(posixpath.basename(path or ""))
    place = m.group(1).replace("-", " ").strip() if m else ""
    # Screenshot__2026-12-14.png: a date, not a place
    return place if place and not re.fullmatch(r"[\d ]+", place) else False


def page_path(contribution):
    """The file of a contribution a page shows: the retouched version once there is one, else
    the original. The same choice as the mosaic's viewer."""
    retouched = contribution.state in RETOUCHED_STATES and contribution.nc_path
    return (contribution.nc_path if retouched else contribution.source_path) or contribution.nc_path or False


def line_values(contribution):
    """What a page line takes from its contribution: place, rounded position, capture instant."""
    vals = {"place": contribution.location or place_of(contribution.source_path or contribution.nc_path)}
    if contribution.located:
        vals.update(map_lat=map_round(contribution.latitude), map_lon=map_round(contribution.longitude))
    if contribution.taken_at:
        vals["taken_at"] = contribution.taken_at
    return vals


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
    group_by = fields.Selection(
        GROUPINGS, string="Group by", default="day", required=True,
        help="How the page groups its photos when it opens. A visitor can choose another grouping "
             "and order on their side.")
    sort_order = fields.Selection(ORDERS, string="Order", default="asc", required=True)
    # 18.0.15.0.0: on by default on a new page, and open on arrival (a page made before
    # keeps what it had, closed on arrival)
    show_map = fields.Boolean(
        string="Map", default=True,
        help="A map of where the photos were taken, above them. Positions are rounded to about "
             "1 km: the exact spot never reaches the page. The map's tiles come from "
             "OpenStreetMap, which sees the area shown. A RAW link is another matter: whoever has "
             "it downloads the file as it is, location included.")
    map_open = fields.Boolean(
        string="Map open on arrival", default=True,
        help="The page opens with its map shown; a visitor closes it with the Map button. "
             "Otherwise the map waits for the button.")
    theme_id = fields.Many2one(
        "bf.photo.page.theme", string="Theme", ondelete="set null",
        domain="['|', ('user_id', '=', uid), ('is_global', '=', True)]",
        help="One of your themes or a global one. Empty: your default theme (Preferences), else "
             "the look's own style.")
    uses_cover = fields.Boolean(compute="_compute_uses_cover")
    note_ids = fields.One2many("bf.photo.page.note", "page_id", string="Texts by group")
    template = fields.Selection(
        TEMPLATES, string="Look", default="mosaic", required=True,
        help="Mosaic: rows of photos, light or dark like the visitor's device. "
             "Travel journal: a cover photo under the title, the days told one after the other. "
             "Gallery: on black, larger photos and their captions, like an exhibition.")
    cover_line_id = fields.Many2one(
        "bf.photo.page.line", string="Cover photo", ondelete="set null", copy=False,
        domain="[('page_id', '=', id)]",
        help="The large photo under the title of a travel journal, or behind the title or the "
             "whole page when the theme asks for a background photo. Empty: the first landscape "
             "photo of the page.")
    photo_count = fields.Integer(compute="_compute_photo_count")
    missing_count = fields.Integer(compute="_compute_photo_count")
    url = fields.Char(string="Address", compute="_compute_url")
    active = fields.Boolean(default=True)

    _sql_constraints = [
        ("slug_unique", "unique(slug)", "Another page already has this address."),
    ]

    @api.depends("line_ids", "line_ids.nc_fileid", "line_ids.nc_missing")
    def _compute_photo_count(self):
        for page in self:
            page.photo_count = len(page.line_ids)
            page.missing_count = len(page.line_ids - page._shown_lines())

    def _shown_lines(self):
        """The photos a visitor sees: all but those Nextcloud no longer finds and that the page
        never could read (no id to ask a preview by). One that has an id stays: Nextcloud may
        still give its preview by id once the file has moved."""
        self.ensure_one()
        return self.line_ids.filtered(lambda line: line.nc_fileid or not line.nc_missing)

    @api.depends("template", "theme_id", "theme_id.background", "theme_id.active", "theme_id.user_id",
                 "theme_id.is_global",
                 "user_id.bf_photo_page_theme_id", "user_id.bf_photo_page_theme_id.background",
                 "user_id.bf_photo_page_theme_id.active")
    def _compute_uses_cover(self):
        for page in self:
            page.uses_cover = page._uses_cover()

    def _theme(self):
        """The theme the page wears: its own, else its author's default; an archived one, or
        someone else's, is none (18.0.15.0.0)."""
        self.ensure_one()
        page = self.sudo()
        for theme in (page.theme_id, page.user_id.bf_photo_page_theme_id):
            if theme and theme.active and (theme.is_global or theme.user_id == page.user_id):
                return theme
        return page.env["bf.photo.page.theme"]

    def _uses_cover(self):
        """A large copy of one photo is shown: a travel journal's cover, or a theme's background
        photo (18.0.15.0.0)."""
        self.ensure_one()
        return self.template == "journal" or self._theme().background in ("header", "page")

    def _drop_other_covers(self, chosen=False):
        """The large copy is kept for the cover only: the others are let go. `chosen`: the cover
        was just set or emptied by hand, so only that line keeps its copy (emptied, the first
        landscape photo becomes the cover again)."""
        for page in self:
            if not page._uses_cover():
                keep = page.line_ids.browse()
            else:
                keep = page.cover_line_id if chosen else page._cover()
            page.line_ids.filtered(lambda line, keep=keep: line.cover_key and line != keep).sudo().write(
                {"cover": False, "cover_key": False, "cover_etag": False})

    def _cover(self):
        """The line shown as the cover: the one chosen, else the first landscape photo, else the
        first photo; an empty line set when the page shows none."""
        self.ensure_one()
        shown = self._shown_lines()
        if self.cover_line_id in shown:
            return self.cover_line_id
        # the copy already made stays the cover: a shape filled in later by a copy (HEIC) does not
        # move it from one visit to the next
        return (next((line for line in shown if line.cover_key), None)
                or next((line for line in shown if line.ratio >= 1.2), shown[:1]))

    @api.constrains("theme_id")
    def _check_theme(self):
        for page in self:
            theme = page.theme_id.sudo()
            if theme and not theme.is_global and theme.user_id != page.user_id:
                raise ValidationError(_("A page wears one of its author's own themes, or a global one."))

    @api.constrains("cover_line_id")
    def _check_cover_line(self):
        for page in self:
            if page.cover_line_id and page.cover_line_id.sudo().page_id != page:
                raise ValidationError(_("The cover photo is one of the page's own photos."))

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
        if {"cover_line_id", "template", "theme_id"} & set(vals):
            self._drop_other_covers(chosen="cover_line_id" in vals)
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
            # a photo put on the page by hand (from the mosaic) stays, whatever its status
            tied.filtered(lambda line, keep=published, p=page.follow_platform: line.active
                          and not line.picked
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
                                "public_url": url, **line_values(c)})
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
        """Read every photo again in Nextcloud: id, instant, shape, position, then make the
        page's reduced copies that are missing or out of date. Bounded in time: the photos read
        first come first; the notification says how many were left."""
        lines = self.line_ids
        # its lines locked first, for the time it takes: a visitor who asks for a copy meanwhile
        # gets it without its being kept (_try_lock), instead of the two writing the same lines
        # and one of them being thrown away and played again
        if lines:
            self.env.cr.execute("SELECT id FROM bf_photo_page_line WHERE id IN %s ORDER BY id FOR UPDATE",
                                [tuple(lines.ids)])
        start = time.monotonic()  # the wait for the lock is not taken from the budget
        # nothing is cleared beforehand: a file Nextcloud no longer finds at its path (moved,
        # renamed) keeps the id its preview is still read by
        read = lines._ensure_meta(force=True, budget=REFRESH_BUDGET)
        left_time = max(REFRESH_BUDGET - (time.monotonic() - start), 0)
        lines._ensure_reduced("t", budget=left_time)
        # the viewer's own copy (a photo without a preview) is made at its next view, not here:
        # one made from another version of the file is dropped
        stale = lines.filtered(lambda line: line.view_key and line._reduced_stale("v"))
        if stale:
            stale.sudo().write(dict.fromkeys(("view", "view_key", "view_etag"), False))
        for page in self.filtered(lambda p: p._uses_cover()):
            page._cover()._ensure_reduced("c", budget=max(REFRESH_BUDGET - (time.monotonic() - start), 0))
        left = len((lines - read) | lines.filtered(
            lambda line: line.nc_fileid and line._reduced_stale("t") and not line._original_refused()))
        if not left:
            return True
        return {"type": "ir.actions.client", "tag": "display_notification", "params": {
            "type": "info", "message": _(
                "%(n)s photo(s) not read again in time: click again to go on.", n=left)}}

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
        """{fileid, taken_at, ratio, gps} of a photo in Nextcloud, or {} when it is not found.

        Nextcloud gives the capture instant (EXIF, as a true UTC epoch) for every photo,
        and the size of JPEGs only: the ratio of the others is read on their preview.
        ``gps`` is (latitude, longitude, altitude) or None: the caller rounds it before keeping it.
        """
        base, user, password = self._nc()
        path = self._nc_path(path)
        if not path:
            return {}
        body = ('<?xml version="1.0"?><d:propfind xmlns:d="DAV:" xmlns:oc="http://owncloud.org/ns" '
                'xmlns:nc="http://nextcloud.org/ns"><d:prop><oc:fileid/><d:getetag/><nc:metadata-photos-size/>'
                "<nc:metadata-photos-original_date_time/><nc:metadata-photos-gps/></d:prop></d:propfind>")
        r = requests.request(
            "PROPFIND", f"{base}/remote.php/dav/files/{quote(user, safe='')}{quote(path)}",
            auth=(user, password), headers={"Depth": "0"}, data=body, timeout=TIMEOUT)
        if r.status_code == 404:
            return {}
        if r.status_code != 207:
            # Nextcloud in maintenance (503), a password changed (401), a lock (423)...: nothing is
            # concluded about the file (a caller marking it missing would hide it for hours)
            raise requests.HTTPError(f"Nextcloud answered {r.status_code}", response=r)
        root = ET.fromstring(r.content)
        node = root.find(".//{http://owncloud.org/ns}fileid")
        fid = node.text if node is not None and (node.text or "").isdigit() else False
        if not fid:
            return {}
        etag = root.find(".//{DAV:}getetag")
        meta = {"fileid": fid, "taken_at": False, "ratio": 0.0, "gps": position(root),
                "etag": (etag.text or "").strip('"') if etag is not None and etag.text else False}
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

    def _nc_fileid_gone(self, fileid):
        """True only when Nextcloud says, by a 404, that it has no file of that id any more: a
        failure to answer (down, maintenance, timeout) says nothing."""
        base, user, password = self._nc()
        try:
            r = requests.get(f"{base}/index.php/core/preview", auth=(user, password), timeout=TIMEOUT,
                             params={"fileId": fileid, "x": 64, "y": 64, "a": 1})
        except requests.RequestException:
            return False
        return r.status_code == 404

    def _nc_original(self, path, size):
        """The photo itself, read in Nextcloud and decoded at no less than `size` pixels a side
        when it is larger (a loaded PIL image, its metadata still in it), or None when it cannot
        be reduced here: not a JPEG, too large, unreadable. Nextcloud not answering raises
        (requests.RequestException): nothing is concluded about the file.

        Only for a photo Nextcloud refuses a preview of. Refused before it is read: by its
        name, then by its first bytes, then by the size its header gives (read in the first
        ORIGINAL_HEAD bytes). Kept on disk while it is read, not in memory."""
        if posixpath.splitext(path or "")[1].lower() not in ORIGINAL_EXT:
            return None
        url, auth = self._nc_dav_url(path)
        if not url:
            return None
        with tempfile.SpooledTemporaryFile(max_size=16 * 1024 * 1024) as buf:
            with requests.get(url, auth=auth, timeout=TIMEOUT, stream=True) as r:
                if r.status_code >= 500:
                    raise requests.HTTPError(f"Nextcloud answered {r.status_code}", response=r)
                if r.status_code != 200:
                    return None
                length = r.headers.get("Content-Length") or ""
                if length.isdigit() and int(length) > ORIGINAL_MAX_BYTES:
                    _logger.info("bf_photos: %s not reduced here: %s bytes", path, length)
                    return None
                read, head, checked = 0, b"", False
                for chunk in r.iter_content(ORIGINAL_HEAD):
                    read += len(chunk)
                    if read > ORIGINAL_MAX_BYTES:
                        _logger.info("bf_photos: %s not reduced here: over %s bytes", path, read)
                        return None
                    buf.write(chunk)
                    if not checked:
                        head += chunk
                        if len(head) >= ORIGINAL_HEAD:
                            checked = True
                            if not self._original_head_ok(path, head):
                                return None
                if not checked and not self._original_head_ok(path, head):
                    return None
            buf.seek(0)
            try:
                with warnings.catch_warnings():
                    # a 108 MP photo is above Pillow's warning threshold (89 MP), not its limit
                    warnings.simplefilter("ignore", Image.DecompressionBombWarning)
                    im = Image.open(buf, formats=ORIGINAL_FORMATS)
                    if not self._original_size_ok(path, im):
                        im.close()
                        return None
                    im.draft("RGB", (size, size))
                    im.load()
                return im
            except Exception as e:  # noqa: BLE001 - an unreadable file (truncated, not a JPEG): no copy
                _logger.info("bf_photos: %s not read whole: %s", path, e)
                return None

    @staticmethod
    def _original_size_ok(path, im):
        """True when a photo's size (its header, read lazily) can be decoded here."""
        pixels = im.width * im.height
        progressive = bool(im.info.get("progressive") or im.info.get("progression"))
        limit = ORIGINAL_MAX_PROGRESSIVE_PIXELS if progressive else ORIGINAL_MAX_PIXELS
        if pixels > limit:
            _logger.info("bf_photos: %s not reduced here: %sx%s%s", path, im.width, im.height,
                         " progressive" if progressive else "")
            return False
        return True

    def _original_head_ok(self, path, head):
        """The first bytes of a photo: a JPEG, of a size that can be decoded here (when its
        header is in them; otherwise the whole file is read, and checked again before decoding)."""
        if not head.startswith(b"\xff\xd8\xff"):
            _logger.info("bf_photos: %s not reduced here: not a JPEG", path)
            return False
        try:
            with warnings.catch_warnings():
                warnings.simplefilter("ignore", Image.DecompressionBombWarning)
                with Image.open(io.BytesIO(head), formats=ORIGINAL_FORMATS) as im:
                    return self._original_size_ok(path, im)
        except Image.DecompressionBombError:
            _logger.info("bf_photos: %s not reduced here: too many pixels", path)
            return False
        except Exception:  # noqa: BLE001 - the header is further on: checked on the whole file
            return True

    def _nc_preview_answer(self, fileid, size):
        """(preview, refused) of a file: Nextcloud's preview as _nc_preview gives it, or False;
        `refused` only when Nextcloud answered that it has none (a 404), not when it could
        not answer."""
        base, user, password = self._nc()
        try:
            r = requests.get(f"{base}/index.php/core/preview", auth=(user, password), timeout=TIMEOUT,
                             params={"fileId": fileid, "x": size, "y": size, "a": 1})
        except requests.RequestException:
            return False, False
        ctype = r.headers.get("Content-Type", "").split(";")[0].strip().lower()
        if r.status_code != 200 or ctype not in ("image/jpeg", "image/png", "image/webp"):
            return False, r.status_code == 404
        return (r.content, ctype), False

    def _nc_preview(self, fileid, size):
        """(bytes, content type) of Nextcloud's preview of a file: re-encoded, without metadata."""
        return self._nc_preview_answer(fileid, size)[0]

    # --- 18.0.15.0.0: a text under a group of photos -------------------------------------------

    def action_list_groups(self):
        """One row per group of the page as it groups its photos now (its days, months, years
        or places), for a text to be written under it. Texts already written stay, whatever
        grouping they were written for; empty rows no longer matching a group go."""
        from ..controllers.pages import BfPhotoPages  # the page's own grouping, not a copy of it

        for page in self:
            # the dates and places the page will show: a photo not read yet would otherwise
            # make a "No date" row whose text then leaves with it
            page.line_ids._ensure_meta(budget=RENDER_BUDGET, measure=False)
            figures = BfPhotoPages._figures(page)
            sections = BfPhotoPages._sections(page, figures, by=page.group_by, order="asc")
            notes = {(n.by, n.key): n for n in page.note_ids}
            keep = self.env["bf.photo.page.note"]
            create = []
            for seq, sec in enumerate(sections):
                label = sec["label"] or (_("No place") if page.group_by == "place" else _("No date"))
                note = notes.get((page.group_by, sec["key"] or ""))
                if note:
                    note.write({"label": label, "sequence": seq})
                    keep |= note
                else:
                    create.append({"page_id": page.id, "by": page.group_by, "key": sec["key"] or "",
                                   "label": label, "sequence": seq})
            (page.note_ids - keep).filtered(lambda n: not (n.text or "").strip()).unlink()
            if create:
                self.env["bf.photo.page.note"].create(create)
        return True

    def _notes(self, figures):
        """{(grouping, group key): text} of the texts written for the groups the page has now
        (`figures`: the controller's): a text whose group has gone never reaches the page,
        not even hidden in it."""
        self.ensure_one()
        present = {by: {fig[f"k{by}"] for fig in figures.values()} for by in ("day", "month", "year", "place")}
        return {(n.by, n.key or ""): n.text.strip() for n in self.sudo().note_ids
                if (n.text or "").strip() and (n.key or "") in present.get(n.by, ())}


class BfPhotoPageNote(models.Model):
    """18.0.15.0.0: a text the author writes under one group of a page's photos (a day,
    a month, a year or a place), shown when the page is grouped that way."""
    _name = "bf.photo.page.note"
    _description = "Photo page text by group"
    _order = "page_id, by, sequence, id"

    page_id = fields.Many2one("bf.photo.page", required=True, ondelete="cascade", index=True)
    user_id = fields.Many2one(related="page_id.user_id", store=True, index=True)
    by = fields.Selection(GROUPINGS, string="Grouped by", required=True)
    key = fields.Char(readonly=True)
    label = fields.Char(string="Group", readonly=True)
    sequence = fields.Integer(default=10)
    text = fields.Text()

    _sql_constraints = [
        ("group_unique", "unique(page_id, by, key)", "The page already has a text for this group."),
    ]

    def write(self, vals):
        check_moved_to_own(self, "page_id", vals)
        return super().write(vals)


class BfPhotoPageLine(models.Model):
    _name = "bf.photo.page.line"
    _description = "Photo of a page"
    _order = "sequence, id"
    _rec_name = "nc_path"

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
    picked = fields.Boolean(
        string="Kept by hand", copy=False,
        help="Put on the page from the mosaic or a list: a page that follows a platform keeps it, "
             "whatever the photo's status. Untick it to let the page follow the photo's status again.")
    place = fields.Char(
        help="Town or neighbourhood, for grouping by place. Filled from the photo's entry or its "
             "file name (…__Pine-Hill.jpg); yours to change.")
    # 18.0.12.0.0: where the photo was taken, ROUNDED to about 1 km whatever writes it (create and
    # write round): the page's map can only ever show this. (0, 0) = no position.
    map_lat = fields.Float(string="Latitude (about 1 km)", digits=(5, MAP_DECIMALS), readonly=True, copy=False)
    map_lon = fields.Float(string="Longitude (about 1 km)", digits=(6, MAP_DECIMALS), readonly=True, copy=False)
    # 18.0.13.1.0: the page's reduced copies (see REDUCED), made from Nextcloud's preview of
    # the file whose version (etag) they keep; a key that changes with the bytes, for the
    # visitor's browser to keep them as long as they do not change.
    nc_etag = fields.Char(readonly=True, copy=False)
    nc_missing = fields.Datetime(
        string="Not found in Nextcloud", readonly=True, copy=False,
        help="Nextcloud no longer had this file at its path when the page last looked. Without "
             "an id to ask its preview by, the photo is left off the page until Refresh finds it.")
    thumb = fields.Binary(attachment=True, readonly=True, copy=False)
    thumb_key = fields.Char(readonly=True, copy=False)
    thumb_etag = fields.Char(readonly=True, copy=False)
    cover = fields.Binary(attachment=True, readonly=True, copy=False)
    cover_key = fields.Char(readonly=True, copy=False)
    cover_etag = fields.Char(readonly=True, copy=False)
    view = fields.Binary(attachment=True, readonly=True, copy=False)
    view_key = fields.Char(readonly=True, copy=False)
    view_etag = fields.Char(readonly=True, copy=False)
    original_refused_on = fields.Datetime(readonly=True, copy=False)
    original_refused_etag = fields.Char(readonly=True, copy=False)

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

    @staticmethod
    def _round_position(vals):
        for key in ("map_lat", "map_lon"):
            if key in vals:
                vals[key] = map_round(vals[key])
        return vals

    @api.model_create_multi
    def create(self, vals_list):
        for vals in vals_list:
            self._round_position(vals)
            if "place" not in vals and vals.get("nc_path"):
                vals["place"] = place_of(vals["nc_path"])
        return super().create(vals_list)

    def write(self, vals):
        check_moved_to_own(self, "page_id", vals)
        vals = self._round_position(dict(vals))  # never the caller's dict
        if "raw_path" in vals:
            vals["raw_url"] = False  # the old link stays in Nextcloud until removed there
        changed = self.filtered(lambda line: "nc_path" in vals and line.nc_path != vals["nc_path"])
        if not changed:
            return super().write(vals)
        if "place" not in vals:
            # a place taken from the old file's name (or the entry) follows the file; one
            # written by hand stays
            for line in changed:
                entry = line.contribution_id.sudo().location or False
                if not line.place or line.place in (place_of(line.nc_path), entry):
                    super(BfPhotoPageLine, line).write({"place": place_of(vals["nc_path"]) or entry})
        # another file: its id, date, shape and position are looked up again, its copies made again
        reset = dict(vals, nc_fileid=False, taken_at=False, ratio=0.0, nc_etag=False, nc_missing=False,
                     **dict.fromkeys(COPY_FIELDS + ORIGINAL_FIELDS, False))
        reset.setdefault("map_lat", 0.0)
        reset.setdefault("map_lon", 0.0)
        super(BfPhotoPageLine, changed).write(reset)
        if self - changed:
            super(BfPhotoPageLine, self - changed).write(vals)
        return True

    def _ensure_meta(self, force=False, budget=None, measure=True):
        """Look the photos up in Nextcloud once: id, capture instant, shape, position. Kept
        afterwards. `budget`: seconds to spend at most; the lines left are read another time.
        A file Nextcloud does not find is marked so, and not looked for again before
        MISSING_RETRY unless `force` (Refresh). Without `measure`, a shape Nextcloud does not
        give (HEIC) is not measured on a preview here: the page's reduced copy gives it."""
        start = time.monotonic()
        seen = self.browse()
        now = fields.Datetime.now()
        for line in self:
            if line.nc_fileid and not force and (line.ratio or not measure):
                continue
            if not force and line.nc_missing and now - line.nc_missing < MISSING_RETRY:
                continue
            if budget is not None and time.monotonic() - start > budget:
                break
            if not force and not line._try_lock():
                continue  # being written by Refresh or another visit: read another time
            try:
                meta = line.page_id._nc_meta(line.nc_path, measure=measure)
            except (requests.RequestException, ET.ParseError, UserError):
                continue  # Nextcloud not answering: nothing is concluded about the file, not read
            seen |= line
            if not meta:
                vals = {"nc_missing": now}
                if force and line.nc_fileid and line.page_id._nc_fileid_gone(line.nc_fileid):
                    # not at its path, and no longer anywhere by its id: deleted. Off the page,
                    # its copies with it (moved, its preview by id still comes: it stays)
                    vals.update(nc_fileid=False, nc_etag=False, **dict.fromkeys(COPY_FIELDS + ORIGINAL_FIELDS, False))
                line.sudo().write(vals)
                continue
            vals = {"nc_fileid": meta["fileid"], "taken_at": meta["taken_at"], "ratio": meta["ratio"],
                    "nc_etag": meta.get("etag") or False, "nc_missing": False}
            if line.nc_fileid and line.nc_fileid != meta["fileid"]:
                # another file now at that path: its copies are made again
                vals.update(dict.fromkeys(COPY_FIELDS + ORIGINAL_FIELDS, False))
            contrib = line.contribution_id.sudo()
            if contrib.taken_at:
                # the entry's instant is the one the ingestion corrected: Nextcloud reads the
                # local time of a camera without a time zone as UTC (13 h off in New Zealand)
                vals["taken_at"] = contrib.taken_at
            # the position of the file as it is now: the entry's, else Nextcloud's, else none (a
            # position taken off the file leaves the page too)
            if contrib.located:
                vals.update(map_lat=contrib.latitude, map_lon=contrib.longitude)
            elif meta["gps"]:
                vals.update(map_lat=meta["gps"][0], map_lon=meta["gps"][1])
            elif force:
                # read again on purpose (Refresh): a position taken off the file leaves the page.
                # On a first read, a position the line already has (from its entry) stays.
                vals.update(map_lat=0.0, map_lon=0.0)
            line.sudo().write(vals)  # rounded by write
        return seen

    def _fileid(self):
        self.ensure_one()
        self._ensure_meta(measure=False)
        return self.nc_fileid

    @api.depends("nc_path", "caption")
    def _compute_display_name(self):
        for line in self:
            name = posixpath.basename(line.nc_path or "") or _("Photo")
            line.display_name = f"{name} · {line.caption}" if line.caption else name

    def _try_lock(self):
        """Take this line's row for the rest of the transaction, without waiting: False when
        another transaction holds it (Refresh), or changed it since this one began."""
        self.ensure_one()
        try:
            with self.env.cr.savepoint(flush=False):
                # an expected refusal: not an ERROR in the server's log (as ir.cron does)
                self.env.cr.execute("SELECT id FROM bf_photo_page_line WHERE id = %s FOR UPDATE NOWAIT", [self.id],
                                    log_exceptions=False)
        except (psycopg2.errors.LockNotAvailable, psycopg2.errors.SerializationFailure):
            return False
        return True

    def _original_refused(self):
        """True while this version of the file is known not to be reducible here."""
        self.ensure_one()
        return bool(self.original_refused_on and self.original_refused_etag == (self.nc_etag or False)
                    and fields.Datetime.now() - self.original_refused_on < ORIGINAL_RETRY)

    def _reduced_stale(self, variant):
        """True when the copy is missing, or was made from another version of the file than the
        one Nextcloud last reported (a photo retouched in place, read again by Refresh)."""
        self.ensure_one()
        name = REDUCED_FIELD[variant]
        if not self[f"{name}_key"]:
            return True
        made_from = self[f"{name}_etag"]
        # a copy made before Nextcloud's version of the file was known (a visit does not read it)
        # is made again once Refresh knows it
        return bool(self.nc_etag and self.nc_etag != made_from)

    def _make_reduced(self, variant, preview_refused=False):
        """Bytes of a reduced copy (WebP) of the photo, or False: Nextcloud's preview (or, when it
        gives none, the photo itself), made smaller and written again without metadata (no EXIF,
        no position, no colour profile: the colours are turned into sRGB first, so a Display P3
        photo keeps them)."""
        self.ensure_one()
        box, source, quality = REDUCED[variant]
        preview, refused = False, preview_refused
        if not refused and self.nc_fileid:
            # `preview_refused`: the caller was just refused one (the viewer): not asked twice
            preview, refused = self.page_id._nc_preview_answer(self.nc_fileid, source)
        original = None
        if not preview:
            # 18.0.13.2.0: Nextcloud refuses a preview of a file it has (above its limits): the
            # photo itself, reduced here, once, by the one transaction holding the line
            if not (refused and self.nc_fileid and self.nc_path) or self._original_refused() \
                    or not self._try_lock():
                return False
            try:
                original = self.page_id._nc_original(self.nc_path, source)
            except requests.RequestException as e:
                _logger.info("bf_photos: %s not read whole, Nextcloud not answering: %s", self.nc_path, e)
                return False
            if not original:
                self.sudo().write({"original_refused_on": fields.Datetime.now(),
                                   "original_refused_etag": self.nc_etag or False})
                return False
        try:
            with original if original is not None else Image.open(io.BytesIO(preview[0])) as im:
                im = ImageOps.exif_transpose(im)  # turned by its own tag: the original's, a preview has none
                icc = im.info.get("icc_profile")
                if im.mode == "P" and "transparency" in im.info:
                    im = im.convert("RGBA")
                elif im.mode not in ("RGB", "RGBA"):
                    im = im.convert("RGBA" if "A" in im.getbands() else "RGB")
                if icc:
                    try:
                        im = ImageCms.profileToProfile(
                            im, ImageCms.ImageCmsProfile(io.BytesIO(icc)), ImageCms.createProfile("sRGB"),
                            outputMode=im.mode)
                    except (ImageCms.PyCMSError, OSError, ValueError) as e:
                        _logger.info("bf_photos: colour profile of file %s not applied: %s", self.nc_fileid, e)
                im.thumbnail(box, Image.Resampling.LANCZOS)
                # nothing of the source's metadata is passed on: Pillow writes none unless given,
                # and none is left for it to find (EXIF kept by exif_transpose, the profile set by
                # the conversion)
                im.info.clear()
                out = io.BytesIO()
                im.save(out, "WEBP", quality=quality, method=4)
        except Exception as e:  # noqa: BLE001 - an unreadable preview: the photo stays without a copy
            _logger.info("bf_photos: copy of file %s not made: %s", self.nc_fileid, e)
            return False
        return out.getvalue()

    def _store_reduced(self, variant, data):
        """Keep a copy just made, with its key; the shape it gives when Nextcloud gave none."""
        self.ensure_one()
        name = REDUCED_FIELD[variant]
        key = hashlib.sha256(data).hexdigest()[:16]
        vals = {name: base64.b64encode(data), f"{name}_key": key, f"{name}_etag": self.nc_etag or False}
        if not self.ratio:
            # a shape Nextcloud did not give (HEIC): the copy has it, and the page stops asking
            with Image.open(io.BytesIO(data)) as im:
                vals["ratio"] = im.width / im.height
        self.sudo().write(vals)
        return key

    def _ensure_reduced(self, variant, budget=None):
        """Make the copies that are missing or out of date. `budget`: seconds at most. Run by
        Refresh, which holds its lines."""
        start = time.monotonic()
        for line in self:
            if budget is not None and time.monotonic() - start > budget:
                break
            if not line._reduced_stale(variant):
                continue
            if not line.nc_fileid:
                line._ensure_meta(measure=False)
            data = line.nc_fileid and line._make_reduced(variant)
            if data:
                line._store_reduced(variant, data)

    def _reduced(self, variant, preview_refused=False):
        """(bytes, key) of the copy, made now if it is missing; (False, False) otherwise. Asked by
        a visit: a line another transaction holds (Refresh, another visitor making the same copy)
        gets its copy all the same, without its being kept; but not one made from the photo
        itself (18.0.13.2.0), which one transaction at a time reads."""
        self.ensure_one()
        name = REDUCED_FIELD[variant]
        if self[f"{name}_key"]:
            data = self.sudo().with_context(bin_size=False)[name]
            if data:
                return base64.b64decode(data), self[f"{name}_key"]
        if not self.nc_fileid:
            self._ensure_meta(measure=False)
        data = self.nc_fileid and self._make_reduced(variant, preview_refused=preview_refused)
        if not data:
            return False, False
        if self._try_lock():
            return data, self._store_reduced(variant, data)
        return data, hashlib.sha256(data).hexdigest()[:16]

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
                          "public_url": c.public_url or False, **line_values(c)})
        self.env["bf.photo.page.line"].create(lines)._ensure_meta(budget=REFRESH_BUDGET)
        message = _("%(n)s photo(s) added.", n=len(lines))
        if skipped:
            message += " " + _("%(n)s left out: outside the folders a page may show.", n=skipped)
        return {"type": "ir.actions.client", "tag": "display_notification",
                "params": {"message": message, "type": "success", "sticky": False,
                           "next": {"type": "ir.actions.act_window_close"}}}


class BfPhotoPagePick(models.TransientModel):
    """18.0.12.0.0: photos selected in the mosaic (or a list) put on a page, new or existing."""
    _name = "bf.photo.page.pick"
    _description = "Put photos on a page"

    contribution_ids = fields.Many2many("bf.photo.contribution", string="Photos", required=True)
    photo_count = fields.Integer(compute="_compute_photo_count")
    target = fields.Selection([("new", "A new page"), ("existing", "A page I have")],
                              string="Put them on", default="new", required=True)
    page_id = fields.Many2one("bf.photo.page", string="Page", ondelete="cascade")
    name = fields.Char(string="Title of the new page")
    group_by = fields.Selection(GROUPINGS, string="Group by", default="day")

    @api.depends("contribution_ids")
    def _compute_photo_count(self):
        for wiz in self:
            wiz.photo_count = len(wiz.contribution_ids)

    @api.constrains("page_id")
    def _check_page_owner(self):
        # the page's title would read back through the wizard otherwise (a Many2one shows its name)
        for wiz in self.filtered("page_id"):
            if wiz.page_id.sudo().user_id != self.env.user and not self.env.su:
                raise AccessError(_("A page can only be filled by its author."))

    @api.model
    def default_get(self, fields_list):
        res = super().default_get(fields_list)
        ctx = self.env.context
        if "contribution_ids" in fields_list and not res.get("contribution_ids") \
                and ctx.get("active_model") == "bf.photo.contribution" and ctx.get("active_ids"):
            res["contribution_ids"] = [(6, 0, ctx["active_ids"])]
        return res

    @api.model
    def _free_slug(self, name):
        base = re.sub(r"[^a-z0-9]+", "-", unicodedata.normalize("NFKD", name or "").encode("ascii", "ignore").decode().lower()).strip("-")[:60].strip("-") or "photos"
        Page = self.env["bf.photo.page"].sudo().with_context(active_test=False)
        slug, n = base, 2
        while Page.search_count([("slug", "=", slug)]):
            slug, n = f"{base}-{n}", n + 1
        return slug

    def action_put(self):
        self.ensure_one()
        # record rules: one's own photos and pages only, whatever ids the wizard was given
        photos = self.env["bf.photo.contribution"].search(
            [("id", "in", self.contribution_ids.ids)], order="taken_at, taken_on, filename, id")
        if self.target == "existing":
            page = self.env["bf.photo.page"].search([("id", "=", self.page_id.id)])
            if not page:
                raise UserError(_("Choose the page to put the photos on."))
        else:
            name = (self.name or "").strip()
            if not name:
                raise UserError(_("Give the new page a title."))
            page = self.env["bf.photo.page"].create({
                "name": name, "slug": self._free_slug(name), "group_by": self.group_by or "day",
                "lang": "fr_CA" if (self.env.user.lang or "").startswith("fr") else "en_US"})
        roots = page._roots()
        lines = page.with_context(active_test=False).line_ids
        by_contrib = {line.contribution_id.id: line for line in lines if line.contribution_id}
        by_path = {line.nc_path: line for line in lines}
        seq = max(lines.mapped("sequence") or [0])
        new, outside, already, added = [], 0, 0, set()
        back = self.env["bf.photo.page.line"]
        for c in photos:
            path = page_path(c)
            shown = by_path.get(path)
            if path in added or (shown and shown.active):
                already += 1
                if shown and shown.contribution_id == c and not shown.picked:
                    shown.picked = True  # on the page by the platform it follows: by hand now
                continue
            known = by_contrib.get(c.id) or shown
            if known and (known.active or known in back):
                already += 1
                if not known.picked:
                    known.picked = True
                continue
            if known:
                # archived (a following page let it go, or its entry left): put back, by hand now,
                # as the photo is today (its retouch may have changed)
                if not path or clean_path(path, roots, PHOTO_EXT) != path:
                    outside += 1
                    continue
                if known.nc_path != path:
                    known.nc_path = path
                back |= known
                added.add(path)
                continue
            if not path or clean_path(path, roots, PHOTO_EXT) != path:
                outside += 1
                continue
            seq += 1
            added.add(path)
            new.append({"page_id": page.id, "sequence": seq, "nc_path": path, "contribution_id": c.id, "picked": True,
                        "caption": c.location or False, "alt_text": c.alt_text or False,
                        "public_url": c.public_url if valid_public_url(c.public_url) else False,
                        **line_values(c)})
        # the shape and file id are read when the page is first shown, not here: a few hundred
        # PROPFIND would hold the request
        self.env["bf.photo.page.line"].create(new)
        back.write({"active": True, "picked": True})
        message = _("%(n)s photo(s) put on the page.", n=len(new) + len(back))
        if already:
            message += " " + _("%(n)s already on it.", n=already)
        if outside:
            message += " " + _("%(n)s left out: outside the folders a page may show.", n=outside)
        return {"type": "ir.actions.client", "tag": "display_notification",
                "params": {"message": message, "type": "warning" if outside else "success", "sticky": bool(outside),
                           "next": {"type": "ir.actions.act_window", "res_model": "bf.photo.page",
                                    "res_id": page.id, "views": [[False, "form"]], "target": "current"}}}
