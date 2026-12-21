"""18.0.15.0.0: the theme of a shared page (colours, fonts, background photo, rows,
figures), a text under a group, and the map on and open on arrival by default.
18.0.15.1.0: global themes, and the author's own blocks (about, links, footer)."""
import base64
import importlib.util
import pathlib
import re
from unittest.mock import patch

from odoo.exceptions import AccessError, UserError, ValidationError
from odoo.tests import HttpCase, TransactionCase, new_test_user, tagged

from ..models.bf_photo_page_theme import FONTS, MIN_CONTRAST, PALETTES, contrast, safe_url
from ..controllers.pages import BfPhotoPages
from .test_pages import EV, _setup, naive


@tagged("post_install", "-at_install")
class TestThemes(TransactionCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        _setup(cls.env)
        groups = "base.group_user,bf_photos.group_photo_pages"
        cls.alex = new_test_user(cls.env, login="alex_l15", groups=groups)
        cls.sam = new_test_user(cls.env, login="sam_l15", groups=groups)
        cls.admin = new_test_user(cls.env, login="admin_l15", groups="base.group_user,base.group_system")
        cls.Theme = cls.env["bf.photo.page.theme"]
        cls.Page = cls.env["bf.photo.page"]
        cls.Author = cls.env["bf.photo.author"]
        cls.notebook = cls.env.ref("bf_photos.theme_light_notebook")

    def _theme(self, user=None, **vals):
        return self.Theme.with_user(user or self.alex).create({"name": "Mine", **vals})

    def _blocks(self, user=None, **vals):
        return self.Author.with_user(user or self.alex).create(vals)

    def _page(self, user=None, **vals):
        vals.setdefault("slug", "trip-l15")
        return self.Page.with_user(user or self.alex).create({"name": "Trip", **vals})

    # --- colours ------------------------------------------------------------------------------

    def test_a_colour_is_written_rrggbb_only(self):
        for bad in ("red", "#fff", "#12345g", "#123456; } body { display: none",
                    "#123456</style><script>alert(1)</script>", "url(x)"):
            with self.assertRaises(ValidationError, msg=bad):
                self._theme(palette="custom", color_bg=bad)
        theme = self._theme(palette="custom", color_bg="#AbCdEf", color_fg="#101010", color_accent="#1f7fa8")
        self.assertEqual(theme._colors(), ("#AbCdEf", "#101010", "#1f7fa8"))

    def test_palettes_read_well(self):
        for key, (_label, bg, fg, accent) in PALETTES.items():
            self.assertGreaterEqual(contrast(bg, fg), MIN_CONTRAST, key)
            self.assertGreaterEqual(contrast(accent, "#ffffff"), MIN_CONTRAST, f"{key}: white on its accent")

    def test_contrast_warned(self):
        poor = self._theme(palette="custom", color_bg="#888888", color_fg="#777777")
        self.assertTrue(poor.contrast_low)
        self.assertLess(poor.contrast, MIN_CONTRAST)
        good = self._theme(palette="custom", color_bg="#ffffff", color_fg="#222222")
        self.assertFalse(good.contrast_low)
        self.assertAlmostEqual(good.contrast, 15.9, places=1)
        self.assertFalse(self._theme().contrast_low, "the look's own colours: nothing to warn")

    # --- the page's style ---------------------------------------------------------------------

    def test_style_only_from_checked_values(self):
        theme = self._theme(palette="custom", color_bg="#0f2233", color_fg="#e6f0f7", color_accent="#1f7fa8",
                            font_title="newsreader", font_text="inter", row_height="l", spacing="airy",
                            corners="rounded")
        css = theme._css()
        self.assertIn("--bg: #0f2233", css)
        self.assertIn("color-scheme: dark", css, "a dark background asks for dark controls")
        self.assertIn('--title-font: "Newsreader"', css)
        self.assertIn('--text-font: "Inter"', css)
        self.assertIn("--rowh: 320px", css)
        self.assertIn("--gap: 14px", css)
        self.assertIn("--radius: 10px", css)
        self.assertEqual(re.findall(r"/bf_photos/static/fonts/(\w+\.woff2)", css),
                         ["Newsreader.woff2", "Inter.woff2"], "the files of the fonts chosen, each once")
        self.assertNotIn("<", css)
        # a colour that reached the base without the form (by SQL): left out, never written
        self.env.cr.execute("UPDATE bf_photo_page_theme SET color_bg = %s WHERE id = %s",
                            ["#000000;}</style><script>", theme.id])
        theme.invalidate_recordset()
        self.assertFalse(theme._colors())
        self.assertNotIn("script", theme._css())
        self.assertNotIn("--bg", theme._css())

    def test_nothing_that_closes_the_style(self):
        theme = self._theme(font_title="inter")
        self.assertIn("Inter", theme._css())
        with patch.dict("odoo.addons.bf_photos.models.bf_photo_page_theme.FONTS",
                        {"inter": ("Inter", "x</style><script>alert(1)</script>", None)}):
            self.assertEqual(theme._css(), "", "a value able to close the <style>: no style at all")

    def test_as_the_look_writes_nothing(self):
        self.assertEqual(self._theme()._css(), "body.themed { --on-accent: #10202a; }",
                         "nothing chosen: the look's own style, dark text on its light blue accent")
        same = self._theme(font_title="inter", font_text="inter")
        self.assertEqual(same._css().count("@font-face"), 1)
        system = self._theme(font_title="system", font_text="classic")
        self.assertNotIn("@font-face", system._css(), "the device's own fonts: no file")

    def test_font_files_exist(self):
        fonts = pathlib.Path(__file__).parent.parent / "static/fonts"
        for key, (_label, _css, file) in FONTS.items():
            if file:
                self.assertTrue((fonts / file).is_file(), key)
                self.assertEqual((fonts / file).read_bytes()[:4], b"wOF2", key)
        self.assertIn("SIL OPEN FONT LICENSE", (fonts / "OFL.txt").read_text())

    def test_background_photo_address_checked(self):
        theme = self._theme(background="page")
        self.assertIn('url("/photos/r/5/c/abc/s/tok-EN_1")', theme._css("/photos/r/5/c/abc/s/tok-EN_1"))
        for bad in ('/photos/r/5/c/a"/s/x', "https://elsewhere.test/x.jpg", "/photos/r/5/c/a)/s/x"):
            self.assertNotIn("url(", theme._css(bad), bad)

    # --- links --------------------------------------------------------------------------------

    def test_links_https_only(self):
        blocks = self._blocks()
        Link = self.env["bf.photo.author.link"].with_user(self.alex)
        for bad in ("javascript:alert(1)", "http://example.test", "https://a b.test", 'https://x.test/"onmouseover=',
                    "//example.test", "data:text/html,x"):
            with self.assertRaises(ValidationError, msg=bad):
                Link.create({"author_id": blocks.id, "label": "x", "url": bad})
            self.assertFalse(safe_url(bad), bad)
        link = Link.create({"author_id": blocks.id, "label": "Pexels", "url": " https://www.pexels.com/@me "})
        self.assertEqual(safe_url(link.url), "https://www.pexels.com/@me")

    # --- ownership ----------------------------------------------------------------------------

    def test_a_theme_is_its_authors_own(self):
        theme = self._theme(palette="night")
        self.assertEqual(theme.user_id, self.alex)
        self.assertFalse(self.Theme.with_user(self.sam).search([("id", "=", theme.id)]))
        with self.assertRaises(AccessError):
            theme.with_user(self.sam).read(["palette"])
        given = self.Theme.with_user(self.sam).create({"name": "For Alex", "user_id": self.alex.id})
        self.assertEqual(given.user_id, self.sam, "a theme is made for oneself")
        given.with_user(self.sam).write({"user_id": self.alex.id})
        self.assertEqual(given.user_id, self.sam, "and is not handed to someone else")
        self.assertFalse(theme.is_global)
        with self.assertRaises(AccessError):
            self.Theme.with_user(self.sam).create({"name": "For all", "is_global": True})
        theme.with_user(self.alex).write({"is_global": True})
        self.assertFalse(theme.is_global, "an own theme does not become global by a write")

    def test_a_page_wears_its_authors_themes_only(self):
        theirs = self._theme(self.sam)
        with self.assertRaises(ValidationError):
            self._page(theme_id=theirs.id)
        with self.assertRaises(ValidationError):
            self.alex.with_user(self.alex).write({"bf_photo_page_theme_id": theirs.id})

    def test_someone_elses_theme_is_never_worn(self):
        page = self._page()
        theirs = self._theme(self.sam, palette="night")
        # past the constraints (by SQL): set aside all the same
        self.env.cr.execute("UPDATE bf_photo_page SET theme_id = %s WHERE id = %s", [theirs.id, page.id])
        self.env.cr.execute("UPDATE res_users SET bf_photo_page_theme_id = %s WHERE id = %s", [theirs.id, self.alex.id])
        self.env.invalidate_all()
        self.assertFalse(page._theme())

    def test_default_theme_then_the_pages_own(self):
        page = self._page()
        self.assertFalse(page._theme(), "no theme: the look's own style")
        default = self._theme(background="header")
        self.alex.with_user(self.alex).write({"bf_photo_page_theme_id": default.id})
        self.assertEqual(page._theme(), default, "the default theme, set in one's preferences")
        self.assertTrue(page.uses_cover, "a photo behind the title: the page shows a large copy")
        own = self._theme(background="none")
        page.with_user(self.alex).theme_id = own
        self.assertEqual(page._theme(), own, "the page's own theme wins")
        self.assertFalse(page._uses_cover())
        own.with_user(self.alex).active = False
        self.assertEqual(page._theme(), default, "an archived theme is set aside: the default again")
        default.with_user(self.alex).active = False
        self.assertFalse(page._theme())
        journal = self._page(slug="journal-l15", template="journal")
        self.assertFalse(journal._theme())
        self.assertTrue(journal._uses_cover(), "a travel journal keeps its cover")

    def test_text_on_the_accent_reads(self):
        for vals, on in (({"palette": "sand"}, "#ffffff"), ({"palette": "ocean"}, "#ffffff"),
                         ({"palette": "custom", "color_accent": "#f2d16b"}, "#10202a")):
            self.assertIn(f"--on-accent: {on}", self._theme(**vals)._css(), vals)

    # --- moving a record to someone else's page or theme ---------------------------------------

    def test_nothing_is_moved_onto_someone_elses_page(self):
        mine = self._page(group_by="place", line_ids=[(0, 0, {"nc_path": f"{EV}/m.jpg", "place": "Lakeside"})])
        theirs = self._page(self.sam, slug="sam-l15", line_ids=[(0, 0, {"nc_path": f"{EV}/s.jpg"})])
        mine.with_user(self.alex).action_list_groups()
        note = mine.note_ids.with_user(self.alex)
        with self.assertRaises(AccessError):
            note.write({"page_id": theirs.id, "text": "On Sam's page"})
        line = mine.line_ids.with_user(self.alex)
        with self.assertRaises(AccessError):
            line.write({"page_id": theirs.id})
        other = self._page(slug="other-l15")
        note.write({"page_id": other.id})
        self.assertEqual(note.page_id, other, "to one's own page: allowed")
        link = self.env["bf.photo.author.link"].with_user(self.alex).create(
            {"author_id": self._blocks().id, "label": "Mine", "url": "https://example.test"})
        with self.assertRaises(AccessError):
            link.write({"author_id": self._blocks(self.sam).id})
        self.assertEqual(theirs.sudo().note_ids, self.env["bf.photo.page.note"])

    # --- large copies ----------------------------------------------------------------------------

    def test_a_large_copy_no_longer_asked_for_goes(self):
        theme = self._theme(background="header")
        page = self._page(theme_id=theme.id, line_ids=[(0, 0, {"nc_path": f"{EV}/c.jpg"})])
        line = page.line_ids
        line.sudo().write({"nc_fileid": "9", "ratio": 1.5, "cover": base64.b64encode(b"x"), "cover_key": "k"})
        self.assertEqual(page._cover(), line)
        theme.with_user(self.alex).background = "none"
        self.assertFalse(line.cover_key, "the theme no longer asks for a background photo")
        # the page follows a default theme with a background photo...
        self.alex.with_user(self.alex).write({"bf_photo_page_theme_id": self._theme(background="page").id})
        page.with_user(self.alex).theme_id = False
        line.sudo().write({"cover": base64.b64encode(b"x"), "cover_key": "k"})
        self.assertTrue(page._uses_cover())
        # ...then another default theme, without one: only the preferences changed
        self.alex.with_user(self.alex).write({"bf_photo_page_theme_id": self._theme().id})
        self.assertFalse(line.cover_key, "the default theme the page now wears asks for none")
        line.sudo().write({"cover": base64.b64encode(b"x"), "cover_key": "k"})
        page.with_user(self.alex).theme_id = self._theme(background="header")
        line.sudo().write({"cover": base64.b64encode(b"x"), "cover_key": "k"})
        page.theme_id.with_user(self.alex).unlink()
        self.assertFalse(line.cover_key, "its theme deleted, the page asks for none")
        self.assertFalse(self.alex.copy({"login": "alex_l15_copy"}).sudo().bf_photo_page_theme_id,
                         "a copied user starts without a theme: none of theirs yet")

    # --- global themes (18.0.15.1.0) -----------------------------------------------------------

    def test_four_global_themes_come_ready(self):
        shipped = self.Theme.with_user(self.alex).search([("is_global", "=", True)])
        for xmlid in ("light_notebook", "dark_gallery", "magazine", "forest_walk"):
            theme = self.env.ref(f"bf_photos.theme_{xmlid}")
            self.assertIn(theme, shipped, "read by every author")
            self.assertFalse(theme.user_id)
            self.assertTrue(theme._css(), "each has a style of its own")
        self.assertEqual(self.notebook.with_context(lang="en_US").name, "Light notebook")

    def test_a_global_theme_changed_by_an_administrator_only(self):
        mine = self.notebook.with_user(self.alex)
        self.assertFalse(mine.can_edit)
        with self.assertRaises(AccessError):
            mine.write({"palette": "night"})
        with self.assertRaises(AccessError):
            mine.unlink()
        theirs = self.notebook.with_user(self.admin)
        self.assertTrue(theirs.can_edit)
        theirs.write({"palette": "ocean"})
        self.assertEqual(self.notebook.palette, "ocean")
        made = self.Theme.with_user(self.admin).create({"name": "Winter", "palette": "night"})
        self.assertTrue(made.is_global, "an administrator who has no pages of their own makes global themes")
        self.assertTrue(made.is_global)
        self.assertFalse(made.user_id)
        self.assertIn(made, self.Theme.with_user(self.sam).search([]), "offered to every author")
        with self.assertRaises(AccessError):
            self.Theme.with_user(self.sam).browse(made.id).write({"name": "Mine now"})

    def test_a_page_wears_a_global_theme(self):
        page = self._page(theme_id=self.notebook.id)
        self.assertEqual(page._theme(), self.notebook)
        self.assertTrue(page._uses_cover(), "its background photo behind the title")
        page.with_user(self.alex).theme_id = False
        self.alex.with_user(self.alex).write({"bf_photo_page_theme_id": self.env.ref("bf_photos.theme_magazine").id})
        self.assertEqual(page._theme(), self.env.ref("bf_photos.theme_magazine"), "as the default theme too")
        self.env.ref("bf_photos.theme_magazine").with_user(self.admin).active = False
        self.assertFalse(page._theme(), "an archived global theme is set aside")
        with self.assertRaises(UserError):
            self.notebook.with_user(self.admin).unlink()
        winter = self.Theme.with_user(self.admin).create({"name": "Winter"})
        winter.with_user(self.admin).unlink()
        self.assertFalse(winter.exists(), "one made here can be deleted")

    def test_a_copy_of_a_global_theme_is_ones_own(self):
        action = self.notebook.with_user(self.alex).action_copy_mine()
        copy = self.Theme.browse(action["res_id"])
        self.assertEqual(copy.user_id, self.alex)
        self.assertFalse(copy.is_global)
        self.assertEqual((copy.palette, copy.font_title, copy.background), ("paper", "newsreader", "header"))
        self.assertIn("(my copy)", copy.name)
        copy.with_user(self.alex).palette = "night"
        self.assertEqual(self.notebook.palette, "paper", "the global theme stays as it was")
        self.assertFalse(self.Theme.with_user(self.sam).search([("id", "=", copy.id)]))

    def test_a_global_theme_changed_drops_the_large_copies_it_no_longer_asks_for(self):
        page = self._page(self.sam, slug="sam-cover-l15", theme_id=self.notebook.id,
                          line_ids=[(0, 0, {"nc_path": f"{EV}/c.jpg"})])
        line = page.line_ids
        line.sudo().write({"nc_fileid": "9", "ratio": 1.5, "cover": base64.b64encode(b"x"), "cover_key": "k"})
        follows = self._page(slug="alex-cover-l15", line_ids=[(0, 0, {"nc_path": f"{EV}/d.jpg"})])
        self.alex.with_user(self.alex).write({"bf_photo_page_theme_id": self.notebook.id})
        other = follows.line_ids
        other.sudo().write({"nc_fileid": "10", "ratio": 1.5, "cover": base64.b64encode(b"x"), "cover_key": "k"})
        self.notebook.with_user(self.admin).background = "none"
        self.assertFalse(line.cover_key, "on someone else's page too")
        self.assertFalse(other.cover_key, "and on a page that follows it as the default")

    # --- the author's blocks (18.0.15.1.0) ------------------------------------------------------

    def test_blocks_are_their_authors_own(self):
        first = self.Author.with_user(self.alex).action_open_mine()
        again = self.Author.with_user(self.alex).action_open_mine()
        self.assertEqual(first["res_id"], again["res_id"], "one set of blocks per author")
        blocks = self.Author.browse(first["res_id"])
        self.assertEqual(blocks.user_id, self.alex)
        blocks.with_user(self.alex).write({"about": "Mine", "user_id": self.sam.id})
        self.assertEqual(blocks.user_id, self.alex, "not handed to someone else")
        with self.assertRaises(AccessError):
            blocks.with_user(self.sam).read(["about"])
        given = self.Author.with_user(self.sam).create({"user_id": self.alex.id})
        self.assertEqual(given.user_id, self.sam, "made for oneself")

    def test_blocks_leave_the_themes_on_upgrade(self):
        cr = self.env.cr
        old = self._theme(palette="night")
        default = self._theme()
        self.alex.sudo().bf_photo_page_theme_id = default
        sams = self._theme(self.sam)
        draft = self._theme(self.sam)
        kim = new_test_user(self.env, login="kim_l15", groups="base.group_user,bf_photos.group_photo_pages")
        kims = self._theme(kim)
        self._page(self.sam, slug="sam-wears-l15", theme_id=sams.id)
        self.env.flush_all()  # the migration reads the database, as an upgrade finds it
        # the 15.0.0 columns and links, as an upgraded database still has them
        cr.execute("ALTER TABLE bf_photo_page_theme ADD COLUMN about text, ADD COLUMN footer text")
        cr.execute("""CREATE TABLE bf_photo_page_theme_link (id serial, theme_id int, sequence int,
                      label varchar, url varchar)""")
        cr.execute("UPDATE bf_photo_page_theme SET about = 'Old', footer = 'F old' WHERE id = %s", [old.id])
        cr.execute("UPDATE bf_photo_page_theme SET about = 'Default', footer = 'F' WHERE id = %s", [default.id])
        cr.execute("UPDATE bf_photo_page_theme SET is_global = NULL WHERE id = %s", [sams.id])
        cr.execute("UPDATE bf_photo_page_theme SET about = 'Draft, not for the public' WHERE id IN %s",
                   [(draft.id, kims.id)])
        cr.execute("""INSERT INTO bf_photo_page_theme_link (theme_id, sequence, label, url) VALUES
                      (%s, 2, 'Two', 'https://two.test'), (%s, 1, 'One', 'https://one.test'),
                      (%s, 1, 'Sam', 'https://sam.test')""", [default.id, default.id, sams.id])
        path = pathlib.Path(__file__).parent.parent / "migrations/18.0.15.1.0/post-migrate.py"
        spec = importlib.util.spec_from_file_location("bf_photos_mig_151", path)
        mig = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mig)
        mig.migrate(cr, "18.0.15.0.0")
        alex = self.Author.search([("user_id", "=", self.alex.id)])
        self.assertEqual((alex.about, alex.footer), ("Default", "F"), "the default theme's blocks first")
        self.assertEqual(alex.link_ids.mapped("label"), ["One", "Two"])
        sam = self.Author.search([("user_id", "=", self.sam.id)])
        self.assertEqual(sam.link_ids.mapped("url"), ["https://sam.test"], "links alone are blocks too")
        self.assertFalse(sam.about, "a theme no page wears was never shown: its blocks stay unpublished")
        self.assertFalse(self.Author.search([("user_id", "=", kim.id)]), "even when it is the author's only one")
        cr.execute("SELECT to_regclass('bf_photo_page_theme_link'), is_global FROM bf_photo_page_theme WHERE id = %s",
                   [sams.id])
        self.assertEqual(cr.fetchone(), (None, False), "the old table goes; no theme left half global")
        mig.migrate(cr, "18.0.15.0.0")
        self.assertEqual(self.Author.search_count([("user_id", "=", self.alex.id)]), 1, "played twice: once")

    # --- the map ------------------------------------------------------------------------------

    def test_a_new_page_has_its_map_on_and_open(self):
        page = self._page()
        self.assertTrue(page.show_map)
        self.assertTrue(page.map_open)

    def test_a_page_made_before_keeps_its_map_closed(self):
        page = self._page(show_map=True)
        path = pathlib.Path(__file__).parent.parent / "migrations/18.0.15.0.0/post-migrate.py"
        spec = importlib.util.spec_from_file_location("bf_photos_mig_15", path)
        mig = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mig)
        mig.migrate(self.env.cr, "18.0.14.0.0")
        page.invalidate_recordset()
        self.assertTrue(page.show_map, "the map it had")
        self.assertFalse(page.map_open, "closed on arrival, as it was")
        fresh = self._page(slug="fresh-l15")
        mig.migrate(self.env.cr, False)
        fresh.invalidate_recordset()
        self.assertTrue(fresh.map_open, "a new installation has nothing to keep")

    # --- texts by group -----------------------------------------------------------------------

    def test_texts_listed_by_group_and_kept(self):
        page = self._page(group_by="day", line_ids=[(0, 0, {"nc_path": f"{EV}/{n}.jpg"}) for n in "abc"])
        a, b, _c = page.line_ids
        a.sudo().write({"taken_at": naive(2026, 12, 7, 20, 0, 0)})
        b.sudo().write({"taken_at": naive(2026, 12, 7, 21, 0, 0)})
        page.with_user(self.alex).action_list_groups()
        self.assertEqual([(n.by, n.key) for n in page.note_ids], [("day", "2026-12-07"), ("day", "")],
                         "one row per day, and the photos without a date")
        self.assertTrue(page.note_ids[0].label)
        self.assertEqual(page.note_ids[1].label, "No date")
        page.note_ids[0].with_user(self.alex).text = "  The first morning.\nRain.  "
        page.with_user(self.alex).action_list_groups()
        self.assertEqual(len(page.note_ids), 2, "listed again: nothing doubled")
        self.assertEqual(page._notes(BfPhotoPages._figures(page)), {("day", "2026-12-07"): "The first morning.\nRain."})
        a.sudo().write({"taken_at": naive(2026, 12, 9, 20, 0, 0)})
        b.sudo().write({"taken_at": naive(2026, 12, 9, 21, 0, 0)})
        self.assertEqual(page._notes(BfPhotoPages._figures(page)), {},
                         "its day is no longer on the page: the text is not sent, not even hidden")
        (a | b).sudo().write({"taken_at": naive(2026, 12, 7, 20, 0, 0)})
        page.with_user(self.alex).group_by = "month"
        page.with_user(self.alex).action_list_groups()
        self.assertEqual(sorted((n.by, n.key) for n in page.note_ids),
                         [("day", "2026-12-07"), ("month", ""), ("month", "2026-12")],
                         "the day's text stays; the empty rows of the days go")
        with self.assertRaises(AccessError):
            page.note_ids[0].with_user(self.sam).read(["text"])


