"""18.0.8.0.0: stars and labels, crop, the 🪄 queue, the quota of a day, the pipeline, the map."""
from datetime import timedelta
from unittest.mock import patch

from psycopg2 import IntegrityError

from odoo import fields
from odoo.exceptions import AccessError, UserError, ValidationError
from odoo.tests import HttpCase, TransactionCase, new_test_user, tagged
from odoo.tools import mute_logger

from ..models import bf_photo_page as page_mod
from ..models.bf_photo_contribution import PIPELINE
from .test_pages import EV, FakeResponse, _neutral_paths, _setup, fake_propfind

EDITED = "/Documents/Pexels/(Next for consideration)/Edited for Pexels"


@tagged("post_install", "-at_install")
class TestCulling(TransactionCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        # the retouch service runs here (🪄, Adjust, Ask Gen again: see test_lot11 for without)
        cls.env["ir.config_parameter"].sudo().set_param("bf_photos.retouch_service", "1")
        cls.alex = new_test_user(cls.env, login="alex_cull", groups="base.group_user")
        cls.sam = new_test_user(cls.env, login="sam_cull", groups="base.group_user")
        cls.C = cls.env["bf.photo.contribution"]

    def _photo(self, user=None, **vals):
        vals.setdefault("filename", f"PXL_{len(self.C.sudo().search([]))}.jpg")
        vals.setdefault("platform", "pexels")
        vals.setdefault("state", "kept")
        vals.setdefault("source_path", f"{EV}/{vals['filename']}")
        return self.C.with_user(user or self.alex).create(vals)

    # --- stars, labels, position ------------------------------------------------

    def test_rating_is_zero_to_five(self):
        rec = self._photo()
        rec.rating = 5
        with mute_logger("odoo.sql_db"), self.assertRaises(IntegrityError), self.cr.savepoint():
            rec.rating = 6
            rec.flush_recordset()

    def test_located_follows_the_position(self):
        rec = self._photo()
        self.assertFalse(rec.located)
        rec.sudo().write({"latitude": -39.49, "longitude": 176.91})
        self.assertTrue(rec.located)
        self.assertEqual(self.C.with_user(self.alex).search_count([("located", "=", True)]), 1)

    def test_position_never_reaches_a_page(self):
        # the page lines are what pages render: they must not be able to carry a position
        line_fields = self.env["bf.photo.page.line"]._fields
        for name in ("latitude", "longitude", "altitude"):
            self.assertNotIn(name, line_fields)

    # --- crop ---------------------------------------------------------------

    def test_crop_is_kept_and_redone_with_the_last_setting(self):
        rec = self._photo(state="prepared")
        rec.sudo().write({"enhance_setting": "vivid"})
        rec.with_user(self.alex).set_crop({"x": 0.1, "y": 0.2, "w": 0.5, "h": 0.6}, "4:5")
        self.assertEqual((rec.crop_x, rec.crop_y, rec.crop_w, rec.crop_h, rec.crop_ratio),
                         (0.1, 0.2, 0.5, 0.6, "4:5"))
        self.assertTrue(rec.enhance_requested)
        self.assertEqual(rec.enhance_setting, "vivid", "the crop does not change the retouch asked")

    def test_crop_without_setting_asks_minimal(self):
        rec = self._photo()
        rec.with_user(self.alex).set_crop({"x": 0, "y": 0, "w": 1, "h": 1})
        self.assertEqual(rec.enhance_setting, "minimal")

    def test_crop_overshoot_by_rounding_is_trimmed(self):
        rec = self._photo()
        rec.with_user(self.alex).set_crop({"x": 0.5, "y": 0.5, "w": 0.50003, "h": 0.5})
        self.assertAlmostEqual(rec.crop_w, 0.5, places=5)

    def test_crop_refused(self):
        rec = self._photo()
        mine = rec.with_user(self.alex)
        for box in ({"x": 0.6, "y": 0, "w": 0.6, "h": 0.5},   # outside
                    {"x": -0.1, "y": 0, "w": 0.5, "h": 0.5},  # outside
                    {"x": 0, "y": 0, "w": 0.01, "h": 0.5}):   # a slip, not a crop
            with self.assertRaises(ValidationError), self.cr.savepoint():
                mine.set_crop(box)
        with self.assertRaises(UserError):
            mine.set_crop({"x": 0, "y": 0}, "free")
        with self.assertRaises(UserError):
            mine.set_crop({"x": 0, "y": 0, "w": 1, "h": 1}, "7:3")
        sent = self._photo(state="submitted").with_user(self.alex)  # 18.0.9.0.0: a candidate is kept
        with self.assertRaises(UserError):
            sent.set_crop({"x": 0, "y": 0, "w": 1, "h": 1})
        self.assertFalse(rec.crop_w, "nothing written by a refusal")

    def test_crop_removed(self):
        rec = self._photo()
        rec.with_user(self.alex).set_crop({"x": 0.1, "y": 0.1, "w": 0.5, "h": 0.5}, "1:1")
        rec.sudo().enhance_requested = False
        rec.with_user(self.alex).set_crop(False)
        self.assertEqual((rec.crop_w, rec.crop_h, rec.crop_ratio), (0, 0, False))
        self.assertTrue(rec.enhance_requested, "redone without the crop")

    def test_crop_of_someone_else_refused(self):
        rec = self._photo()
        with self.assertRaises(AccessError):
            rec.with_user(self.sam).set_crop({"x": 0, "y": 0, "w": 1, "h": 1})

    # --- the 🪄 queue ----------------------------------------------------------

    def test_retry_keeps_the_setting_and_clears_the_error(self):
        a = self._photo()
        b = self._photo(state="prepared")
        a.sudo().write({"enhance_error": "404", "enhance_setting": "vivid"})
        b.sudo().write({"enhance_error": "boom", "enhance_setting": "auto"})
        theirs = self._photo(self.sam)
        theirs.sudo().write({"enhance_error": "x", "enhance_setting": "dark"})
        self.assertEqual(self.C.with_user(self.alex).retry_failed_enhance(), 2)
        for rec, setting in ((a, "vivid"), (b, "auto")):
            self.assertTrue(rec.enhance_requested)
            self.assertFalse(rec.enhance_error)
            self.assertEqual(rec.enhance_setting, setting)
        self.assertEqual(theirs.enhance_error, "x", "someone else's failure is theirs to retry")
        with self.assertRaises(UserError):
            a.with_user(self.alex).action_retry_enhance()

    def test_queue_counts_and_stall(self):
        Q = self.C.with_user(self.alex)
        self.assertEqual(Q.enhance_queue(), {"service": True, "waiting": 0, "failed": 0, "oldest": False, "stalled_minutes": 0})
        a = self._photo()
        a.sudo().write({"enhance_requested": fields.Datetime.now() - timedelta(minutes=2)})
        q = Q.enhance_queue()
        self.assertEqual((q["waiting"], q["stalled_minutes"]), (1, 0), "two minutes: still on time")
        a.sudo().write({"enhance_requested": fields.Datetime.now() - timedelta(minutes=12)})
        self.assertGreaterEqual(Q.enhance_queue()["stalled_minutes"], 11)
        b = self._photo()
        b.sudo().write({"enhance_error": "404"})
        self.assertEqual(Q.enhance_queue()["failed"], 1)
        theirs = self._photo(self.sam)
        theirs.sudo().write({"enhance_requested": fields.Datetime.now() - timedelta(hours=3)})
        self.assertEqual(Q.enhance_queue()["waiting"], 1, "only the caller's queue")

    # --- the quota of a day, the pipeline -------------------------------------------

    def test_day_stats(self):
        for state in ("to_consider", "to_consider", "dismissed", "kept", "submitted"):
            self._photo(state=state, taken_on="2026-12-13")
        self._photo(state="kept", taken_on="2026-12-12")
        self._photo(self.sam, state="kept", taken_on="2026-12-13")
        stats = self.C.with_user(self.alex).day_stats(["2026-12-13", "2026-12-12", "2026-12-01", False])
        self.assertEqual(stats["2026-12-13"], {"seen": 5, "chosen": 2})
        self.assertEqual(stats["2026-12-12"], {"seen": 1, "chosen": 1})
        self.assertEqual(stats["2026-12-01"], {"seen": 0, "chosen": 0})
        self.assertEqual(self.C.with_user(self.alex).day_stats([]), {})

    def test_pipeline_shows_every_column_in_order(self):
        self._photo(state="kept")
        groups = self.C.with_user(self.alex).web_read_group([], ["state"], ["state"])["groups"]
        self.assertEqual([g["state"] for g in groups], PIPELINE)

    def test_board_drag_needs_a_confirmation_for_consequences(self):
        # 18.0.9.0.0: any move from the board; those with a consequence go through move_to
        board = self.C.with_user(self.alex).with_context(bf_photos_board=1)
        cand = board.browse(self._photo(state="to_consider").id)
        for target in ("kept", "dismissed", "to_consider", "declined", "to_consider"):
            cand.write({"state": target})
        self.assertEqual(cand.state, "to_consider")
        sent = board.browse(self._photo(state="submitted").id)
        with self.assertRaises(UserError):
            sent.write({"state": "dismissed"})  # would release the RAW of a photo already sent
        ready = board.browse(self._photo(state="prepared", nc_path=f"{EDITED}/r.jpg").id)
        with self.assertRaises(UserError):
            ready.write({"state": "kept"})  # would redo the retouch over the upload folder
        ready.write({"state": "dismissed"})
        self.assertEqual((sent.state, ready.state), ("submitted", "dismissed"))
        # outside the board, the buttons and the scripts keep every move
        sent.with_context(bf_photos_board=False).write({"state": "published"})
        self.assertEqual(sent.state, "published")

    def test_board_drag_gives_the_platform_answer(self):
        board = self.C.with_user(self.alex).with_context(bf_photos_board=1)
        sent = board.browse(self._photo(state="submitted").id)
        sent.write({"state": "published"})
        self.assertEqual(sent.state, "published")
        self.assertEqual(sent.date_published, fields.Date.context_today(sent))
        sent.write({"state": "submitted"})  # dropped in the wrong column: undone
        self.assertEqual((sent.state, sent.date_published), ("submitted", False))
        published = board.browse(self._photo(state="published").id)
        with self.assertRaises(UserError):
            published.write({"state": "dismissed"})  # would release its RAW

    # --- published, by hand -------------------------------------------------------

    def test_file_id_is_kept_and_searchable(self):
        rec = self._photo(state="dismissed", source_fileid="182637", active=False)
        found = self.C.with_user(self.alex).with_context(active_test=False).search(
            [("source_fileid", "=", "182637")])
        self.assertEqual(found, rec)  # an archived photo still tells the ingestion it is known
        self.assertFalse(rec.copy({"filename": "copy.jpg"}).source_fileid)

    def test_mark_published_by_hand(self):
        sent = self._photo(state="submitted", date_submitted="2026-12-03", batch="2026-12-03 - UPLOADED")
        sent.action_mark_published("https://www.pexels.com/photo/lakeside-123/")
        self.assertEqual(sent.state, "published")
        self.assertEqual(sent.public_url, "https://www.pexels.com/photo/lakeside-123/")
        self.assertEqual(sent.date_published, fields.Date.context_today(sent))
        self.assertEqual(str(sent.date_submitted), "2026-12-03")  # the sending date stays
        self.assertTrue(sent.gone_to_platform)
        # uploaded straight from Ready to upload, never marked Sent
        ready = self._photo(state="prepared", date_submitted=False)
        ready.action_mark_published()
        self.assertEqual(ready.state, "published")
        self.assertEqual(ready.date_submitted, fields.Date.context_today(ready))
        self.assertTrue(ready.batch.endswith(" - UPLOADED"))
        ready.action_unmark_published()
        self.assertEqual((ready.state, ready.date_published), ("submitted", False))
        with self.assertRaises(UserError):
            self._photo(state="kept").action_mark_published()
        two = self._photo(state="submitted") | self._photo(state="submitted")
        with self.assertRaises(UserError):
            two.action_mark_published("https://www.pexels.com/photo/x-1/")  # one page per photo
        with self.assertRaises(ValidationError):
            self._photo(state="submitted").action_mark_published("javascript:alert(1)")


@tagged("post_install", "-at_install")
class TestFollowedPage(TransactionCase):
    """A page that follows its author's published photos on a platform."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        _neutral_paths(cls.env)
        cls.alex = new_test_user(cls.env, login="alex_follow",
                                 groups="base.group_user,bf_photos.group_photo_pages")
        cls.sam = new_test_user(cls.env, login="sam_follow",
                                groups="base.group_user,bf_photos.group_photo_pages")
        cls.C = cls.env["bf.photo.contribution"]

    def _sent(self, name, user=None, **vals):
        vals = {"filename": name, "platform": "pexels", "state": "submitted",
                "nc_path": f"/Documents/Pexels/2026-12-03 - UPLOADED/{name}", **vals}
        return self.C.with_user(user or self.alex).create(vals)

    def test_page_shows_the_published_photos_only(self):
        a = self._sent("a.jpg", location="Lakeside", alt_text="Dusk over Lakeside")
        b = self._sent("b.jpg")
        self._sent("c.jpg", platform="unsplash", state="published")
        theirs = self._sent("d.jpg", user=self.sam, state="published")
        page = self.env["bf.photo.page"].with_user(self.alex).create({"name": "Pexels", "slug": "pexels-follow"})
        page.line_ids = [(0, 0, {"nc_path": f"{EV}/by-hand.jpg", "caption": "by hand"}),
                         (0, 0, {"nc_path": b.nc_path, "contribution_id": b.id})]
        page.follow_platform = "pexels"
        # the sent one added by hand goes: only published photos; the hand-made line stays
        self.assertEqual(page.line_ids.mapped("caption"), ["by hand"])
        a.action_mark_published("https://www.pexels.com/photo/a-1/")
        line = page.line_ids.filtered("contribution_id")
        self.assertEqual(line.contribution_id, a)
        self.assertEqual((line.public_url, line.alt_text, line.caption),
                         ("https://www.pexels.com/photo/a-1/", "Dusk over Lakeside", "Lakeside"))
        a.public_url = "https://www.pexels.com/photo/a-2/"
        self.assertEqual(line.public_url, "https://www.pexels.com/photo/a-2/")
        self.assertNotIn(theirs, page.line_ids.contribution_id)  # never another person's photo
        a.action_unmark_published()
        self.assertFalse(page.line_ids.filtered("contribution_id"))
        self.assertEqual(len(page.line_ids), 1)

    def test_page_keeps_what_was_curated_on_it(self):
        a = self._sent("f.jpg", location="Lakeside", state="published")
        u = self._sent("g.jpg", platform="unsplash", state="published",
                       nc_path="/Documents/Pexels/2026-12-03 - UPLOADED/g.jpg")
        page = self.env["bf.photo.page"].with_user(self.alex).create({"name": "Mixed", "slug": "mixed-follow"})
        page.line_ids = [(0, 0, {"nc_path": u.nc_path, "contribution_id": u.id, "caption": "Unsplash one"})]
        page.follow_platform = "pexels"
        self.assertIn(u, page.line_ids.contribution_id)  # another platform's line is not touched
        line = page.line_ids.filtered(lambda line: line.contribution_id == a)
        line.write({"caption": "Somewhere north", "raw_path": "/Photos/RAW/2026/f.dng"})
        a.location = "Lakeside"  # the script names the place again: the page's word stays
        self.assertEqual(line.caption, "Somewhere north")
        a.action_unmark_published()  # a slip on the board: archived, not lost
        self.assertNotIn(line, page.line_ids)
        self.assertTrue(line.exists())
        a.action_mark_published()
        self.assertIn(line, page.line_ids)
        self.assertEqual((line.caption, line.raw_path), ("Somewhere north", "/Photos/RAW/2026/f.dng"))
        self.assertEqual(len(page.line_ids.filtered(lambda line: line.contribution_id == a)), 1)
        a.sudo().unlink()  # a deleted photo leaves the page instead of turning into a hand-made line
        self.assertEqual(page.line_ids.mapped("caption"), ["Unsplash one"])

    def test_one_rule_for_a_page_on_a_platform(self):
        for bad in (" https://x.com/a", "HTTPS://x.com/a", "https:x", "https:///p"):
            with self.assertRaises(ValidationError), self.cr.savepoint():
                self._sent(f"bad{len(bad)}.jpg", state="published", public_url=bad)

    def test_page_leaves_out_a_photo_outside_its_folders(self):
        out = self._sent("e.jpg", nc_path="/Documents/Private/e.jpg")
        page = self.env["bf.photo.page"].with_user(self.alex).create(
            {"name": "Pexels", "slug": "pexels-out", "follow_platform": "pexels"})
        out.action_mark_published()
        self.assertFalse(page.line_ids)


@tagged("post_install", "-at_install")
class TestOriginalPreview(HttpCase):
    """The "before" of before/after, and the photo a crop is drawn on: the original."""

    def test_original_even_once_retouched(self):
        _setup(self.env)
        alex = new_test_user(self.env, login="alex_orig", password="alex_orig_pw",
                             groups="base.group_user,bf_photos.group_photo_pages")
        ready = self.env["bf.photo.contribution"].with_user(alex).create({
            "filename": "r.heic", "platform": "pexels", "state": "prepared",
            "source_path": f"{EV}/r.heic", "nc_path": f"{EDITED}/r.jpg"})
        urls = []
        inner = fake_propfind()

        def spy(method, url, **kw):
            urls.append(url)
            return inner(method, url, **kw)

        def fake_get(url, **kw):
            return FakeResponse(content=b"\xff\xd8preview")

        with patch.object(page_mod.requests, "request", spy), patch.object(page_mod.requests, "get", fake_get):
            self.authenticate("alex_orig", "alex_orig_pw")
            self.assertEqual(self.url_open(f"/bf_photos/preview/{ready.id}").status_code, 200)
            self.assertEqual(self.url_open(f"/bf_photos/preview/{ready.id}?version=original").status_code, 200)
            self.assertEqual(self.url_open(f"/bf_photos/preview/{ready.id}?version=anything").status_code, 200)
        self.assertTrue(urls[0].endswith("/Edited%20for%20Pexels/r.jpg"), "by default, what will be sent")
        self.assertTrue(urls[1].endswith("/r.heic"), "version=original: the original")
        self.assertTrue(urls[2].endswith("/Edited%20for%20Pexels/r.jpg"), "any other value: the default")
