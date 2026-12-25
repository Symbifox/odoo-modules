import csv
import io
import re
from urllib.parse import quote, urlsplit

import requests
from lxml import etree

from odoo import SUPERUSER_ID, _, api, fields, models
from odoo.exceptions import AccessError, UserError, ValidationError
from odoo.tools import SQL, str2bool
from odoo.tools.image import base64_to_image

from . import photo_adjust

URL_PARAM = "bf_photos.nextcloud_url"
TIMEOUT = 60

# Where a batch for the platform is prepared, in the person's Nextcloud files.
UPLOAD_ROOTS = {"pexels": "/Documents/Pexels"}
# The batch's alt text and keywords, in the columns the import reads back.
BATCH_CSV = "_alt-text-and-keywords.csv"

PLATFORMS = [
    ("pexels", "Pexels"),
    ("unsplash", "Unsplash"),
    ("flickr", "Flickr"),
    ("commons", "Wikimedia Commons"),
]

# The licence each platform imposes, when it imposes one. Flickr lets the
# person choose, so it has no default.
PLATFORM_LICENSE = {
    "pexels": "Pexels License",
    "unsplash": "Unsplash License",
    "commons": "CC BY-SA 4.0",
}

STATES = [
    ("to_consider", "To consider"),
    ("dismissed", "Set aside"),
    ("kept", "Kept · waiting for retouch"),
    ("prepared", "Ready to upload"),
    ("submitted", "Sent · in review"),
    ("published", "Published"),
    ("declined", "Declined"),
    ("withdrawn", "Withdrawn"),
]

# What "🪄 Enhance the image" asks of the retouch (done outside Odoo, within the minute).
# Minimal is the safe one: the others are stronger and may clip colours.
ENHANCE_SETTINGS = [
    ("minimal", "Minimal (safe)"),
    ("auto", "Let Gen choose"),
    ("vivid", "Vivid"),
    ("dark", "Dark: lift the shadows"),
    ("flat", "Flat: more contrast"),
]
# 18.0.10.0.0: "Adjust" in the viewer. Its exposure, contrast and colour sliders replace the 🪄
# setting (they start from the original, so the live preview is what the file will be). The
# 🪄 window offers the settings above; choosing one of them again replaces the sliders.
MANUAL_SETTING = ("manual", "Adjusted by hand")

ENHANCE_STATES = ("kept", "prepared")
# 18.0.9.0.0: retouching a photo from these states keeps it first (it moves to Kept). A photo
# sent or published is not retouched: the file at the platform would no longer be the one here.
# The states in which nc_path is the retouched (or sent) version, shown by the viewer.
RETOUCHED_STATES = ("prepared", "submitted", "published", "declined", "withdrawn")
# Declined and withdrawn photos went to a platform: their nc_path is the file that was sent.
RETOUCHABLE_STATES = ("to_consider", "dismissed", "kept", "prepared")
# A retouch asked longer ago than this and still waiting: the retouch is not running.
ENHANCE_STALLED_MINUTES = 5

# The retouch (🪄, Adjust, Ask Gen again) is a service outside Odoo: a script of the server reads
# the requests, renders the file and writes it back. Without it (the parameter unset), those
# buttons are hidden, nothing waits for it, and a kept photo is moved to Ready by hand: its
# original is the file sent.
RETOUCH_PARAM = "bf_photos.retouch_service"

# Colour labels, as in Lightroom (keys 6 to 9 in the mosaic, purple without a key).
COLORS = [
    ("red", "Red"),
    ("yellow", "Yellow"),
    ("green", "Green"),
    ("blue", "Blue"),
    ("purple", "Purple"),
]
# Crop presets offered in the viewer, width over height ("free" has none). The box
# itself is stored as fractions of the original, turned upright.
CROP_RATIOS = {"free": 0, "3:2": 3 / 2, "4:5": 4 / 5, "1:1": 1, "16:9": 16 / 9}
CROP_MIN = 0.05  # a side under 5 % of the photo is a slip of the pointer, not a crop
# The states of the pipeline board, left to right.
PIPELINE = ["to_consider", "kept", "prepared", "submitted", "published", "dismissed", "declined", "withdrawn"]
# 18.0.11.0.0: the Pipeline folds these columns, and every empty one, when it opens.
FOLDED_STATES = ("dismissed",)
# The orders the mosaic offers: groups, in this order, then by day within each group.
MOSAIC_SORTS = ("date", "published", "pipeline", "rating", "source")
PUBLISHED_FIRST = ["published", "submitted", "prepared", "kept", "to_consider", "dismissed", "declined", "withdrawn"]
# The order of the mosaic within a group (newest first, undated last).
MOSAIC_ORDER = "taken_on desc nulls last, taken_at desc nulls last, filename desc, id desc"
# 18.0.9.0.0: a photo moves from any status to any other, by hand. Two moves have a
# consequence and are confirmed first (see _move_warnings): out of Sent / Published, and
# back to Kept once a retouched version exists.
# The values a following page copies from a photo onto its line (contribution field: line field).
SYNCED = {"public_url": "public_url", "alt_text": "alt_text", "location": "caption"}
SYNCED_FIELDS = set(SYNCED)
# A download of several photos is one .zip of at most this much. The Odoo worker that sends it
# is held for the whole transfer and stopped after limit_time_real (often 1 200 s): 300 MiB
# leaves 20 minutes to a 0.25 MB/s connection, and frees the worker within minutes otherwise.
DOWNLOAD_MAX_BYTES = 300 * 1024 ** 2
DOWNLOAD_MAX_FILES = 500
# Chosen, for the quota of a day: anything past To consider and Set aside.
CHOSEN_STATES = ("kept", "prepared", "submitted", "published", "declined", "withdrawn")

# A photo "has gone to a platform" once it is submitted or published: its RAW
# is then kept (see the RAW sort on the workstation). Prepared, declined and
# withdrawn photos do not count.
GONE_STATES = ("submitted", "published")

# An import never moves a contribution backwards along this line, and never
# touches one the person has declined or withdrawn. A candidate set aside and
# then sent anyway moves forward like any other.
STATE_RANK = {"to_consider": -1, "dismissed": -1, "kept": -1, "prepared": 0, "submitted": 1, "published": 2}

# 18.0.14.0.0: the steps each person uses. To consider, Set aside and Published are always
# there; each of these can be left out, by its own person (res.users, see res_users.py). A step
# left out is skipped by the moves forward and back, refused to a move by hand, and hidden from
# the screens while it holds none of the person's photos. Leaving one out moves no photo.
STEP_FIELDS = {
    "kept": "bf_photo_step_kept",
    "prepared": "bf_photo_step_prepared",
    "submitted": "bf_photo_step_submitted",
    "declined": "bf_photo_step_declined",
}
STEP_STATES = {"kept": ("kept",), "prepared": ("prepared",), "submitted": ("submitted",),
               "declined": ("declined", "withdrawn")}
# The way forward: Keep, Mark as sent and Back to… follow it, past the steps left out.
FORWARD = ["to_consider", "kept", "prepared", "submitted", "published"]


# One rule for a page on a platform, on the contribution and on the page line that copies it:
# two rules that disagree would let a value through here that the line then refuses.
PUBLIC_URL_RE = re.compile(r"https?://[^\s/]+\S*")


def valid_public_url(url):
    return bool(url and PUBLIC_URL_RE.fullmatch(url))


