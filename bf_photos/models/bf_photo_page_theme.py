"""18.0.15.0.0: the theme of a shared page.

A theme is its author's own, or global (18.0.15.1.0: made by an administrator, offered to
every author): colours, fonts, a photo behind the title or the whole page, the size and spacing
of the rows, and the page's figures. A person sets one as their default in their preferences; a
page follows it unless it is given another theme. Without any, a page keeps its look's own
style. About, links and the footer are the author's own blocks (bf.photo.author), not a theme's.

What reaches the page is built here from checked values only: a colour is ``#rrggbb``, every
other choice a key of a table below, and the texts are escaped by the page's template. Nothing
an author types is ever written into the page's style as it is.
"""
import re

from odoo import _, api, fields, models
from odoo.exceptions import AccessError, UserError, ValidationError

COLOR_RE = re.compile(r"^#[0-9a-fA-F]{6}$")

# key: (label, background, text, accent); "look": the look's own colours
PALETTES = {
    "paper": ("Paper", "#fbfaf7", "#23211d", "#b0532c"),
    "night": ("Night", "#111418", "#e8eaed", "#2a6fa8"),
    "forest": ("Forest", "#f3f5ef", "#1f2a1f", "#3d7a4a"),
    "sand": ("Sand", "#f6efe4", "#3a2f24", "#a8611f"),
    "ocean": ("Ocean", "#0f2233", "#e6f0f7", "#1f7fa8"),
}
PALETTE_SELECTION = ([("look", "As the look")] + [(k, v[0]) for k, v in PALETTES.items()]
                     + [("custom", "My colours")])

SYSTEM_SANS = 'system-ui, -apple-system, "Segoe UI", sans-serif'
# key: (label, CSS family, the font file served by the module or None). The files are the
# fonts' Latin subsets, under the SIL Open Font License (static/fonts/OFL.txt): served by
# Symbifox itself, never fetched from a font service that would see each visitor.
FONTS = {
    "system": ("System", SYSTEM_SANS, None),
    "inter": ("Inter", f'"Inter", {SYSTEM_SANS}', "Inter.woff2"),
    "lexend": ("Lexend", f'"Lexend", {SYSTEM_SANS}', "Lexend.woff2"),
    "montserrat": ("Montserrat", f'"Montserrat", {SYSTEM_SANS}', "Montserrat.woff2"),
    "newsreader": ("Newsreader", '"Newsreader", Georgia, serif', "Newsreader.woff2"),
    "classic": ("Classic serif", '"Iowan Old Style", "Palatino Linotype", Palatino, Georgia, serif', None),
}
FONT_SELECTION = [("look", "As the look")] + [(k, v[0]) for k, v in FONTS.items()]
FONT_FAMILY = {"Inter.woff2": "Inter", "Lexend.woff2": "Lexend", "Montserrat.woff2": "Montserrat",
               "Newsreader.woff2": "Newsreader"}

BACKGROUNDS = [("none", "None"), ("header", "Behind the title"), ("page", "The whole page")]
ROW_HEIGHTS = {"s": 170, "m": 240, "l": 320}
SPACINGS = {"none": 0, "tight": 4, "airy": 14}
CORNERS = {"square": 0, "rounded": 10}

# WCAG 2.1: text of normal size needs a contrast of 4.5:1 with its background
MIN_CONTRAST = 4.5
LOOK_ACCENT = "#29abe2"  # the looks' own accent (the page's template)
DARK_ON_ACCENT = "#10202a"


def luminance(color):
    """The relative luminance of a ``#rrggbb`` colour (WCAG 2.1)."""
    def channel(c):
        c = c / 255
        return c / 12.92 if c <= 0.03928 else ((c + 0.055) / 1.055) ** 2.4
    r, g, b = (int(color[i:i + 2], 16) for i in (1, 3, 5))
    return 0.2126 * channel(r) + 0.7152 * channel(g) + 0.0722 * channel(b)


def contrast(a, b):
    la, lb = sorted((luminance(a), luminance(b)), reverse=True)
    return (la + 0.05) / (lb + 0.05)


def safe_url(url):
    """The address of a link as it may go on the page: https only, without spaces or quotes."""
    url = (url or "").strip()
    if not re.match(r"^https://[^\s\"'<>\\]+$", url, re.IGNORECASE):
        return False
    return url


