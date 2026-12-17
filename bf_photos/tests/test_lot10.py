"""18.0.10.0.0: Adjust (turn, straighten, crop, sliders) and Ask Gen again."""
import itertools
import math

from odoo import fields
from odoo.exceptions import AccessError, UserError, ValidationError
from odoo.tests import TransactionCase, new_test_user, tagged

from ..models import photo_adjust as pa
from .test_pages import EV, _setup


@tagged("post_install", "-at_install")
class TestPhotoAdjust(TransactionCase):
    """The arithmetic the viewer and the retouch share."""

    def test_neutral_is_nothing(self):
        e = pa.clean({})
        self.assertFalse(pa.has_tones(e))
        self.assertTrue(pa.is_identity(pa.color_matrix(e)))
        curve = pa.tone_curve(e)
        for i, v in enumerate(curve):
            self.assertAlmostEqual(v, i / 255, places=9)

    def test_clean_bounds_and_quarters(self):
        e = pa.clean({"exposure": 9, "contrast": -500, "shadows": -3, "hue": 400, "rotate": -90,
                      "straighten": None, "saturation": ""})
        self.assertEqual((e["exposure"], e["contrast"], e["shadows"], e["hue"]), (2.0, -100.0, 0.0, 180.0))
        self.assertEqual(e["rotate"], 270)
        self.assertEqual((e["straighten"], e["saturation"]), (0.0, 0.0))
        self.assertEqual(pa.clean({"rotate": 450})["rotate"], 90)
        # half up, as the viewer's Math.round: 45 → 90, 225 → 270, -45 → 0
        self.assertEqual([pa.clean({"rotate": v})["rotate"] for v in (45, 225, -45, 44.9)], [90, 270, 0, 0])
        self.assertEqual(set(e), set(pa.RANGES))

    def test_each_slider_moves_the_picture_its_way(self):
        mid = 128 / 255
        self.assertGreater(pa.tone(mid, {"exposure": 1}), mid)
        self.assertLess(pa.tone(mid, {"exposure": -1}), mid)
        self.assertGreater(pa.tone(0.2, {"shadows": 80}), 0.2)
        self.assertLess(pa.tone(0.85, {"highlights": 80}), 0.85)
        self.assertGreater(pa.tone(0.8, {"contrast": 50}), 0.8)
        self.assertLess(pa.tone(0.2, {"contrast": 50}), 0.2)
        self.assertGreater(pa.tone(0.2, {"contrast": -50}), 0.2)
        # the shadows leave the highlights alone, and the other way round
        self.assertAlmostEqual(pa.tone(0.97, {"shadows": 100}), 0.97, delta=0.005)
        self.assertAlmostEqual(pa.tone(0.03, {"highlights": 100}), 0.03, delta=0.005)

    def test_curves_keep_rising(self):
        for edits in ({"shadows": 100}, {"highlights": 100}, {"shadows": 100, "highlights": 100, "contrast": 100},
                      {"exposure": -2, "contrast": -100}):
            curve = pa.tone_curve(edits)
            self.assertTrue(all(b >= a for a, b in itertools.pairwise(curve)), edits)
            self.assertTrue(all(0 <= v <= 1 for v in curve))

    def test_colour_matrix(self):
        def apply(m, rgb):
            return [sum(m[i][j] * rgb[j] for j in range(3)) for i in range(3)]
        grey = [0.5, 0.5, 0.5]
        # saturation and hue leave a grey alone; temperature warms it
        for edits in ({"saturation": 80}, {"saturation": -100}, {"hue": 90}):
            for v in apply(pa.color_matrix(edits), grey):
                self.assertAlmostEqual(v, 0.5, places=2)
        r, _g, b = apply(pa.color_matrix({"temperature": 100}), grey)
        self.assertGreater(r, 0.5)
        self.assertLess(b, 0.5)
        r, _g, b = apply(pa.color_matrix({"temperature": -100}), grey)
        self.assertLess(r, 0.5)
        self.assertGreater(b, 0.5)
        # no saturation is a grey; more of it moves the channels apart
        red = [0.8, 0.3, 0.2]
        flat = apply(pa.color_matrix({"saturation": -100}), red)
        self.assertAlmostEqual(max(flat) - min(flat), 0, places=9)
        vivid = apply(pa.color_matrix({"saturation": 50}), red)
        self.assertGreater(max(vivid) - min(vivid), max(red) - min(red))
        # half a turn either way is the same turn
        plus, minus = pa.color_matrix({"hue": 180}), pa.color_matrix({"hue": -180})
        for i in range(3):
            for j in range(3):
                self.assertAlmostEqual(plus[i][j], minus[i][j], places=9)
        self.assertFalse(pa.is_identity(pa.color_matrix({"hue": 30})))

    def test_turn_box(self):
        box = {"x": 0.1, "y": 0.2, "w": 0.3, "h": 0.4}
        self.assertEqual(pa.turn_box(box, 1), {"x": 0.4, "y": 0.1, "w": 0.4, "h": 0.3})
        self.assertEqual(pa.turn_box(box, 4), box)
        self.assertEqual(pa.turn_box(pa.turn_box(box, 1), -1), box)
        self.assertEqual(pa.turn_box(pa.turn_box(box, 2), 2), box)

    def test_sizes_and_zoom(self):
        self.assertEqual(pa.turned_size(4000, 3000, 90), (3000, 4000))
        self.assertEqual(pa.turned_size(4000, 3000, 180), (4000, 3000))
        self.assertEqual(pa.straighten_zoom(4000, 3000, 0), 1.0)
        # the frame turned by the angle, inside the zoomed photo: its corners stay in
        for w, h, deg in ((4000, 3000, 10), (3000, 4000, -7), (1000, 1000, 3)):
            z = pa.straighten_zoom(w, h, deg)
            a = math.radians(deg)
            for cx, cy in ((w / 2, h / 2), (-w / 2, h / 2)):
                x = (cx * math.cos(a) + cy * math.sin(a)) / z
                y = (-cx * math.sin(a) + cy * math.cos(a)) / z
                self.assertLessEqual(abs(x), w / 2 + 1e-6)
                self.assertLessEqual(abs(y), h / 2 + 1e-6)


