"""18.0.14.0.0: the steps each person uses (Kept, Ready, Sent, Declined and withdrawn may be left out)."""
from unittest.mock import patch

from lxml import etree

from odoo import fields
from odoo.exceptions import AccessError, UserError
from odoo.tests import TransactionCase, new_test_user, tagged

from ..models import bf_photo_page as page_mod
from ..models.bf_photo_contribution import PIPELINE
from .test_pages import EV, FakeResponse, _setup

EDITED = "/Documents/Pexels/(Next for consideration)/Edited for Pexels"
ALL_ON = {"bf_photo_step_kept": True, "bf_photo_step_prepared": True,
          "bf_photo_step_submitted": True, "bf_photo_step_declined": True}


@tagged("post_install", "-at_install")
class TestSteps(TransactionCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        # the retouch service runs here, as on the household servers
        cls.env["ir.config_parameter"].sudo().set_param("bf_photos.retouch_service", "1")
        _setup(cls.env)
        cls.alex = new_test_user(cls.env, login="alex_l14", groups="base.group_user,bf_photos.group_photo_pages")
        cls.sam = new_test_user(cls.env, login="sam_l14", groups="base.group_user,bf_photos.group_photo_pages")
        cls.C = cls.env["bf.photo.contribution"]

    def _photo(self, user=None, **vals):
        vals.setdefault("filename", f"PXL_l14_{len(self.C.sudo().search([]))}.jpg")
        vals.setdefault("platform", "pexels")
        vals.setdefault("state", "to_consider")
        vals.setdefault("source_path", f"{EV}/{vals['filename']}")
        return self.C.with_user(user or self.alex).create(vals)

    def _leave_out(self, *steps, user=None):
        """The person leaves these steps out, by themselves (their own preferences)."""
        user = user or self.alex
        user.with_user(user).write({f"bf_photo_step_{s}": False for s in steps})

    def _as(self, user=None):
        return self.C.with_user(user or self.alex)

    # --- the setting ------------------------------------------------------------------

    def test_every_step_is_used_until_one_is_left_out(self):
        steps = self._as().photo_steps()
        self.assertEqual(steps["use"], {"kept": True, "prepared": True, "submitted": True, "declined": True})
        self.assertEqual(steps["off"], [])
        self.assertEqual((steps["keep_to"], steps["send_to"], steps["back_to"]), ("kept", "submitted", "submitted"))
        self.assertEqual(steps["ready"], ["prepared"])
        self.assertEqual(self._as()._expand_states([], []), PIPELINE, "the Pipeline has every column")

    def test_a_person_sets_their_own_steps_and_no_one_elses(self):
        self._leave_out("submitted")
        self.assertFalse(self.alex.bf_photo_step_submitted)
        self.assertTrue(self.sam.bf_photo_step_submitted, "the setting is the person's own")
        self.assertEqual(self._as(self.sam).photo_steps()["off"], [])
        self.assertIn("submitted", self._as(self.sam)._expand_states([], []))
        with self.assertRaises(AccessError):
            self.alex.with_user(self.sam).write({"bf_photo_step_kept": False})
        self.assertTrue(self.alex.bf_photo_step_kept)

    def test_preferences_read_and_write_by_the_person(self):
        prefs = self.env.ref("base.view_users_form_simple_modif")
        view = self.env["res.users"].with_user(self.alex).get_view(prefs.id, "form")
        self.assertIn("bf_photo_step_submitted", view["arch"])
        self.alex.with_user(self.alex).write({"bf_photo_step_declined": False})
        read = self.alex.with_user(self.alex).read(list(ALL_ON))[0]
        self.assertFalse(read["bf_photo_step_declined"])

    def test_leaving_a_step_out_moves_no_photo(self):
        sent = self._photo(state="submitted")
        declined = self._photo(state="declined")
        self._photo(state="kept")  # a step in use: never "held"
        self._leave_out("submitted", "declined", "prepared")
        self.assertEqual((sent.state, declined.state), ("submitted", "declined"))
        steps = self._as().photo_steps()
        self.assertEqual(steps["off"], ["prepared", "submitted", "declined", "withdrawn"],
                         "declined and withdrawn go together")
        self.assertEqual(steps["held"], {"submitted": 1, "declined": 1})
        # a step left out keeps its column while it holds photos, the empty ones go
        cols = self._as()._expand_states(["submitted", "declined"], [])
        self.assertEqual(cols, ["to_consider", "kept", "submitted", "published", "dismissed", "declined"])

    # --- the moves ----------------------------------------------------------------------

    def test_keep_goes_to_the_next_step_used(self):
        a, b, c = self._photo(), self._photo(state="dismissed"), self._photo()
        a.action_keep()
        self.assertEqual(a.state, "kept", "every step used: as before")
        self._leave_out("kept")
        self.assertEqual(self._as().photo_steps()["keep_to"], "prepared")
        b.action_keep()
        self.assertEqual(b.state, "prepared", "without Kept, Ready takes the original")
        self._leave_out("prepared")
        c.action_keep()
        self.assertEqual(c.state, "submitted")
        self.assertEqual(c.date_submitted, fields.Date.context_today(c), "a keep into Sent dates it")
        d = self._photo()
        self._leave_out("submitted")
        d.action_keep()
        self.assertEqual(d.state, "published")
        self.assertTrue(d.date_published)

    def test_ready_without_kept_takes_the_original(self):
        # with the retouch service and Kept in use, Ready needs the retouched file (lot 9);
        # without Kept, a photo goes there with its original, as without the service
        cand = self._photo()
        with self.assertRaises(UserError):
            cand.move_to("prepared", True)
        self._leave_out("kept")
        self.assertEqual(cand.move_to("prepared"), {"moved": 1})
        lost = self._photo(source_path=False)
        with self.assertRaises(UserError):
            lost.move_to("prepared", True)

    def test_no_move_by_hand_into_a_step_left_out(self):
        rec = self._photo()
        self._leave_out("submitted")
        with self.assertRaises(UserError):
            rec.move_to("submitted", True)
        with self.assertRaises(UserError):
            rec.move_warnings("submitted")
        board = self._as().with_context(bf_photos_board=1).browse(rec.id)
        with self.assertRaises(UserError):
            board.write({"state": "submitted"})
        self.assertEqual(rec.state, "to_consider")
        # a photo already there moves nowhere: nothing to refuse
        there = self._photo(state="submitted")
        self.assertEqual(there.move_to("submitted"), {"moved": 0})
        # and out of it, as any photo
        self.assertEqual(there.move_to("published"), {"moved": 1})
        # the scripts and the retouch write the status: not a move by hand
        self._as().browse(rec.id).write({"state": "submitted"})
        self.assertEqual(rec.state, "submitted")

    def test_mark_as_sent_without_sent_marks_published_today(self):
        ready = self._photo(state="prepared", nc_path=f"{EDITED}/r.jpg")
        self._leave_out("submitted")
        self.assertEqual(self._as().photo_steps()["send_to"], "published")
        ready.action_mark_submitted()
        self.assertEqual(ready.state, "published")
        today = fields.Date.context_today(ready)
        self.assertEqual((ready.date_submitted, ready.date_published), (today, today))
        self.assertTrue(ready.batch)

    def test_sent_from_the_step_used_before_it(self):
        kept = self._photo(state="kept")
        with self.assertRaises(UserError):
            kept.action_mark_submitted()
        self._leave_out("prepared")
        self.assertEqual(self._as().photo_steps()["ready"], ["prepared", "kept"])
        kept.action_mark_submitted()
        self.assertEqual(kept.state, "submitted")
        # a photo the retouch made ready meanwhile is still sent from there
        ready = self._photo(state="prepared", nc_path=f"{EDITED}/r2.jpg")
        ready.action_mark_published()
        self.assertEqual(ready.state, "published")
        cand = self._photo()
        self._leave_out("kept")
        self.assertEqual(self._as().photo_steps()["ready"], ["prepared", "to_consider"])
        cand.action_mark_published()
        self.assertEqual(cand.state, "published")

    def test_back_from_published_goes_to_the_step_before(self):
        pub = self._photo(state="published", nc_path=f"{EDITED}/p.jpg")
        pub.action_unmark_published()
        self.assertEqual(pub.state, "submitted", "every step used: as before")
        pub.state = "published"
        self._leave_out("submitted")
        self.assertEqual(self._as().photo_steps()["back_to"], "prepared")
        # out of Sent and Published, its RAW may be purged again: asked first, nothing moves
        try:
            pub.action_unmark_published()
            raised = False
        except UserError:
            raised = True
        self.assertTrue(raised)
        self.assertEqual(pub.state, "published")
        warnings = pub.move_warnings("prepared")
        pub.with_context(bf_photos_confirmed=warnings).action_unmark_published()
        self.assertEqual(pub.state, "prepared")
        self._leave_out("prepared", "kept")
        self.assertEqual(self._as().photo_steps()["back_to"], "to_consider")

    def test_the_form_follows_the_steps(self):
        pub, kept = self._photo(state="published"), self._photo(state="kept")
        self.assertEqual(pub.step_back, "submitted")
        self.assertFalse(kept.step_ready)
        self._leave_out("submitted", "prepared")
        pub.invalidate_recordset(["step_back", "step_ready"])
        kept.invalidate_recordset(["step_back", "step_ready"])
        self.assertEqual(pub.step_back, "kept")
        self.assertTrue(kept.step_ready)
        # read by sam, the same photos would follow sam's steps (all used)
        self.assertEqual(self.C.with_user(self.sam).sudo().browse(pub.id).step_back, "submitted")

    def test_the_pexels_batch_starts_from_the_step_before_sent(self):
        kept = self._photo(state="kept")
        calls = []

        def fake(method, url, **kw):
            calls.append(method)
            return FakeResponse(status=201)
        with self.assertRaises(UserError):
            kept.action_prepare_batch()
        self._leave_out("prepared")
        with patch.object(page_mod.requests, "request", fake):
            kept.action_prepare_batch()
        self.assertIn("COPY", calls)
        self.assertTrue(kept.batch)
        self.assertEqual(kept.state, "kept", "preparing does not mean sent")

    def test_the_retouch_still_goes_through_kept(self):
        # 🪄 and Adjust ask the retouch, which works on Kept: a person without Kept sees it,
        # with its word, only while the retouch runs
        cand = self._photo()
        self._leave_out("kept")
        cand.request_enhance("minimal")
        self.assertEqual(cand.state, "kept")
        self.assertTrue(cand.enhance_requested)
        self.assertEqual(self._as().photo_steps()["held"], {"kept": 1})

    # --- the screens --------------------------------------------------------------------

    def test_filters_and_status_bar_of_the_steps_left_out(self):
        search = self._as().get_view(self.env.ref("bf_photos.view_contribution_search").id, "search")
        form = self._as().get_view(self.env.ref("bf_photos.view_contribution_form").id, "form")
        self.assertIn('name="submitted"', search["arch"], "every step used: the view as it is")
        self.assertNotIn("statusbar_visible", form["arch"])
        self._photo(state="declined")
        self._leave_out("submitted", "declined")
        search = etree.fromstring(self._as().get_view(
            self.env.ref("bf_photos.view_contribution_search").id, "search")["arch"])
        names = {f.get("name"): f.get("string") for f in search.iter("filter")}
        self.assertNotIn("submitted", names, "an empty step left out has no filter")
        self.assertNotIn("withdrawn", names)
        self.assertIn("not in your steps", names["declined"], "one that holds photos says so")
        self.assertEqual(names["published"], "Published")
        form = etree.fromstring(self._as().get_view(
            self.env.ref("bf_photos.view_contribution_form").id, "form")["arch"])
        bar = [f for f in form.iter("field") if f.get("name") == "state"][0]
        self.assertEqual(bar.get("statusbar_visible"), "to_consider,kept,prepared,published,dismissed")
        # sam's views are not touched by alex's steps
        sam_search = self._as(self.sam).get_view(self.env.ref("bf_photos.view_contribution_search").id, "search")
        self.assertIn('name="submitted"', sam_search["arch"])