def check_moved_to_own(records, field, vals):
    """A record moved to another page (or theme) by a write: only to one of the writer's own.
    Odoo checks the record rules of a write BEFORE it (on where the record is), never after
    (on where it goes): without this, one's own text, link or photo could be written onto
    someone else's public page (18.0.15.0.0)."""
    if field not in vals or records.env.su or not vals[field]:
        return
    target = records.env[records._fields[field].comodel_name].sudo().browse(vals[field]).exists()
    if not target or target.user_id != records.env.user:
        raise AccessError(_("This can only be moved to one of your own pages or themes."))


def is_admin(env):
    return env.su or env.user.has_group("base.group_system")


class BfPhotoPageTheme(models.Model):
    """A theme is the style of a page: colours, fonts, background photo, layout, figures.
    One's own, or global (18.0.15.1.0): made by an administrator, worn by any author as it is
    or copied to be changed. The blocks (about, links, footer) are the author's own:
    bf.photo.author."""
    _name = "bf.photo.page.theme"
    _description = "Photo page theme"
    _order = "is_global desc, name, id"

    name = fields.Char(required=True, translate=True)
    user_id = fields.Many2one("res.users", string="Author", default=lambda self: self.env.user,
                              ondelete="cascade", index=True, readonly=True)
    is_global = fields.Boolean(
        string="Global", readonly=True, copy=False, index=True,
        default=lambda self: self._global_by_default(),
        help="Offered to every author of pages, who wears it as it is or makes a copy of it to "
             "change. Only an administrator makes or changes one.")
    can_edit = fields.Boolean(compute="_compute_can_edit")
    active = fields.Boolean(default=True)

    palette = fields.Selection(
        PALETTE_SELECTION, string="Colours", default="look", required=True,
        help="As the look: the look's own colours (Mosaic follows the visitor's light or dark "
             "mode). A palette, or your own colours.")
    color_bg = fields.Char(string="Background", default="#ffffff")
    color_fg = fields.Char(string="Text", default="#222222")
    color_accent = fields.Char(string="Accent", default="#29abe2",
                               help="Buttons, the map's counts, the scroller's mark.")
    contrast = fields.Float(compute="_compute_contrast", digits=(4, 1),
                            help="How the text stands out from the background: 4.5 at least reads "
                                 "well (WCAG).")
    contrast_low = fields.Boolean(compute="_compute_contrast")

    font_title = fields.Selection(FONT_SELECTION, string="Font of the titles", default="look", required=True)
    font_text = fields.Selection(FONT_SELECTION, string="Font of the text", default="look", required=True)

    background = fields.Selection(
        BACKGROUNDS, string="Background photo", default="none", required=True,
        help="A photo of the page behind its title, or behind the whole page (darkened or "
             "lightened so the text stays readable). The page's cover photo, else its first "
             "landscape photo.")

    row_height = fields.Selection([("look", "As the look"), ("s", "Small"), ("m", "Medium"), ("l", "Large")],
                                  string="Size of the photos", default="look", required=True,
                                  help="A visitor can still change it with the page's Size slider.")
    spacing = fields.Selection([("look", "As the look"), ("none", "None"), ("tight", "Tight"), ("airy", "Airy")],
                               string="Space between the photos", default="look", required=True)
    corners = fields.Selection([("look", "As the look"), ("square", "Square"), ("rounded", "Rounded")],
                               default="look", required=True)

    show_stats = fields.Boolean(string="The page's figures",
                                help="Under the title: the number of photos, of days and of places.")

    @api.depends("is_global", "user_id")
    @api.depends_context("uid")
    def _compute_can_edit(self):
        admin = is_admin(self.env)
        for theme in self:
            theme.can_edit = admin if theme.is_global else theme.user_id == self.env.user

    @api.constrains("is_global", "user_id")
    def _check_owner(self):
        for theme in self:
            if theme.is_global == bool(theme.user_id):
                raise ValidationError(_("A theme is either global or someone's own."))

    @api.depends("palette", "color_bg", "color_fg")
    def _compute_contrast(self):
        for theme in self:
            colors = theme._colors()
            theme.contrast = round(contrast(colors[0], colors[1]), 1) if colors else 0.0
            theme.contrast_low = bool(colors) and theme.contrast < MIN_CONTRAST

    @api.constrains("color_bg", "color_fg", "color_accent")
    def _check_colors(self):
        for theme in self:
            for name in ("color_bg", "color_fg", "color_accent"):
                value = theme[name]
                if value and not COLOR_RE.match(value):
                    raise ValidationError(_("%(field)s: a colour is written #rrggbb, for example #1f7fa8.",
                                            field=theme._fields[name].get_description(self.env)["string"]))

    @api.model
    def _global_by_default(self):
        """An administrator who has no pages of their own makes global themes."""
        return is_admin(self.env) and not self.env.user.has_group("bf_photos.group_photo_pages")

    @api.model_create_multi
    def create(self, vals_list):
        for vals in vals_list:
            if "is_global" not in vals and "default_is_global" not in self.env.context:
                vals["is_global"] = self._global_by_default()
            if vals.get("is_global", self.env.context.get("default_is_global")):
                if not is_admin(self.env):
                    raise AccessError(_("Only an administrator makes a global theme."))
                vals["user_id"] = False
            else:
                vals["is_global"] = False
                vals["user_id"] = self.env.uid  # one's own theme, whatever the form sent
        return super().create(vals_list)

    def write(self, vals):
        vals.pop("user_id", None)
        vals.pop("is_global", None)
        res = super().write(vals)
        if {"background", "active"} & set(vals):
            # a background photo no longer asked for: its large copy goes, as when a page changes
            self._pages_wearing()._drop_other_covers()
        return res

    def unlink(self):
        self.check_access("unlink")
        # a theme that comes with the module would come back at the next upgrade (noupdate
        # records are recreated when their XML id is gone): archived, it stays archived
        if self.env["ir.model.data"].sudo().search_count(
                [("model", "=", self._name), ("res_id", "in", self.ids), ("module", "=", "bf_photos")]):
            raise UserError(_("A theme that comes with the module is archived, not deleted."))
        # the database empties the pages' theme without a write: their large copies, the same way
        pages = self._pages_wearing()
        res = super().unlink()
        pages.invalidate_recordset()
        pages._drop_other_covers()
        return res

    def _pages_wearing(self):
        """The pages that may wear these themes: given them, or following them as the default
        (a global theme: anyone's pages)."""
        return self.env["bf.photo.page"].sudo().with_context(active_test=False).search(
            ["|", ("theme_id", "in", self.ids), ("user_id.bf_photo_page_theme_id", "in", self.ids)])

    def action_copy_mine(self):
        """A copy of one's own, to change: a global theme is worn as it is."""
        self.ensure_one()
        mine = self.copy({"name": _("%s (my copy)", self.name)})
        return {"type": "ir.actions.act_window", "res_model": self._name, "res_id": mine.id,
                "view_mode": "form", "target": "current"}

    def _colors(self):
        """(background, text, accent) as ``#rrggbb``, or False for the look's own colours."""
        self.ensure_one()
        if self.palette in PALETTES:
            return PALETTES[self.palette][1:]
        if self.palette == "custom":
            colors = tuple((c or "").strip() for c in (self.color_bg, self.color_fg, self.color_accent))
            if all(COLOR_RE.match(c) for c in colors):
                return colors
        return False

    def _font_files(self):
        """The font files the page loads: those of the fonts chosen, each once."""
        self.ensure_one()
        files = []
        for key in (self.font_title, self.font_text):
            file = FONTS.get(key, (None, None, None))[2]
            if file and file not in files:
                files.append(file)
        return files

    def _css(self, cover_url=False):
        """The page's own style: CSS custom properties and a few rules, from checked values."""
        self.ensure_one()
        root, rules = [], []
        colors = self._colors()
        # the text of the links' buttons: white, or dark when white reads poorly on the accent
        accent = colors[2] if colors else LOOK_ACCENT
        on_accent = ("#ffffff" if contrast(accent, "#ffffff") >= contrast(accent, DARK_ON_ACCENT)
                     else DARK_ON_ACCENT)
        root.append(f"--on-accent: {on_accent}")
        if colors:
            bg, fg, accent = colors
            scheme = "dark" if luminance(bg) < 0.2 else "light"
            root += [f"color-scheme: {scheme}", f"--bg: {bg}", f"--fg: {fg}", f"--accent: {accent}",
                     f"--tile: color-mix(in srgb, {fg} 8%, {bg})"]
        if self.font_title in FONTS:
            root.append(f"--title-font: {FONTS[self.font_title][1]}")
        if self.font_text in FONTS:
            root.append(f"--text-font: {FONTS[self.font_text][1]}")
        if self.row_height in ROW_HEIGHTS:
            root.append(f"--rowh: {ROW_HEIGHTS[self.row_height]}px")
        if self.spacing in SPACINGS:
            root.append(f"--gap: {SPACINGS[self.spacing]}px")
        if self.corners in CORNERS:
            root.append(f"--radius: {CORNERS[self.corners]}px")
        for file in self._font_files():
            rules.append(f'@font-face {{ font-family: "{FONT_FAMILY[file]}"; '
                         f'src: url("/bf_photos/static/fonts/{file}") format("woff2"); '
                         'font-weight: 100 900; font-display: swap; }')
        if root:
            # body.themed: after the looks' own rules, and stronger than them
            rules.append(f"body.themed {{ {'; '.join(root)}; }}")
        if self.row_height in ROW_HEIGHTS:
            small = max(ROW_HEIGHTS[self.row_height] * 5 // 8, 110)
            rules.append(f"@media (max-width: 600px) {{ body.themed {{ --rowh: {small}px; }} }}")
        if self.background == "page" and cover_url and re.match(r"^/photos/r/[\w/.-]+$", cover_url):
            rules.append(f'body.bg-page::before {{ background-image: url("{cover_url}"); }}')
        css = "\n".join(rules)
        # written as it is inside the page's <style>: never a character that could close it
        return "" if re.search(r"[<>\\]", css) else css


class BfPhotoAuthor(models.Model):
    """The blocks of an author's shared pages (18.0.15.1.0): about, links and footer, on all of
    their pages whatever the theme. One record per author, theirs only."""
    _name = "bf.photo.author"
    _description = "Photo page blocks"
    _rec_name = "user_id"

    user_id = fields.Many2one("res.users", string="Author", required=True, default=lambda self: self.env.user,
                              ondelete="cascade", index=True, readonly=True)
    about = fields.Text(string="About",
                        help="A few words at the end of your pages: who you are, the story of the photos.")
    link_ids = fields.One2many("bf.photo.author.link", "author_id", string="Links", copy=True)
    footer = fields.Text(help="At the bottom of your pages: a signature, a copyright notice or the "
                              "licence of the photos.")

    _sql_constraints = [("user_uniq", "unique(user_id)", "Each author has one set of page blocks.")]

    @api.model_create_multi
    def create(self, vals_list):
        if not self.env.su:
            for vals in vals_list:
                vals["user_id"] = self.env.uid
        return super().create(vals_list)

    def write(self, vals):
        if not self.env.su:
            vals.pop("user_id", None)
        return super().write(vals)

    @api.model
    def _of(self, user):
        return self.sudo().search([("user_id", "=", user.id)], limit=1)

    @api.model
    def action_open_mine(self):
        mine = self.search([("user_id", "=", self.env.uid)], limit=1) or self.create({})
        return {"type": "ir.actions.act_window", "name": _("My page blocks"), "res_model": self._name,
                "res_id": mine.id, "view_mode": "form", "target": "current"}


class BfPhotoAuthorLink(models.Model):
    _name = "bf.photo.author.link"
    _description = "Photo page link"
    _order = "sequence, id"

    author_id = fields.Many2one("bf.photo.author", required=True, ondelete="cascade", index=True)
    sequence = fields.Integer(default=10)
    label = fields.Char(required=True, help="E.g. My photos on Pexels")
    url = fields.Char(string="Address", required=True, help="https://… only")

    def write(self, vals):
        check_moved_to_own(self, "author_id", vals)
        return super().write(vals)

    @api.constrains("url")
    def _check_url(self):
        for link in self:
            if not safe_url(link.url):
                raise ValidationError(_("A link's address starts with https://, without spaces: %s",
                                        link.url))