def clean_filename(name):
    """A bare file name, or False. Folders, control characters and dot names are refused."""
    name = (name or "").strip()
    if (not name or "/" in name or "\\" in name or name in (".", "..")
            or any(ord(c) < 32 for c in name) or len(name) > 255):
        return False
    return name


class BfPhotoContribution(models.Model):
    _name = "bf.photo.contribution"
    _description = "Photo contribution to a platform"
    _order = "date_submitted desc, id desc"
    _rec_name = "filename"

    filename = fields.Char(
        required=True,
        help="Name of the file as it was sent, e.g. PXL_20261202_190910476__Lakeside.jpg. "
             "The RAW sort finds the capture instant in this name.")
    platform = fields.Selection(PLATFORMS, required=True)
    state = fields.Selection(selection="_state_selection", required=True, default="submitted",
                             group_expand="_expand_states")
    retouch_service = fields.Boolean(compute="_compute_retouch_service",
                                     help="The retouch service runs here (🪄, Adjust, Ask Gen again).")
    date_submitted = fields.Date(string="Sent on", default=fields.Date.context_today)
    date_published = fields.Date(
        string="Published on", copy=False,
        help="Set when the photo is marked Published; cleared when it goes back to another status.")
    batch = fields.Char(help="The batch it was sent with, e.g. the folder 2026-12-03 - UPLOADED.")
    nc_path = fields.Char(
        string="File in Nextcloud",
        help="Path of the version that was sent, in the person's Nextcloud files, "
             "e.g. /Documents/Pexels/2026-12-03 - UPLOADED/PXL_….jpg. A link, never a copy.")
    public_url = fields.Char(string="Public page")
    alt_text = fields.Text(string="Alt text")
    keywords = fields.Char()
    location = fields.Char()
    source_path = fields.Char(
        string="Original in Nextcloud",
        help="The original in the person's library (Events), when the entry started as a candidate.")
    source_fileid = fields.Char(
        string="Nextcloud file id", readonly=True, copy=False, index=True,
        help="Id of the original in Nextcloud: it survives a rename or a move. The ingestion "
             "recognises a photo it has already seen by this id, whatever its name or date.")
    taken_on = fields.Date(string="Taken on")
    taken_at = fields.Datetime(
        string="Taken at",
        help="Capture instant (EXIF, read in Nextcloud): orders the photos of a day, whatever "
             "clock the camera named its files with.")
    thumb_ratio = fields.Float(
        compute="_compute_thumb_ratio", store=True, digits=(6, 4),
        help="Width over height of the thumbnail: the mosaic lays its rows out with it.")
    thumbnail = fields.Image(
        max_width=256, max_height=256,
        help="A small preview to choose from: never the photo itself, and without its metadata.")
    license = fields.Char()
    enhance_requested = fields.Datetime(
        string="Enhancement asked on", readonly=True, copy=False, index=True,
        help="Set by 🪄 Enhance the image; the retouch clears it once done.")
    enhance_setting = fields.Selection(
        [*ENHANCE_SETTINGS, MANUAL_SETTING], string="Retouch setting", readonly=True, copy=False,
        help="The setting last asked for with 🪄, or Adjusted by hand.")
    enhance_image_only = fields.Boolean(
        string="Image only", readonly=True, copy=False,
        help="The retouch redoes the image only (an adjustment, a crop): Gen is not asked again, "
             "the texts stay.")
    enhance_resolved = fields.Char(
        string="Setting Gen chose", readonly=True, copy=False,
        help="For Let Gen choose: the setting Gen chose last time, used again when only the image "
             "is redone.")
    # RAW (18.0.16.0.0): the retouch starts from the photo's RAW when, measured on the
    # photo, the RAW gives back detail its JPG lost in burnt-out whites. Written by the retouch.
    source_kind = fields.Selection(
        [("jpg", "JPG"), ("raw", "RAW")], string="Retouched from", readonly=True, copy=False,
        help="What the last retouch started from: the photo itself, or its RAW when the RAW gave "
             "back detail the photo had lost in burnt-out whites. A photo adjusted by hand always "
             "starts from the photo, so that the result matches the preview.")
    source_reason = fields.Char(
        string="Why this source", readonly=True, copy=False,
        help="The measure behind that choice, written by the retouch.")
    describe_requested = fields.Datetime(
        string="Texts asked again on", readonly=True, copy=False, index=True,
        help="Set by Ask Gen again: Gen looks at the photo as it is now and rewrites its alt text "
             "and keywords; the retouch clears it once done.")
    # Adjust (18.0.10.0.0): kept here, applied by the retouch to the original. See photo_adjust.
    edit_rotate = fields.Integer(string="Quarter turns", copy=False, help="0, 90, 180 or 270 degrees, clockwise.")
    edit_straighten = fields.Float(string="Straighten", digits=(4, 1), copy=False)
    edit_exposure = fields.Float(string="Exposure", digits=(3, 2), copy=False)
    edit_contrast = fields.Float(string="Contrast", digits=(4, 0), copy=False)
    edit_shadows = fields.Float(string="Shadows", digits=(4, 0), copy=False)
    edit_highlights = fields.Float(string="Highlights", digits=(4, 0), copy=False)
    edit_saturation = fields.Float(string="Saturation", digits=(4, 0), copy=False)
    edit_temperature = fields.Float(string="Temperature", digits=(4, 0), copy=False)
    edit_hue = fields.Float(string="Hue", digits=(4, 0), copy=False)
    enhance_error = fields.Char(string="Retouch problem", readonly=True, copy=False)
    describe_error = fields.Char(
        string="Texts problem", readonly=True, copy=False,
        help="Why Gen could not rewrite the texts last time (Ask Gen again); the image is not concerned.")
    nc_etag = fields.Char(
        string="Retouch etag", readonly=True, copy=False,
        help="The Nextcloud etag of the file the retouch last wrote. A file changed since "
             "(retouched by hand) is never overwritten by a later retouch.")
    # Where the photo was taken, read from Nextcloud. Private: a page only ever shows it rounded
    # to about 1 km (bf.photo.page.line map_lat/map_lon), and only when its author turns the map on.
    latitude = fields.Float(digits=(10, 7), readonly=True, copy=False)
    longitude = fields.Float(digits=(10, 7), readonly=True, copy=False)
    altitude = fields.Float(digits=(8, 1), readonly=True, copy=False)
    located = fields.Boolean(
        compute="_compute_located", store=True,
        help="The photo carries a position: it shows on the map.")
    rating = fields.Integer(default=0, help="Stars, 0 to 5 (keys 0 to 5 in the mosaic).")
    color = fields.Selection(COLORS, string="Colour label")
    crop_x = fields.Float(digits=(6, 5), copy=False)
    crop_y = fields.Float(digits=(6, 5), copy=False)
    crop_w = fields.Float(digits=(6, 5), copy=False)
    crop_h = fields.Float(digits=(6, 5), copy=False)
    crop_ratio = fields.Char(copy=False, help="The preset the crop was drawn with: free, 3:2, 4:5, 1:1, 16:9.")
    user_id = fields.Many2one(
        "res.users", string="Photographer", required=True, index=True, readonly=True,
        default=lambda self: self.env.user, ondelete="cascade",
        help="Always the person who records it; it cannot be handed to someone else.")
    active = fields.Boolean(default=True)
    gone_to_platform = fields.Boolean(
        compute="_compute_gone_to_platform", store=True,
        help="Submitted or published: the RAW of this photo is kept.")
    # 18.0.14.0.0: what the form offers, by the steps of the person reading it
    step_back = fields.Selection(
        selection="_state_selection", compute="_compute_steps",
        help="Where Back from Published takes this photo: Sent, or the step used before it.")
    step_ready = fields.Boolean(
        compute="_compute_steps", help="In a step a photo is sent from: it can be marked Published.")

    # 18.0.11.0.0: where the photo was found, and its content's SHA-1. Two photos of the same
    # name are two photos (IMG_0001.JPG of two cameras); the same content twice is one photo.
    storage_id = fields.Many2one(
        "bf.photo.storage", string="Storage", index=True, readonly=True, ondelete="set null", copy=False,
        help="The storage this photo was found in.")
    content_sha1 = fields.Char(
        string="SHA-1", index=True, readonly=True, copy=False,
        help="The SHA-1 of the original's content: the same photo is never proposed twice, "
             "whatever its name or folder.")

    _sql_constraints = [
        ("sha1_platform_user_unique", "unique(user_id, platform, content_sha1)",
         "This photo is already in your contributions for this platform."),
        ("rating_range", "CHECK(rating >= 0 AND rating <= 5)", "A rating goes from 0 to 5 stars."),
    ]

    @api.depends("latitude", "longitude")
    def _compute_located(self):
        for rec in self:
            rec.located = bool(rec.latitude or rec.longitude)

    @api.model
    def _expand_states(self, states, domain):
        """The columns of the pipeline board, in its order: every step the person uses, even
        empty, and a step they left out only while it holds photos (18.0.14.0.0)."""
        off = self._steps_off()
        return [s for s in PIPELINE if s not in off or s in states]

    # --- 18.0.14.0.0: the steps each person uses ------------------------------------------

    @api.model
    def _steps_off(self):
        """The states the current person left out of their steps."""
        user = self.env.user
        return {state for step, field in STEP_FIELDS.items() if not user[field] for state in STEP_STATES[step]}

    @api.model
    def _step_after(self, state, off=None):
        """The first step in use after `state` on the way forward (Set aside counts as To
        consider). Published is always used: there is always one."""
        off = self._steps_off() if off is None else off
        at = FORWARD.index("to_consider" if state == "dismissed" else state)
        return next(s for s in FORWARD[at + 1:] if s not in off)

    @api.model
    def _step_before(self, state, off=None):
        """The last step in use before `state` on the way forward (To consider at worst)."""
        off = self._steps_off() if off is None else off
        return next(s for s in reversed(FORWARD[:FORWARD.index(state)]) if s not in off)

    @api.model
    def _ready_states(self, off=None):
        """The states a photo is sent from: Ready to upload (where the retouch puts it), and the
        step in use before Sent when Ready is left out."""
        return tuple(dict.fromkeys(("prepared", self._step_before("submitted", off))))

    @api.model
    def photo_steps(self):
        """The caller's steps, for the screens: what they use, the steps left out that still
        hold some of their photos ({state: count}), and where each move forward or back goes."""
        off = self._steps_off()
        optional = [s for states in STEP_STATES.values() for s in states]
        # how many photos each step that may be left out holds (the Steps… window says it)
        counts = dict(self._read_group([("user_id", "=", self.env.uid), ("state", "in", optional)],
                                       ["state"], ["__count"]))
        return {
            "use": {step: bool(self.env.user[field]) for step, field in STEP_FIELDS.items()},
            "off": [s for s in PIPELINE if s in off],
            "held": {s: n for s, n in counts.items() if s in off},
            "counts": counts,
            "keep_to": self._step_after("to_consider", off),
            "send_to": self._step_after("prepared", off),
            "back_to": self._step_before("published", off),
            "ready": list(self._ready_states(off)),
        }

    @api.model
    def get_view(self, view_id=None, view_type="form", **options):
        """The filters and the status bar of the steps the person left out are taken away (a
        filter stays, with a word, while its step holds photos). After the view cache: per person."""
        res = super().get_view(view_id, view_type, **options)
        if view_type not in ("search", "form"):
            return res
        steps = self.photo_steps()
        if not steps["off"]:
            return res
        node = etree.fromstring(res["arch"])
        if view_type == "search":
            for flt in node.iter("filter"):
                state = flt.get("name")
                if state not in steps["off"]:
                    continue
                if steps["held"].get(state):
                    flt.set("string", _("%s (not in your steps)", flt.get("string")))
                else:
                    flt.getparent().remove(flt)
        else:
            for fld in node.iter("field"):
                if fld.get("name") == "state" and fld.get("widget") == "bf_photo_statusbar":
                    # the photo's own status stays shown whatever it is
                    fld.set("statusbar_visible", ",".join(s for s in PIPELINE if s not in steps["off"]))
        res["arch"] = etree.tostring(node, encoding="unicode")
        return res

    @api.constrains("crop_x", "crop_y", "crop_w", "crop_h")
    def _check_crop(self):
        for rec in self:
            box = (rec.crop_x, rec.crop_y, rec.crop_w, rec.crop_h)
            if not any(box):
                continue
            x, y, w, h = box
            if (min(x, y) < 0 or w < CROP_MIN or h < CROP_MIN
                    or x + w > 1.0001 or y + h > 1.0001):
                raise ValidationError(_("The crop must stay inside the photo: %s", rec.filename))

    @api.depends("state")
    @api.depends_context("uid")
    def _compute_steps(self):
        off = self._steps_off()
        back, ready = self._step_before("published", off), self._ready_states(off)
        for rec in self:
            rec.step_back = back
            rec.step_ready = rec.state in ready

    @api.depends("state")
    def _compute_gone_to_platform(self):
        for rec in self:
            rec.gone_to_platform = rec.state in GONE_STATES

    @api.constrains("filename")
    def _check_filename(self):
        for rec in self:
            if clean_filename(rec.filename) != rec.filename:
                raise ValidationError(_("A file name, without folders: %s", rec.filename))

    @api.constrains("public_url")
    def _check_public_url(self):
        for rec in self:
            if rec.public_url and not valid_public_url(rec.public_url):
                raise ValidationError(_("The public page must be a web address (https://…)."))

    @api.onchange("platform")
    def _onchange_platform(self):
        if self.platform and not self.license:
            self.license = PLATFORM_LICENSE.get(self.platform, False)

    @api.depends("thumbnail")
    def _compute_thumb_ratio(self):
        for rec in self:
            ratio = 0.0
            if rec.thumbnail:
                try:
                    width, height = base64_to_image(rec.thumbnail).size
                    ratio = width / height if height else 0.0
                except Exception:  # noqa: BLE001 - an unreadable thumbnail lays out as 3:2
                    ratio = 0.0
            rec.thumb_ratio = ratio

    @api.model_create_multi
    def create(self, vals_list):
        for vals in vals_list:
            # A contribution is always its author's: never created for someone else,
            # which would also tell them apart (unique constraint versus access error).
            if self.env.uid != SUPERUSER_ID:
                vals["user_id"] = self.env.uid
            if vals.get("state") in ("to_consider", "dismissed", "kept") and "date_submitted" not in vals:
                vals["date_submitted"] = False  # a candidate has not been sent anywhere
            if vals.get("platform") and not vals.get("license"):
                vals["license"] = PLATFORM_LICENSE.get(vals["platform"], False)
            if vals.get("state") == "published" and not vals.get("date_published"):
                vals["date_published"] = fields.Date.context_today(self)
        recs = super().create(vals_list)
        recs.filtered(lambda r: r.state == "published")._sync_followed_pages()
        return recs

    def write(self, vals):
        # Record rules are checked before the write only: without this, a person could
        # hand their entry to someone else.
        if "user_id" in vals and self.env.uid != SUPERUSER_ID and any(
                rec.user_id.id != vals["user_id"] for rec in self):
            raise AccessError(_("A contribution cannot be handed to someone else."))
        if "state" in vals and self.env.context.get("bf_photos_board"):
            self._check_board_move(vals["state"])
        vals = dict(vals)
        if "state" in vals:
            # a request the retouch no longer handles in the new state would wait forever
            # and a failure there could never be retried: it would stay shown for good
            # (with no retouch service here, nothing handles one in any state)
            service = self._retouch_service()
            if vals["state"] not in ENHANCE_STATES or not service:
                vals.setdefault("enhance_requested", False)
                vals.setdefault("enhance_image_only", False)
                vals.setdefault("enhance_error", False)
            if vals["state"] != "prepared" or not service:
                vals.setdefault("describe_requested", False)
                vals.setdefault("describe_error", False)
        newly_published = self.browse()
        # what a following page copied from each photo: a line still holding it follows the change
        before = {rec.id: {f: rec[f] for f in SYNCED_FIELDS if f in vals} for rec in self} \
            if SYNCED_FIELDS & set(vals) else {}
        if "state" in vals and "date_published" not in vals:
            if vals["state"] == "published":
                newly_published = self.filtered(lambda r: r.state != "published")
            else:
                vals["date_published"] = False
        res = super().write(vals)
        if newly_published:
            today = fields.Date.context_today(self)
            super(BfPhotoContribution, newly_published).write({"date_published": today})
            for rec in newly_published.filtered(lambda r: not r.date_submitted):
                super(BfPhotoContribution, rec).write({"date_submitted": today})
        if {"state", "active", "platform", "nc_path"} & set(vals) or before:
            self._sync_followed_pages(before)
        return res

    def unlink(self):
        # a line tied to a deleted photo would become a hand-made one, kept on the page forever
        self.env["bf.photo.page.line"].sudo().search([("contribution_id", "in", self.ids)]).write(
            {"active": False})
        return super().unlink()

    def _sync_followed_pages(self, before=None):
        """The pages that follow their author's published photos on a platform, kept in step."""
        users = self.sudo().mapped("user_id")
        if users:
            self.env["bf.photo.page"].sudo().search([
                ("follow_platform", "!=", False), ("user_id", "in", users.ids)])._sync_followed(before)

    def _check_board_move(self, target):
        """A status written straight from the screen makes only the moves that need no confirmation.

        The screens move photos with move_to, which asks first. A write that bypasses it (an
        older client, a drag that slipped through) must not release the RAW of a photo already
        sent, nor redo a retouch, without the person having said yes.
        """
        self._check_move(target)
        warnings = self._move_warnings(target)
        if warnings:
            raise UserError("\n".join(warnings))

    def _check_move(self, target):
        """Refuse the moves that would leave a photo in a state its scripts cannot handle."""
        moving = self.filtered(lambda r: r.state != target)
        off = self._steps_off()
        if moving and target in off:
            raise UserError(_(
                "%s is not one of your steps (Steps… in the mosaic, or your preferences): put it "
                "back to move photos there.", dict(self._fields["state"]._description_selection(self.env))[target]))
        if target != "prepared":
            return
        # 18.0.14.0.0: without Kept, Ready takes the original, as without the retouch
        if self._retouch_service() and "kept" not in off:
            if moving.filtered(lambda r: not r.nc_path):
                raise UserError(_(
                    "Ready to upload is where the retouch puts a photo once its file is made: move it "
                    "to Kept and it gets there by itself."))
        else:
            # no retouch here: the batch sends the original, so there must be one
            lost = moving.filtered(lambda r: not r.nc_path and not r.source_path)
            if lost:
                raise UserError(_(
                    "%s has no file in the library: it cannot be made ready to upload.",
                    ", ".join(lost.mapped("filename"))))

    def _move_warnings(self, target):
        """What moving these photos to `target` would set off, one sentence per consequence."""
        moving = self.filtered(lambda r: r.state != target)
        warnings = []
        leaving = moving.filtered(lambda r: r.state in GONE_STATES)
        if leaving and target not in GONE_STATES:
            warnings.append(_(
                "%(count)s photo(s) went to a platform. Outside Sent and Published, the register no "
                "longer says so: a RAW that is not filed under RAW/ yet can be purged again "
                "(as soon as the photo is set aside).", count=len(leaving)))
        if target == "kept" and self._retouch_service():
            redone = moving.filtered(lambda r: r.nc_path)
            if redone:
                warnings.append(_(
                    "%(count)s photo(s) already have a retouched version. Back to Kept, the retouch "
                    "is done again from the original, over that file.", count=len(redone)))
        return warnings

    def move_warnings(self, target):
        """The consequences to confirm before move_to (the screens ask this first)."""
        self._check_state(target)
        self._check_move(target)
        return self._move_warnings(target)

    def _check_state(self, target):
        if target not in dict(STATES):
            raise UserError(_("Unknown status: %s", target))

    def move_to(self, target, confirmed=False):
        """Move these photos to `target`, by hand, from any status.

        When the move has a consequence (see _move_warnings), nothing moves unless `confirmed`
        names it: the warnings come back, for the screen to ask. `confirmed` is the list of
        warnings the person said yes to (a consequence that appeared since is asked again), or
        True. Returns {"moved": n} otherwise.
        """
        self._check_state(target)
        self._check_move(target)
        warnings = self._move_warnings(target)
        if warnings and confirmed is not True and set(warnings) - set(confirmed or []):
            return {"confirm": warnings}
        recs = self.filtered(lambda r: r.state != target)
        if not recs:
            return {"moved": 0}
        # confirmed here: the board's guard, carried by the Pipeline's context, has nothing to add
        recs = recs.with_context(bf_photos_board=False)
        if target in GONE_STATES:
            # a move by hand dates the sending; it names no batch (the batch CSV lists by name)
            today = fields.Date.context_today(self)
            for rec in recs:
                rec.write({"state": target, "date_submitted": rec.date_submitted or today})
        else:
            recs.write({"state": target})
        return {"moved": len(recs)}

    def _download_paths(self):
        """The files of this photo that may be downloaded, best first: the retouched or sent
        version (nc_path), then the original. Bound to the folders a page may show."""
        from .bf_photo_page import PHOTO_EXT, clean_path  # bf_photo_page imports this module
        roots = self.env["bf.photo.page"]._roots()
        paths = [clean_path(p, roots, PHOTO_EXT) for p in (self.nc_path, self.source_path)]
        return [p for i, p in enumerate(paths) if p and p not in paths[:i]]

    def _download_files(self):
        """([(record, path, size)] of the files found, [file names of the photos not found]).

        The best file of each photo that Nextcloud has: the retouched or sent one, else the
        original. Reserved to the photo pages group, like the previews.
        """
        if not self.env.user.has_group("bf_photos.group_photo_pages"):
            raise AccessError(_("Downloading photos is reserved to the photo pages group."))
        Page = self.env["bf.photo.page"].sudo()
        wanted = {rec.id: rec._download_paths() for rec in self}
        paths = [p for ps in wanted.values() for p in ps]
        sizes = Page._nc_sizes(paths) if paths else {}
        found, missing = [], []
        for rec in self:
            path = next((p for p in wanted[rec.id] if p in sizes), None)
            if path is None:
                missing.append(rec.filename)
            else:
                found.append((rec, path, sizes[path]))
        return found, missing

    def download_plan(self):
        """How to download these photos: the file of each (retouched, else original), in
        batches of at most DOWNLOAD_MAX_BYTES and DOWNLOAD_MAX_FILES.

        Returns {"batches": [[ids]], "sizes": [bytes of each batch], "bytes": total,
        "missing": [file names]}. Each batch is one file to fetch from /bf_photos/download:
        a photo alone, or a .zip.
        """
        found, missing = self._download_files()
        batches, sizes = [], []
        for rec, _path, size in found:
            if not batches or sizes[-1] + size > DOWNLOAD_MAX_BYTES or len(batches[-1]) >= DOWNLOAD_MAX_FILES:
                batches.append([])
                sizes.append(0)
            batches[-1].append(rec.id)
            sizes[-1] += size
        return {"batches": batches, "sizes": sizes, "bytes": sum(sizes), "missing": missing}

    def action_download(self):
        """Download these photos (form button, list action): each one retouched if it has been,
        else the original; several come as .zip files (see download_plan)."""
        return {"type": "ir.actions.client", "tag": "bf_photos.download", "params": {"ids": self.ids}}

    def action_open_viewer(self):
        """The photo viewer (stars, colour, crop, 🪄, before / after, move, download) on these photos."""
        return {
            "type": "ir.actions.client",
            "tag": "bf_photos.candidates_mosaic",
            "name": self[:1].filename if len(self) == 1 else _("Photos"),
            "params": {"ids": self.ids, "open": self[:1].id},
        }

    @api.model
    def _retouch_service(self):
        return str2bool(self.env["ir.config_parameter"].sudo().get_param(RETOUCH_PARAM) or "0", False)

    @api.model
    def _state_selection(self):
        # a kept photo waits for the retouch only where there is one
        kept = _("Kept · waiting for retouch") if self._retouch_service() else _("Kept")
        return [(key, kept if key == "kept" else label) for key, label in [
            ("to_consider", _("To consider")),
            ("dismissed", _("Set aside")),
            ("kept", ""),
            ("prepared", _("Ready to upload")),
            ("submitted", _("Sent · in review")),
            ("published", _("Published")),
            ("declined", _("Declined")),
            ("withdrawn", _("Withdrawn")),
        ]]

    @api.model
    def retouch_service_enabled(self):
        """Whether the retouch service runs here (the screens show 🪄 and Adjust only then)."""
        return self._retouch_service()

    def _compute_retouch_service(self):
        service = self._retouch_service()
        for rec in self:
            rec.retouch_service = service

    def _require_retouch_service(self):
        if not self._retouch_service():
            raise UserError(_("The retouch service is not set up here: 🪄, Adjust and Ask Gen "
                              "again need it."))

    def _nextcloud_base(self):
        base = (self.env["ir.config_parameter"].sudo().get_param(URL_PARAM) or "").strip().rstrip("/")
        parts = urlsplit(base)
        if parts.scheme not in ("https", "http") or not parts.netloc:
            return False
        return base

    def action_open_nextcloud(self):
        self.ensure_one()
        return self._open_in_nextcloud(self.nc_path)

    def _open_in_nextcloud(self, path):
        base = self._nextcloud_base()
        if not base:
            raise UserError(_("The photo library of this household is not open yet."))
        if not path:
            raise UserError(_("This contribution has no file in Nextcloud."))
        folder, _sep, name = ("/" + path.strip().lstrip("/")).rpartition("/")
        url = f"{base}/apps/files/files?dir={quote(folder or '/')}&scrollto={quote(name)}"
        return {"type": "ir.actions.act_url", "url": url, "target": "new"}

    def _check_keep_confirmed(self, target="kept"):
        """Keeping a photo that has a retouched file redoes it over that file: asked first.

        Context `bf_photos_confirmed`: the warnings the person said yes to (keep_warnings), or
        True. A warning they did not see is refused.
        """
        warnings = self._move_warnings(target)
        confirmed = self.env.context.get("bf_photos_confirmed")
        if not warnings or confirmed is True or not set(warnings) - set(confirmed or []):
            return
        raise UserError("\n\n".join(warnings + [_("Confirm it with Move to… or the status bar.")]))

    def _to_keep_first(self):
        """Of these photos, those 🪄 or a crop keeps first (see _keep_to_retouch)."""
        return self.filtered(lambda r: r.state in RETOUCHABLE_STATES and (
            r.state not in ENHANCE_STATES or r.state == "prepared" and not r.nc_path))

    def keep_warnings(self):
        """What keeping these photos first, before 🪄 or a crop, would set off (asked first)."""
        return self._to_keep_first()._move_warnings("kept")

    def action_keep(self):
        """A candidate is kept: it becomes Prepared once retouched and described (outside Odoo).

        18.0.14.0.0: to the next step the person uses (Ready, Sent or Published when Kept is
        left out; a move into Sent or Published dates the sending, as by hand).
        """
        recs = self.filtered(lambda r: r.state in ("to_consider", "dismissed"))
        target = self._step_after("to_consider")
        recs._check_keep_confirmed(target)
        recs.move_to(target, confirmed=True)  # asked just above
        return True

    def action_set_aside(self):
        self.filtered(lambda r: r.state in ("to_consider", "kept", "prepared")).write({"state": "dismissed"})
        return True

    def action_reconsider(self):
        self.filtered(lambda r: r.state == "dismissed").write({"state": "to_consider"})
        return True

    def _keep_to_retouch(self, what):
        """These photos, those that can be retouched, kept first when they are not yet.

        Retouching a photo is choosing it: one To consider or Set aside moves to Kept (asked
        first when it has a retouched file, see _check_keep_confirmed). A photo that went to a
        platform is left out (refused when it is alone). A Ready one without its file is kept
        again: the retouch has nothing to redo for it.
        """
        recs = self.filtered(lambda r: r.state in RETOUCHABLE_STATES)
        if not recs:
            raise UserError(what)
        keep = recs._to_keep_first()
        keep._check_keep_confirmed()
        keep.with_context(bf_photos_board=False).write({"state": "kept"})
        return recs

    def request_enhance(self, setting):
        """Ask the retouch to redo these photos with `setting`, within the minute.

        A setting of the 🪄 window replaces Adjusted by hand (the sliders stay stored, unused).
        """
        if setting not in dict(ENHANCE_SETTINGS):
            raise UserError(_("Unknown retouch setting: %s", setting))
        self._request_render(setting, image_only=False)
        return True

    def _request_render(self, setting, image_only):
        self._require_retouch_service()
        recs = self._keep_to_retouch(_(
            "A photo that went to a platform is not retouched: the file there would no longer be "
            "the one here."))
        recs.write({"enhance_requested": fields.Datetime.now(), "enhance_setting": setting,
                    "enhance_image_only": image_only, "enhance_error": False})
        return recs

    def adjustments(self):
        """The stored adjustments of this photo, as photo_adjust names them."""
        self.ensure_one()
        return photo_adjust.clean({name: self[f"edit_{name}"] for name in photo_adjust.RANGES})

    def set_adjustments(self, edits, box=False, ratio="free"):
        """Save "Adjust": the turn, straightening and crop always, the sliders as the photo's
        setting (Adjusted by hand) when one of them is moved, or when the photo already was.

        The retouch redoes the image only, from the original, within the minute: Gen is not
        asked again (Ask Gen again rewrites the texts). `box` is the crop in the turned and
        straightened frame ({x, y, w, h}, fractions), false for none.
        """
        self.ensure_one()
        self._require_retouch_service()
        if ratio not in CROP_RATIOS:
            raise UserError(_("Unknown crop shape: %s", ratio))
        unknown = set(edits or {}) - set(photo_adjust.RANGES)
        if unknown:
            raise UserError(_("Unknown adjustment: %s", ", ".join(sorted(unknown))))
        clean = photo_adjust.clean(edits)
        # a slider moved makes the photo Adjusted by hand; otherwise its setting stays, by hand
        # included (sliders put back to 0 keep it by hand until a 🪄 setting is chosen)
        setting = MANUAL_SETTING[0] if photo_adjust.has_tones(clean) else (self.enhance_setting or "minimal")
        recs = self._request_render(setting, image_only=True)
        vals = {f"edit_{name}": value for name, value in clean.items()}
        vals.update(self._crop_vals(box, ratio))
        recs.write(vals)
        return True

    def request_describe(self):
        """Ask Gen again: it looks at the photo as it is now (cropped, adjusted) and rewrites
        its alt text and keywords, within the minute. Only once the photo is ready (a photo
        kept is described when it is prepared)."""
        self._require_retouch_service()
        recs = self.filtered(lambda r: r.state == "prepared" and r.nc_path)
        if not recs:
            raise UserError(_("Gen describes a photo once it is ready to upload."))
        # a failed render stays shown: only the texts are asked again
        recs.write({"describe_requested": fields.Datetime.now(), "describe_error": False})
        return True

    def action_retry_enhance(self):
        """Ask again, with the same setting, the retouches that failed."""
        self._require_retouch_service()
        failed = self.filtered(lambda r: r.enhance_error and r.state in ENHANCE_STATES)
        if not failed:
            raise UserError(_("No failed retouch among these photos."))
        # asked again as it was asked: Adjusted by hand stays, an image-only redo stays one
        for setting, image_only in {(r.enhance_setting, r.enhance_image_only) for r in failed}:
            failed.filtered(lambda r, s=setting, i=image_only: (r.enhance_setting, r.enhance_image_only) == (s, i)
                            )._request_render(setting or "minimal", image_only=image_only)
        return True

    @api.model
    def retry_failed_enhance(self):
        """Ask again every failed retouch of the caller's (the mosaic's banner): a render as it
        was asked, texts as texts."""
        self._require_retouch_service()
        mine = [("user_id", "=", self.env.uid)]
        failed = self.search(mine + [("enhance_error", "!=", False), ("enhance_requested", "=", False),
                                     ("state", "in", ENHANCE_STATES)])
        texts = self.search(mine + [("describe_error", "!=", False), ("describe_requested", "=", False),
                                    ("state", "=", "prepared"), ("nc_path", "!=", False)])
        if failed:
            failed.action_retry_enhance()
        if texts:
            texts.request_describe()
        return len(failed | texts)

    def set_crop(self, box, ratio="free"):
        """Crop the photo to `box` ({x, y, w, h}, fractions of the original turned upright,
        then turned and straightened as Adjust says), or remove the crop with a false `box`;
        the retouch redoes the image within the minute, without asking Gen again.

        The original is never touched: the box is kept here and the retouched file is
        rendered again from the original, with the setting last asked for.
        """
        self._require_retouch_service()  # before anything is kept or written
        if ratio not in CROP_RATIOS:
            raise UserError(_("Unknown crop shape: %s", ratio))
        recs = self._keep_to_retouch(_(
            "A photo that went to a platform is not cropped: the file there would no longer be "
            "the one here."))
        recs.write(self._crop_vals(box, ratio))
        for setting in set(recs.mapped("enhance_setting")):
            recs.filtered(lambda r, s=setting: r.enhance_setting == s)._request_render(
                setting or "minimal", image_only=True)
        return True

    @api.model
    def _crop_vals(self, box, ratio):
        if not box:
            return {"crop_x": 0, "crop_y": 0, "crop_w": 0, "crop_h": 0, "crop_ratio": False}
        try:
            vals = {f"crop_{k}": round(float(box[k]), 5) for k in ("x", "y", "w", "h")}
        except (KeyError, TypeError, ValueError) as e:
            raise UserError(_("A crop is a box: x, y, width and height.")) from e
        # a box drawn up to the edge may overshoot it by a rounding error, and only that
        # is trimmed: a box really outside the photo is refused by _check_crop
        for side, origin in (("crop_w", "crop_x"), ("crop_h", "crop_y")):
            over = vals[origin] + vals[side] - 1
            if 0 < over <= 0.001:
                vals[side] = round(1 - vals[origin], 5)
        vals["crop_ratio"] = ratio
        return vals

    @api.model
    def enhance_queue(self):
        """The caller's 🪄 queue: waiting, failed, and whether the retouch looks stopped."""
        if not self._retouch_service():
            # nothing runs the queue: a request left from when it ran is not shown as waiting
            return {"service": False, "waiting": 0, "failed": 0, "oldest": False, "stalled_minutes": 0}
        mine = [("user_id", "=", self.env.uid)]
        waiting = self.search(mine + ["|", ("enhance_requested", "!=", False), ("describe_requested", "!=", False)])
        asked = [d for d in waiting.mapped("enhance_requested") + waiting.mapped("describe_requested") if d]
        oldest = min(asked) if asked else False
        stalled = bool(oldest) and (fields.Datetime.now() - oldest).total_seconds() > ENHANCE_STALLED_MINUTES * 60
        return {
            "service": self._retouch_service(),
            "waiting": len(waiting),
            # what retry_failed_enhance can ask again, and nothing else
            "failed": self.search_count(mine + ["|", "&", "&", ("enhance_error", "!=", False),
                                                ("enhance_requested", "=", False),
                                                ("state", "in", ENHANCE_STATES),
                                                "&", "&", ("describe_error", "!=", False),
                                                ("describe_requested", "=", False),
                                                ("state", "=", "prepared")]),
            "oldest": fields.Datetime.to_string(oldest) if oldest else False,
            "stalled_minutes": int((fields.Datetime.now() - oldest).total_seconds() // 60) if stalled else 0,
        }

    @api.model
    def day_stats(self, days):
        """For each day taken (ISO dates), how many photos were looked at and how many chosen."""
        days = [d for d in (days or []) if d][:400]
        if not days:
            return {}
        mine = [("user_id", "=", self.env.uid), ("taken_on", "in", days)]
        stats = {d: {"seen": 0, "chosen": 0} for d in days}
        for day, count in self._read_group(mine, ["taken_on:day"], ["__count"]):
            stats[fields.Date.to_string(day)]["seen"] = count
        for day, count in self._read_group(mine + [("state", "in", CHOSEN_STATES)], ["taken_on:day"], ["__count"]):
            stats[fields.Date.to_string(day)]["chosen"] = count
        return stats

    def action_open_enhance(self):
        return {
            "type": "ir.actions.act_window",
            "res_model": "bf.photo.enhance",
            "view_mode": "form",
            "target": "new",
            "name": _("🪄 Enhance the image"),
            "context": {"active_model": self._name, "active_ids": self.ids},
        }

    # --- 18.0.11.0.0: the mosaic's tabs, orders and views ---------------------------------

    @api.model
    def web_read_group(self, domain, fields, groupby, limit=None, offset=0, orderby=False, lazy=True):
        """The Pipeline opens with Set aside folded (thousands of cards), and every empty column."""
        res = super().web_read_group(domain, fields, groupby, limit=limit, offset=offset,
                                     orderby=orderby, lazy=lazy)
        first = groupby[0] if isinstance(groupby, (list, tuple)) and groupby else groupby
        if first == "state" and self.env.context.get("bf_photos_board"):
            for group in res.get("groups", []):
                count = group.get("state_count", group.get("__count", 0))
                group["__fold"] = group.get("state") in FOLDED_STATES or not count
        return res

    @api.model
    def tab_counts(self, domain=None):
        """{state: number of photos} for the mosaic's tabs, within `domain` (the search)."""
        groups = self._read_group(list(domain or []), ["state"], ["__count"])
        return {state: count for state, count in groups}

    @api.model
    def mosaic_index(self, domain=None, sort="date"):
        """The groups the mosaic shows, in order, with their days: what it loads page by page.

        {"segments": [{key, label, domain, count, days: [[day or False, count], ...]}], "total"}.
        `sort`: date (one group), published (Published first), pipeline (the pipeline's order),
        rating (5 stars first), source (by storage). Days newest first, undated last.
        """
        domain = list(domain or [])
        if sort not in MOSAIC_SORTS:
            sort = "date"
        field = {"date": None, "published": "state", "pipeline": "state",
                 "rating": "rating", "source": "storage_id"}[sort]
        groupby = ([field] if field else []) + ["taken_on:day"]
        rows = self._read_group(domain, groupby, ["__count"])
        by_key, storages = {}, {}
        for row in rows:
            key, day, count = row if field else (None, *row)
            if field == "storage_id":
                storages[key.id] = key
                key = key.id or False
            elif field == "rating":
                key = key or 0
            by_key.setdefault(key, []).append([fields.Date.to_string(day) if day else False, count])
        if sort == "date":
            keys = list(by_key)
        elif sort in ("published", "pipeline"):
            keys = [k for k in (PUBLISHED_FIRST if sort == "published" else PIPELINE) if k in by_key]
        elif sort == "rating":
            keys = sorted(by_key, reverse=True)
        else:
            keys = sorted((k for k in by_key if k), key=lambda k: (storages[k].sequence, storages[k].name or "", k))
            keys += [False] if False in by_key else []
        labels = dict(self._fields["state"]._description_selection(self.env))
        segments = []
        for key in keys:
            days = by_key[key]
            # newest first, undated last: the order the photos are read in (MOSAIC_ORDER)
            days = sorted((d for d in days if d[0]), key=lambda d: d[0], reverse=True) + [d for d in days if not d[0]]
            if sort == "date":
                seg = {"key": "all", "label": False, "domain": []}
            elif sort in ("published", "pipeline"):
                seg = {"key": key, "label": labels.get(key, key), "domain": [["state", "=", key]]}
            elif sort == "rating":
                seg = {"key": f"r{key}", "label": "★" * key if key else _("No star"), "domain": [["rating", "=", key]]}
            elif key:
                seg = {"key": f"s{key}", "label": storages[key].display_name, "domain": [["storage_id", "=", key]]}
            else:
                seg = {"key": "s0", "label": _("No storage"), "domain": [["storage_id", "=", False]]}
            seg["days"] = days
            seg["count"] = sum(d[1] for d in days)
            segments.append(seg)
        return {"segments": segments, "total": sum(s["count"] for s in segments), "order": MOSAIC_ORDER}

    @api.model
    def fill_content_sha1(self, values, platform="pexels"):
        """{id: sha1} read by a storage's script: written on the caller's photos that have none.

        A SHA-1 another photo of theirs already carries (the same content twice) is not written:
        those ids come back, for the script to say so. Returns {"written": n, "same": [ids]}.
        """
        values = {int(k): (v or "").lower() for k, v in (values or {}).items()}
        values = {k: v for k, v in values.items() if len(v) == 40 and all(c in "0123456789abcdef" for c in v)}
        recs = self.with_context(active_test=False).search(
            [("id", "in", list(values)), ("user_id", "=", self.env.uid), ("content_sha1", "=", False)])
        taken = set(self.with_context(active_test=False).search(
            [("user_id", "=", self.env.uid), ("platform", "=", platform), ("content_sha1", "in", list(values.values()))]
        ).mapped("content_sha1"))
        ids, shas, same = [], [], []
        for rec in recs.sorted("id"):  # the oldest photo keeps its content's SHA-1
            sha = values[rec.id]
            if rec.platform != platform or sha in taken:
                same.append(rec.id)
                continue
            ids.append(rec.id)
            shas.append(sha)
            taken.add(sha)
        if ids:
            # in SQL: the identity of a file is not an edit of the photo. Its write date stays,
            # which the server script reads as « changed after it was trashed »
            recs.flush_recordset()
            self.env.cr.execute(SQL(
                "UPDATE bf_photo_contribution c SET content_sha1 = v.sha "
                "FROM unnest(%s::int[], %s::varchar[]) AS v(id, sha) WHERE c.id = v.id", ids, shas))
            recs.invalidate_recordset(["content_sha1"])
        return {"written": len(ids), "same": same}

    @api.model
    def action_open_view(self, view, domain=None, name=None):
        """The Pipeline or the List, on the photos the mosaic shows (its tab and its search)."""
        xmlid = {"pipeline": "bf_photos.action_pipeline", "list": "bf_photos.action_photo_list"}.get(view)
        if not xmlid:
            raise UserError(_("Unknown view: %s", view))
        action = self.env["ir.actions.act_window"]._for_xml_id(xmlid)
        if domain:
            action["domain"] = list(domain)
            # the list's default filter would hide part of what the mosaic showed
            action["context"] = {"bf_photos_board": 1} if view == "pipeline" else {}
        if name:
            action["display_name"] = action["name"] = name
        return action

    def action_open_original(self):
        self.ensure_one()
        return self._open_in_nextcloud(self.source_path)

    def _upload_batch_name(self):
        """Today's batch, named like the folders of the batches already sent."""
        return f"{fields.Date.context_today(self)} - UPLOADED"

    def action_prepare_batch(self):
        """Copy the kept photos to a dated folder of the platform, to be dragged onto its upload page.

        Pexels has no upload API: the person sends the folder from their computer. The copy
        is made inside Nextcloud by the household's service account (create right only on
        the platform folder); the original stays in Events.
        """
        from .bf_photo_page import PHOTO_EXT, clean_path  # bf_photo_page imports this module

        if not self.env.user.has_group("bf_photos.group_photo_pages"):
            raise AccessError(_("Preparing a batch reads Nextcloud with the household's service account."))
        # 18.0.14.0.0: or the step used before Sent, when the person left Ready out
        recs = self.filtered(lambda r: r.state in self._ready_states())
        if not recs:
            raise UserError(_("Select kept photos (state Prepared) to put in the batch."))
        if any(r.platform != "pexels" for r in recs):
            raise UserError(_("Only Pexels batches are prepared here for now."))
        Page = self.env["bf.photo.page"].sudo()
        roots = Page._roots()
        batch = self._upload_batch_name()
        folder = f"{UPLOAD_ROOTS['pexels']}/{batch}"
        svc_folder = Page._nc_path(folder)
        base, user, password = Page._nc()
        dav = f"{base}/remote.php/dav/files/{quote(user, safe='')}"
        sources = {}
        for rec in recs:
            # the retouched version when there is one, else the original
            src = clean_path(rec.nc_path or rec.source_path, roots, PHOTO_EXT)
            svc_src = src and Page._nc_path(src)
            if not svc_src:
                raise UserError(_("%s has no file in the library that can be copied.", rec.filename))
            sources[rec] = (svc_src, src.rsplit("/", 1)[1])
        # 18.0.11.0.0: two photos may share a name (two cameras' IMG_0001.JPG). In the batch
        # folder, a name another photo has, or will have, takes the photo's id: the 412 below
        # ("already copied") would otherwise point the second one at the first one's copy.
        names = {}
        for rec, (_svc, name) in sources.items():
            names.setdefault(name.lower(), []).append(rec)
        taken = self.with_context(active_test=False).search([
            ("user_id", "=", self.env.uid), ("id", "not in", recs.ids),
            ("nc_path", "in", [f"{folder}/{name}" for _svc, name in sources.values()])]).mapped("nc_path")
        for rec, (svc, name) in list(sources.items()):
            if len(names[name.lower()]) > 1 or f"{folder}/{name}" in taken:
                stem, dot, ext = name.rpartition(".")
                sources[rec] = (svc, f"{stem}__{rec.id}.{ext}" if dot else f"{name}__{rec.id}")
        if not svc_folder:
            raise UserError(_("The service account does not see the folder %s.", UPLOAD_ROOTS["pexels"]))
        try:
            r = requests.request("MKCOL", dav + quote(svc_folder), auth=(user, password), timeout=TIMEOUT)
            if r.status_code not in (201, 405):  # 405: the folder is already there
                raise UserError(_("Nextcloud refused to create %(folder)s (%(code)s).",
                                  folder=folder, code=r.status_code))
            done = self.browse()
            for rec, (svc_src, name) in sources.items():
                dest = f"{folder}/{name}"
                r = requests.request("COPY", dav + quote(svc_src), auth=(user, password), timeout=TIMEOUT,
                                     headers={"Destination": dav + quote(Page._nc_path(dest)),
                                              "Overwrite": "F"})
                if r.status_code not in (201, 204, 412):  # 412: already copied in this batch
                    raise UserError(_("Nextcloud refused to copy %(file)s (%(code)s); "
                                      "%(n)s photo(s) copied before it.",
                                      file=name, code=r.status_code, n=len(done)))
                # the copy is a new file: the retouch etag of the old path would refuse every redo
                rec.write({"nc_path": dest, "batch": batch,
                           "nc_etag": (r.headers.get("ETag") if r.status_code != 412 else False) or False})
                done |= rec
        except requests.RequestException as e:
            raise UserError(_("Nextcloud did not answer: %s", e)) from e
        csv_name = self._put_batch_csv(Page, dav, (user, password), folder, batch)
        message = _("%(n)s photo(s) in %(folder)s. Drag that folder onto pexels.com/upload, "
                    "then mark them as sent.", n=len(recs), folder=folder)
        if csv_name:
            message += " " + _("Alt text and keywords: %s.", csv_name)
        else:
            message += " " + _("The alt text CSV could not be written: the photos are copied all the same.")
        return {
            "type": "ir.actions.client",
            "tag": "display_notification",
            "params": {
                "type": "success" if csv_name else "warning",
                "sticky": True,
                "title": _("Batch ready"),
                "message": message,
                "next": {"type": "ir.actions.client", "tag": "soft_reload"},
            },
        }

    def _put_batch_csv(self, Page, dav, auth, folder, batch):
        """Write the batch's alt text CSV next to its photos; its file name, or False.

        Every photo of the batch so far (a second preparation the same day adds to it), in
        the columns the import reads back. The service account may create but not modify:
        when the file is already there, a new one is written, named with the time.
        """
        rows = self.search([("batch", "=", batch), ("platform", "=", "pexels"),
                            ("user_id", "=", self.env.uid)], order="taken_at, filename")
        buf = io.StringIO()
        writer = csv.writer(buf, quoting=csv.QUOTE_ALL, lineterminator="\n")
        writer.writerow(["File", "Location", "Alt text", "Keywords"])
        for rec in rows:
            name = (rec.nc_path or "").rsplit("/", 1)[-1] or rec.filename
            writer.writerow([name, rec.location or "", rec.alt_text or "", rec.keywords or ""])
        body = buf.getvalue().encode("utf-8-sig")
        now = fields.Datetime.context_timestamp(self, fields.Datetime.now())
        for csv_name in (BATCH_CSV, BATCH_CSV.replace(".csv", f" {now:%H-%M-%S}.csv")):
            target = Page._nc_path(f"{folder}/{csv_name}")
            try:
                r = requests.request("PUT", dav + quote(target), data=body, auth=auth, timeout=TIMEOUT,
                                 headers={"If-None-Match": "*", "Content-Type": "text/csv; charset=utf-8"})
            except requests.RequestException:
                return False
            if r.status_code in (201, 204):
                return csv_name
            if r.status_code != 412:  # 412: already there, try the next name
                return False
        return False

    def action_mark_submitted(self):
        """The batch went to the platform: the kept photos become submitted, dated today.

        18.0.14.0.0: from Ready to upload or the step used before Sent; to Published, dated
        today, when the person left Sent out.
        """
        off = self._steps_off()
        recs = self.filtered(lambda r: r.state in self._ready_states(off))
        if not recs:
            raise UserError(_("Select kept photos (state Prepared) that you have sent."))
        target = self._step_after("prepared", off)
        today = fields.Date.context_today(self)
        for rec in recs:
            rec.write({"state": target, "date_submitted": today,
                       "batch": rec.batch or self._upload_batch_name()})
        return {"type": "ir.actions.client", "tag": "soft_reload"}

    def action_mark_published(self, public_url=False):
        """The platform accepted the photo: marked by hand, from Sent (or Ready to upload when it
        went up without being marked Sent). Its page on the platform can come with it."""
        recs = self.filtered(lambda r: r.state in ("submitted",) + self._ready_states())
        if not recs:
            raise UserError(_("Only photos sent to the platform, or ready to upload, can be marked Published."))
        if public_url and len(recs) > 1:
            raise UserError(_("One page on the platform per photo: mark them one at a time to give it."))
        for rec in recs:
            vals = {"state": "published", "batch": rec.batch or self._upload_batch_name()}
            if public_url:
                vals["public_url"] = public_url.strip()
            rec.write(vals)
        return True

    def action_unmark_published(self):
        """Marked Published by mistake: back to Sent · in review.

        18.0.14.0.0: or to the step used before it when Sent is left out, a move by hand
        (out of Sent and Published, asked first: see _move_warnings).
        """
        recs = self.filtered(lambda r: r.state == "published")
        target = self._step_before("published")
        if target == "submitted":
            recs.write({"state": "submitted"})
            return True
        res = recs.move_to(target, confirmed=self.env.context.get("bf_photos_confirmed"))
        if res.get("confirm"):
            raise UserError("\n\n".join(res["confirm"] + [_("Confirm it with Move to… or the status bar.")]))
        return True

    def action_open_public_url(self):
        self.ensure_one()
        if not self.public_url:
            raise UserError(_("No public page yet."))
        return {"type": "ir.actions.act_url", "url": self.public_url, "target": "new"}

    @api.model
    def gone_filenames(self):
        """File names of the caller's photos that went to a platform.

        Read by the RAW sort of the workstation: a RAW whose photo is listed is kept.
        Always the caller's own contributions, whatever their rights.
        """
        # Archived entries count too: tidying the list must not release a RAW.
        recs = self.with_context(active_test=False).search(
            [("user_id", "=", self.env.uid), ("gone_to_platform", "=", True)])
        return sorted(set(recs.mapped("filename")))