@tagged("post_install", "-at_install")
class TestThemeHttp(HttpCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        _setup(cls.env)
        cls.env["ir.config_parameter"].sudo().set_param("bf_photos.pages_host", "127.0.0.1")
        cls.alex = new_test_user(cls.env, login="alex_h15", groups="base.group_user,bf_photos.group_photo_pages",
                                 tz="Pacific/Auckland")
        cls.theme = cls.env["bf.photo.page.theme"].with_user(cls.alex).create({
            "name": "Trips", "palette": "custom", "color_bg": "#f6efe4", "color_fg": "#3a2f24",
            "color_accent": "#a8611f", "font_title": "lexend", "show_stats": True})
        cls.blocks = cls.env["bf.photo.author"].with_user(cls.alex).create({
            "about": "I walk <b>and</b> photograph.\n<script>alert(1)</script>",
            "footer": "© 2026, all rights reserved",
            "link_ids": [(0, 0, {"label": "My Pexels", "url": "https://www.pexels.com/@me"})]})
        cls.page = cls.env["bf.photo.page"].with_user(cls.alex).create({
            "name": "Trip", "slug": "trip-h15", "published": True, "theme_id": cls.theme.id,
            "line_ids": [(0, 0, {"nc_path": f"{EV}/a__Pine-Hill.jpg"}), (0, 0, {"nc_path": f"{EV}/b__Lakeside.jpg"}),
                         (0, 0, {"nc_path": f"{EV}/c.jpg"})]})
        a, b, c = cls.page.line_ids
        a.sudo().write({"nc_fileid": "1", "ratio": 1.5, "taken_at": naive(2026, 12, 14, 1, 0, 0), "place": "Pine Hill",
                        "map_lat": -41.29, "map_lon": 174.78})
        b.sudo().write({"nc_fileid": "2", "ratio": 1.5, "taken_at": naive(2026, 12, 15, 1, 0, 0), "place": "Lakeside"})
        c.sudo().write({"nc_fileid": "3", "ratio": 0.75, "taken_at": naive(2026, 12, 15, 2, 0, 0), "place": "Lakeside"})
        cls.a, cls.b, cls.c = a, b, c
        cls.token = cls.page.sudo().access_token

    def _get(self):
        r = self.url_open(f"/photos/s/{self.token}")
        self.assertEqual(r.status_code, 200)
        return r.text

    def test_the_page_wears_its_theme(self):
        html = self._get()
        self.assertIn('class="tpl-mosaic themed"', html)
        style = re.search(r"<style>([^<]*--bg: #f6efe4[^<]*)</style>", html)
        self.assertTrue(style, "the theme's own style, written as it is")
        self.assertIn('@font-face { font-family: "Lexend"; src: url("/bf_photos/static/fonts/Lexend.woff2")', html)
        self.assertNotIn("&quot;", style.group(1), "nothing escaped inside the style")
        self.assertEqual(self.url_open("/bf_photos/static/fonts/Lexend.woff2").status_code, 200)

    def test_blocks_escaped(self):
        html = self._get()
        self.assertIn("3 photos · 2 days · 2 places", html)
        self.assertIn("I walk &lt;b&gt;and&lt;/b&gt; photograph.", html)
        self.assertNotIn("<script>alert(1)", html)
        self.assertIn('<a target="_blank" rel="noopener noreferrer" href="https://www.pexels.com/@me">My Pexels</a>', html)
        self.assertIn('<footer class="foot">© 2026, all rights reserved</footer>', html)

    def test_a_link_gone_bad_is_left_off(self):
        link = self.blocks.link_ids
        self.env.cr.execute("UPDATE bf_photo_author_link SET url = 'javascript:alert(1)' WHERE id = %s", [link.id])
        link.invalidate_recordset()
        html = self._get()
        self.assertNotIn("javascript:", html)
        self.assertNotIn("My Pexels", html)

    def test_no_theme_nothing_more(self):
        self.page.sudo().theme_id = False
        html = self._get()
        self.assertIn('class="tpl-mosaic"', html)
        self.assertNotIn("@font-face", html)
        self.assertNotIn("2 days", html)
        self.assertIn('class="about"', html, "the author's blocks, whatever the theme")
        self.blocks.sudo().unlink()
        self.assertNotIn('class="about"', self._get())

    def test_a_global_theme_with_the_authors_blocks(self):
        self.page.sudo().theme_id = self.env.ref("bf_photos.theme_dark_gallery")
        html = self._get()
        self.assertIn("--bg: #111418", html)
        self.assertIn('@font-face { font-family: "Montserrat"', html)
        self.assertIn("My Pexels", html)
        self.assertNotIn("2 days", html, "this one leaves the figures out")

    def test_text_under_its_group(self):
        self.page.sudo().group_by = "place"
        self.page.with_user(self.alex).action_list_groups()
        note = self.page.note_ids.filtered(lambda n: n.key == "Lakeside")
        note.with_user(self.alex).text = "The lake <i>at dawn</i>."
        html = self._get()
        self.assertIn('<p class="note">The lake &lt;i&gt;at dawn&lt;/i&gt;.</p>', html)
        self.assertIn('data-by="place" data-key="Lakeside"', html, "for the script, when a visitor regroups")

    def test_map_open_on_arrival(self):
        html = self._get()
        self.assertIn('id="mapbtn"', html)
        self.assertIn('data-mapopen="1"', html)
        self.page.sudo().map_open = False
        self.assertNotIn("data-mapopen", self._get())
        self.page.sudo().write({"map_open": True, "show_map": False})
        html = self._get()
        self.assertNotIn("data-mapopen", html, "no map, nothing to open")
        self.assertNotIn('id="mapbtn"', html)

    def test_background_photo(self):
        self.theme.sudo().background = "header"
        html = self._get()
        self.assertIn('<header class="cover">', html, "behind the title of a mosaic too")
        cover = self.page.sudo()._cover()
        self.assertEqual(cover, self.a, "the first landscape photo")
        self.assertIn(f"/photos/r/{self.a.id}/c/", html)
        self.theme.sudo().background = "page"
        html = self._get()
        self.assertIn('class="tpl-mosaic themed bg-page"', html)
        self.assertNotIn('<header class="cover">', html)
        self.assertIn(f'body.bg-page::before {{ background-image: url("/photos/r/{self.a.id}/c/0/s/{self.token}"); }}',
                      html)
        # a large copy already kept: served while a background photo asks for it, never after
        self.a.sudo().write({"cover": base64.b64encode(b"RIFF0000WEBPcopy"), "cover_key": "k15"})
        self.assertEqual(self.url_open(f"/photos/r/{self.a.id}/c/k15/s/{self.token}").status_code, 200)
        self.theme.sudo().background = "none"
        html = self._get()
        self.assertIn('class="tpl-mosaic themed"', html)
        self.assertNotIn("background-image", html)
        self.assertNotIn(f"/photos/r/{self.a.id}/c/", html)
        self.assertEqual(self.url_open(f"/photos/r/{self.a.id}/c/k15/s/{self.token}").status_code, 404,
                         "no background photo, no large copy asked")