@tagged("post_install", "-at_install")
class TestAdjust(TransactionCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        # the retouch service runs here (🪄, Adjust, Ask Gen again: see test_lot11 for without)
        cls.env["ir.config_parameter"].sudo().set_param("bf_photos.retouch_service", "1")
        _setup(cls.env)
        cls.alex = new_test_user(cls.env, login="alex_l10", groups="base.group_user,bf_photos.group_photo_pages")
        cls.sam = new_test_user(cls.env, login="sam_l10", groups="base.group_user,bf_photos.group_photo_pages")
        cls.C = cls.env["bf.photo.contribution"]

    def _photo(self, user=None, **vals):
        vals.setdefault("filename", f"PXL_l10_{len(self.C.sudo().search([]))}.jpg")
        vals.setdefault("platform", "pexels")
        vals.setdefault("state", "kept")
        vals.setdefault("source_path", f"{EV}/{vals['filename']}")
        return self.C.with_user(user or self.alex).create(vals)

    def test_sliders_make_it_adjusted_by_hand_image_only(self):
        rec = self._photo(state="prepared", nc_path="/x/PXL.jpg")
        rec.sudo().write({"enhance_setting": "vivid"})
        rec.with_user(self.alex).set_adjustments({"exposure": 0.5, "hue": -20, "rotate": 90},
                                                 {"x": 0.1, "y": 0.1, "w": 0.5, "h": 0.5}, "1:1")
        self.assertEqual(rec.enhance_setting, "manual")
        self.assertTrue(rec.enhance_requested)
        self.assertTrue(rec.enhance_image_only, "Gen is not asked again")
        self.assertEqual((rec.edit_exposure, rec.edit_hue, rec.edit_rotate), (0.5, -20.0, 90))
        self.assertEqual((rec.crop_x, rec.crop_w, rec.crop_ratio), (0.1, 0.5, "1:1"))

    def test_geometry_alone_keeps_the_setting(self):
        rec = self._photo()
        rec.sudo().write({"enhance_setting": "dark"})
        rec.with_user(self.alex).set_adjustments({"rotate": 270, "straighten": -2.5})
        self.assertEqual(rec.enhance_setting, "dark", "a turn is not a retouch: 🪄 stays")
        self.assertEqual((rec.edit_rotate, rec.edit_straighten), (270, -2.5))
        self.assertTrue(rec.enhance_image_only)
        self.assertFalse(rec.crop_w)

    def test_no_setting_yet_asks_minimal(self):
        rec = self._photo()
        rec.with_user(self.alex).set_adjustments({"rotate": 90})
        self.assertEqual(rec.enhance_setting, "minimal")

    def test_by_hand_stays_by_hand_until_enhance_is_chosen(self):
        rec = self._photo()
        mine = rec.with_user(self.alex)
        mine.set_adjustments({"contrast": 20})
        mine.set_adjustments({})  # every slider back to 0: still by hand
        self.assertEqual(rec.enhance_setting, "manual")
        self.assertEqual(rec.edit_contrast, 0)
        rec.sudo().enhance_requested = False
        mine.set_adjustments({"saturation": 30})
        mine.request_enhance("vivid")
        self.assertEqual(rec.enhance_setting, "vivid", "choosing 🪄 again takes over")
        self.assertFalse(rec.enhance_image_only, "🪄 asks for the whole retouch")
        self.assertEqual(rec.edit_saturation, 30, "the sliders stay stored")

    def test_enhance_refuses_manual(self):
        rec = self._photo().with_user(self.alex)
        with self.assertRaises(UserError):
            rec.request_enhance("manual")
        wizard_settings = dict(self.env["bf.photo.enhance"]._fields["setting"].selection)
        self.assertNotIn("manual", wizard_settings)

    def test_adjust_refusals(self):
        rec = self._photo()
        mine = rec.with_user(self.alex)
        with self.assertRaises(UserError):
            mine.set_adjustments({"vibrance": 10})
        with self.assertRaises(UserError):
            mine.set_adjustments({}, False, "7:3")
        with self.assertRaises(ValidationError), self.cr.savepoint():
            mine.set_adjustments({}, {"x": 0.7, "y": 0, "w": 0.6, "h": 0.5})
        with self.assertRaises(AccessError):
            rec.with_user(self.sam).set_adjustments({"exposure": 1})
        sent = self._photo(state="submitted").with_user(self.alex)
        with self.assertRaises(UserError):
            sent.set_adjustments({"exposure": 1})
        self.assertFalse(rec.enhance_requested, "nothing asked by a refusal")
        self.assertEqual(rec.edit_exposure, 0)

    def test_adjust_values_are_bounded(self):
        rec = self._photo()
        rec.with_user(self.alex).set_adjustments({"exposure": 7, "rotate": 100, "hue": -999})
        self.assertEqual((rec.edit_exposure, rec.edit_rotate, rec.edit_hue), (2.0, 90, -180.0))
        self.assertEqual(rec.with_user(self.alex).adjustments()["exposure"], 2.0)

    def test_adjusting_a_candidate_keeps_it_with_confirmation(self):
        rec = self._photo(state="dismissed")
        mine = rec.with_user(self.alex)
        warnings = mine.keep_warnings()
        if warnings:
            with self.assertRaises(UserError):
                mine.set_adjustments({"exposure": 1})
        mine.with_context(bf_photos_confirmed=True).set_adjustments({"exposure": 1})
        self.assertEqual(rec.state, "kept")
        self.assertTrue(rec.enhance_requested)

    def test_crop_keeps_image_only(self):
        rec = self._photo(state="prepared", nc_path="/x/a.jpg")
        rec.sudo().write({"enhance_setting": "auto", "enhance_resolved": "dark"})
        rec.with_user(self.alex).set_crop({"x": 0, "y": 0, "w": 0.5, "h": 0.5})
        self.assertTrue(rec.enhance_image_only)
        self.assertEqual(rec.enhance_setting, "auto")
        self.assertEqual(rec.enhance_resolved, "dark", "Gen's verdict is kept for the redo")

    def test_retry_asks_as_it_was_asked(self):
        a = self._photo()
        a.with_user(self.alex).set_adjustments({"exposure": 1})
        b = self._photo(state="prepared", nc_path="/x/b.jpg")
        b.with_user(self.alex).request_enhance("vivid")
        (a | b).sudo().write({"enhance_requested": False, "enhance_error": "boom"})
        self.C.with_user(self.alex).retry_failed_enhance()
        self.assertEqual((a.enhance_setting, a.enhance_image_only), ("manual", True))
        self.assertEqual((b.enhance_setting, b.enhance_image_only), ("vivid", False))
        self.assertTrue(a.enhance_requested and b.enhance_requested)
        self.assertFalse(a.enhance_error or b.enhance_error)

    # --- Ask Gen again --------------------------------------------------------

    def test_ask_gen_again(self):
        rec = self._photo(state="prepared", nc_path="/x/c.jpg")
        rec.sudo().write({"enhance_error": "render failed", "describe_error": "Gen down"})
        rec.with_user(self.alex).request_describe()
        self.assertTrue(rec.describe_requested)
        self.assertFalse(rec.describe_error)
        self.assertEqual(rec.enhance_error, "render failed", "a failed render stays shown")
        self.assertFalse(rec.enhance_requested, "the image is not redone")
        q = self.C.with_user(self.alex).enhance_queue()
        self.assertEqual((q["waiting"], q["failed"]), (1, 1))

    def test_ask_gen_again_refused_before_ready(self):
        for state, path in (("kept", "/x/d.jpg"), ("prepared", False), ("submitted", "/x/e.jpg")):
            rec = self._photo(state=state, nc_path=path)
            with self.assertRaises(UserError):
                rec.with_user(self.alex).request_describe()
            self.assertFalse(rec.describe_requested)
        theirs = self._photo(self.sam, state="prepared", nc_path="/x/f.jpg")
        with self.assertRaises(AccessError):
            theirs.with_user(self.alex).request_describe()

    def test_failed_text_request_is_retried_as_texts(self):
        rec = self._photo(state="prepared", nc_path="/x/g.jpg")
        rec.sudo().write({"describe_error": "Gen down", "enhance_setting": "vivid"})
        q = self.C.with_user(self.alex).enhance_queue()
        self.assertEqual((q["waiting"], q["failed"]), (0, 1))
        self.assertEqual(self.C.with_user(self.alex).retry_failed_enhance(), 1)
        self.assertTrue(rec.describe_requested, "the texts are asked again")
        self.assertFalse(rec.enhance_requested, "not the image")
        self.assertFalse(rec.describe_error)

    def test_requests_leave_with_the_state(self):
        ready = self._photo(state="prepared", nc_path="/x/h.jpg")
        ready.with_user(self.alex).request_describe()
        ready.with_user(self.alex).set_adjustments({"exposure": 1})
        ready.with_user(self.alex).with_context(bf_photos_confirmed=True).move_to("submitted", True)
        self.assertEqual(ready.state, "submitted")
        self.assertFalse(ready.describe_requested or ready.enhance_requested or ready.enhance_image_only,
                         "nothing waits for a retouch that will not come")
        failed = self._photo(state="prepared", nc_path="/x/j.jpg")
        failed.sudo().write({"describe_error": "Gen down", "enhance_error": "boom"})
        failed.with_user(self.alex).with_context(bf_photos_confirmed=True).move_to("submitted", True)
        self.assertFalse(failed.describe_error or failed.enhance_error, "a failure no retry can reach is not shown")
        kept = self._photo()
        kept.with_user(self.alex).set_adjustments({"exposure": 1})
        kept.with_user(self.alex).write({"state": "prepared", "nc_path": "/x/i.jpg"})
        self.assertTrue(kept.enhance_requested, "Ready keeps a pending render")
        kept.sudo().describe_requested = fields.Datetime.now()
        kept.with_user(self.alex).write({"state": "kept"})
        self.assertFalse(kept.describe_requested, "texts are asked of a ready photo only")
        self.assertTrue(kept.enhance_requested)
