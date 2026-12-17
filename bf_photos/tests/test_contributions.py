import ast
import base64

from psycopg2 import IntegrityError

from odoo.exceptions import AccessError, UserError, ValidationError
from odoo.tests import TransactionCase, new_test_user, tagged
from odoo.tools import mute_logger

CSV = (
    "File,Location,Alt text,Keywords\n"
    '"PXL_20261202_190910476__Lakeside.jpg","Lakeside","A tui on a flax flower","tui, bird, New Zealand"\n'
    '"20261130_145422__Onehunga.jpg","Onehunga","Lagoon at dusk","lagoon, dusk"\n'
    "\n"
)


@tagged("post_install", "-at_install")
class TestContributions(TransactionCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.alex = new_test_user(cls.env, login="alex_contrib", groups="base.group_user")
        cls.sam = new_test_user(cls.env, login="sam_contrib", groups="base.group_user")
        cls.admin_like = new_test_user(cls.env, login="root_contrib",
                                       groups="base.group_user,base.group_system")
        cls.Contribution = cls.env["bf.photo.contribution"]

    def _contrib(self, user, **vals):
        vals.setdefault("filename", "PXL_20261202_190910476__Lakeside.jpg")
        vals.setdefault("platform", "pexels")
        return self.Contribution.with_user(user).create(vals)

    def _import(self, user, **vals):
        if "csv" in vals:
            vals["csv_file"] = base64.b64encode(vals.pop("csv").encode())
        vals.setdefault("platform", "pexels")
        wiz = self.env["bf.photo.contribution.import"].with_user(user).create(vals)
        action = wiz.action_import()
        return self.Contribution.with_user(user).with_context(active_test=False).search(action["domain"])

    # --- the record -------------------------------------------------------

    def test_defaults(self):
        rec = self._contrib(self.alex)
        self.assertEqual(rec.user_id, self.alex)
        self.assertEqual(rec.state, "submitted")
        self.assertEqual(rec.license, "Pexels License")
        self.assertTrue(rec.gone_to_platform)
        flickr = self._contrib(self.alex, platform="flickr")
        self.assertFalse(flickr.license, "Flickr lets the person choose the licence")

    def test_gone_follows_state(self):
        rec = self._contrib(self.alex)
        for state, gone in (("prepared", False), ("published", True), ("declined", False),
                            ("withdrawn", False), ("submitted", True)):
            rec.state = state
            self.assertEqual(rec.gone_to_platform, gone, state)

    def test_filename_must_be_a_bare_name(self):
        for bad in ("Pictures/x.jpg", "..", "a\\b.jpg", "x\n.jpg", " "):
            with self.assertRaises(ValidationError, msg=bad), self.env.cr.savepoint():
                self._contrib(self.alex, filename=bad)

    def test_public_url_must_be_web(self):
        rec = self._contrib(self.alex)
        with self.assertRaises(ValidationError):
            rec.public_url = "javascript:alert(1)"
        rec.public_url = "https://www.pexels.com/photo/123/"

    def test_unique_per_person_and_platform(self):
        # 18.0.11.0.0: the content (SHA-1) is unique, no longer the name
        sha = "a" * 40
        self._contrib(self.alex, content_sha1=sha)
        self._contrib(self.alex, platform="flickr", content_sha1=sha)
        self._contrib(self.sam, content_sha1=sha)  # same photo, another person
        self._contrib(self.alex)  # same name, another photo: two cameras' IMG_0001.JPG
        self._contrib(self.alex)  # and no SHA-1 known: never refused for that
        with mute_logger("odoo.sql_db"), self.assertRaises(IntegrityError), self.env.cr.savepoint():
            self._contrib(self.alex, filename="other.jpg", content_sha1=sha)

    # --- privacy ----------------------------------------------------------

    def test_others_cannot_read(self):
        rec = self._contrib(self.alex)
        self.assertFalse(self.Contribution.with_user(self.sam).search([]) & rec)
        with self.assertRaises(AccessError):
            rec.with_user(self.sam).read(["filename"])
        self.env.invalidate_all()
        with self.assertRaises(AccessError):
            rec.with_user(self.admin_like).read(["filename"])

    def test_cannot_create_for_someone_else(self):
        self._contrib(self.alex)
        # forced to the author: no access error, no unique-constraint oracle either
        rec = self._contrib(self.sam, user_id=self.alex.id)
        self.assertEqual(rec.user_id, self.sam)

    def test_cannot_hand_over(self):
        rec = self._contrib(self.sam)
        with self.assertRaises(AccessError):
            rec.with_user(self.sam).write({"user_id": self.alex.id})
        rec.with_user(self.sam).write({"user_id": self.sam.id, "state": "published"})
        self.assertEqual(rec.user_id, self.sam)

    def test_no_chatter(self):
        # followers and tracked values are readable by any employee, whatever the record rule
        for f in ("message_follower_ids", "message_ids"):
            self.assertNotIn(f, self.Contribution._fields)

    def test_write_on_several_records(self):
        a = self._contrib(self.alex, filename="a.jpg")
        b = self._contrib(self.alex, filename="b.jpg")
        (a | b).with_user(self.alex).write({"state": "published", "user_id": self.alex.id})
        with self.assertRaises(AccessError):
            (a | b).with_user(self.alex).write({"user_id": self.sam.id})
        self.assertEqual((a | b).mapped("user_id"), self.alex)

    def test_archived_still_keeps_its_raw(self):
        rec = self._contrib(self.alex, filename="kept.jpg", state="published")
        rec.with_user(self.alex).active = False
        self.assertEqual(self.Contribution.with_user(self.alex).gone_filenames(), ["kept.jpg"])

    def test_menu_tile_opens_candidates(self):
        root = self.env.ref("bf_photos.menu_photos_root")
        self.assertFalse(root.action, "the 18.0.1.0.0 act_url is gone from the root")
        first = root.child_id.sorted("sequence")[0]
        self.assertEqual(first, self.env.ref("bf_photos.menu_candidates"))

    # --- candidates -------------------------------------------------------

    def test_candidate_flow(self):
        rec = self.Contribution.with_user(self.alex).create({
            "filename": "x.jpg", "platform": "pexels", "state": "to_consider",
            "source_path": "/Pictures/Events/x.jpg"})
        self.assertFalse(rec.gone_to_platform)
        self.assertFalse(rec.date_submitted, "a candidate has not been sent")
        rec.with_user(self.alex).action_set_aside()
        self.assertEqual(rec.state, "dismissed")
        rec.with_user(self.alex).action_reconsider()
        self.assertEqual(rec.state, "to_consider")
        rec.with_user(self.alex).action_keep()
        self.assertEqual(rec.state, "kept", "kept first; Prepared comes after the retouch")
        self.assertFalse(rec.date_submitted)
        rec.with_user(self.alex).action_set_aside()
        self.assertEqual(rec.state, "dismissed", "a kept photo can still be set aside")
        rec.with_user(self.alex).action_keep()
        self.assertFalse(self.Contribution.with_user(self.alex).gone_filenames(), "kept is not sent")
        # buttons never move a sent photo
        rec.state = "published"
        rec.with_user(self.alex).action_set_aside()
        rec.with_user(self.alex).action_keep()
        self.assertEqual(rec.state, "published")

    def test_mosaic_orders_a_day_by_capture_instant(self):
        """The Pixel names its files in UTC, the phone in local time: the instant decides."""
        # 18.0.11.0.0: the mosaic reads the order the server gives with its index
        order = self.Contribution.with_user(self.alex).mosaic_index([], "date")["order"]
        day = "2026-12-10"
        no_time = self._contrib(self.alex, filename="zzz_no_instant.jpg", state="to_consider", taken_on=day)
        evening = self._contrib(self.alex, filename="20261210_184932__Victoria.heic", state="to_consider",
                                taken_on=day, taken_at="2026-12-10 05:49:41")
        morning = self._contrib(self.alex, filename="PXL_20261209_211500000__Rotorua.jpg", state="to_consider",
                                taken_on=day, taken_at="2026-12-09 21:15:00")
        night = self._contrib(self.alex, filename="PXL_20261210_090000000__Rotorua.jpg", state="to_consider",
                              taken_on=day, taken_at="2026-12-10 09:00:00")
        found = self.Contribution.with_user(self.alex).search_read(
            [("state", "=", "to_consider")], ["filename"], order=order)
        self.assertEqual([r["id"] for r in found], [night.id, evening.id, morning.id, no_time.id])

    def test_candidates_stay_out_of_contributions(self):
        cand = self._contrib(self.alex, filename="c.jpg", state="to_consider")
        sent = self._contrib(self.alex, filename="s.jpg")
        domain = self.env.ref("bf_photos.action_contributions").domain
        seen = self.Contribution.with_user(self.alex).search(ast.literal_eval(domain))
        self.assertIn(sent, seen)
        self.assertNotIn(cand, seen)
        self.assertEqual(self.env.ref("bf_photos.menu_candidates").action, self.env.ref("bf_photos.action_candidates_mosaic"))
        cdomain = self.env.ref("bf_photos.action_candidates").domain
        self.assertEqual(self.Contribution.with_user(self.alex).search(ast.literal_eval(cdomain)), cand)

    def test_set_aside_then_sent_moves_forward(self):
        rec = self._contrib(self.alex, filename="later.jpg", state="dismissed")
        self._import(self.alex, filenames="later.jpg", state="submitted")
        self.assertEqual(rec.state, "submitted")

    def test_thumbnail_is_private(self):
        png = base64.b64encode(bytes.fromhex(
            "89504e470d0a1a0a0000000d49484452000000010000000108060000001f15c4890000000d4944415478da6364f8ff"
            "bf1e0005fe02fea7d6a9e40000000049454e44ae426082"))
        rec = self._contrib(self.alex, filename="t.jpg", state="to_consider", thumbnail=png)
        self.assertTrue(rec.thumbnail)
        att = self.env["ir.attachment"].sudo().search(
            [("res_model", "=", rec._name), ("res_id", "=", rec.id), ("res_field", "=", "thumbnail")])
        self.assertTrue(att)
        self.env.invalidate_all()
        with self.assertRaises(AccessError):
            att.with_user(self.sam).read(["datas"])
        self.assertFalse(rec.with_user(self.sam).sudo(False).search_count([("id", "=", rec.id)]))

    def test_import_wizard_is_private(self):
        wiz = self.env["bf.photo.contribution.import"].with_user(self.alex).create({"platform": "pexels"})
        self.env.invalidate_all()
        with self.assertRaises(AccessError):
            wiz.with_user(self.sam).read(["platform"])

    def test_gone_filenames_are_the_callers_own(self):
        self._contrib(self.alex, filename="a.jpg")
        self._contrib(self.alex, filename="b.jpg", state="prepared")
        self._contrib(self.alex, filename="c.jpg", state="declined")
        self._contrib(self.alex, filename="d.jpg", platform="commons", state="published")
        self._contrib(self.sam, filename="s.jpg")
        self.assertEqual(self.Contribution.with_user(self.alex).gone_filenames(), ["a.jpg", "d.jpg"])
        self.assertEqual(self.Contribution.with_user(self.sam).gone_filenames(), ["s.jpg"])
        # sudo does not widen it: still the caller's own
        self.assertEqual(self.Contribution.with_user(self.sam).sudo().gone_filenames(), ["s.jpg"])

    # --- import -----------------------------------------------------------

    def test_import_csv_and_list(self):
        recs = self._import(self.alex, csv=CSV, batch="2026-12-03 - UPLOADED",
                            folder="Documents/Pexels/2026-12-03 - UPLOADED/",
                            filenames="DSC02541.jpg\n\nPXL_20261202_190910476__Lakeside.jpg\nDSC02541.jpg\n")
        self.assertEqual(sorted(recs.mapped("filename")),
                         ["DSC02541.jpg", "PXL_20261202_190910476__Lakeside.jpg"],
                         "the list is the batch: the CSV line not listed is left out, none doubled")
        self.assertFalse(recs.filtered(lambda r: r.filename == "DSC02541.jpg").alt_text)
        tui = recs.filtered(lambda r: r.filename.startswith("PXL_"))
        self.assertEqual(tui.alt_text, "A tui on a flax flower")
        self.assertEqual(tui.keywords, "tui, bird, New Zealand")
        self.assertEqual(tui.location, "Lakeside")
        self.assertEqual(tui.nc_path, "/Documents/Pexels/2026-12-03 - UPLOADED/PXL_20261202_190910476__Lakeside.jpg")
        self.assertEqual(set(recs.mapped("user_id")), {self.alex})
        self.assertEqual(set(recs.mapped("state")), {"submitted"})

    def test_import_csv_alone_is_the_batch(self):
        recs = self._import(self.alex, csv=CSV)
        self.assertEqual(len(recs), 2)

    def test_import_is_idempotent_and_never_goes_back(self):
        first = self._import(self.alex, csv=CSV, batch="B1", folder="/F1")
        tui = first.filtered(lambda r: r.filename.startswith("PXL_"))
        lagoon = first - tui
        tui.write({"state": "published", "public_url": "https://www.pexels.com/photo/1/"})
        lagoon.state = "declined"
        again = self._import(self.alex, csv=CSV, batch="B2", folder="/F2", state="prepared")
        self.assertEqual(again, first)
        self.assertEqual(tui.state, "published", "an import never moves a state backwards")
        self.assertEqual(lagoon.state, "declined", "a declined photo is left alone")
        self.assertEqual(tui.batch, "B1", "the batch recorded first is kept")
        self.assertEqual(tui.nc_path, "/F1/PXL_20261202_190910476__Lakeside.jpg")
        self.assertEqual(tui.public_url, "https://www.pexels.com/photo/1/")
        # what the person filled in by hand stays, and a declined photo is not touched at all
        tui.write({"alt_text": "Edited by hand", "keywords": "", "location": False})
        lagoon_alt = lagoon.alt_text
        lagoon.write({"alt_text": "Mine", "keywords": False})
        self._import(self.alex, csv=CSV.replace("Lagoon at dusk", "Other").replace("A tui", "Some tui"),
                     state="published")
        self.assertEqual(tui.alt_text, "Edited by hand")
        self.assertEqual(tui.keywords, "tui, bird, New Zealand", "an empty field is filled again")
        self.assertEqual(tui.location, "Lakeside")
        self.assertEqual(lagoon.alt_text, "Mine")
        self.assertFalse(lagoon.keywords, "a declined photo is not filled in either")
        self.assertEqual(lagoon.state, "declined")
        self.assertTrue(lagoon_alt)
        # a later import can move forward
        prepared = self._import(self.alex, filenames="new.jpg", state="prepared", date_submitted="2026-11-01")
        self._import(self.alex, filenames="new.jpg", state="submitted", date_submitted="2026-12-03")
        self.assertEqual(prepared.state, "submitted")
        self.assertEqual(str(prepared.date_submitted), "2026-12-03", "moving forward takes the batch date")

    def test_import_finds_a_retouched_copy_by_its_nextcloud_name(self):
        rec = self._contrib(self.alex, filename="PXL_20261210_1.heic", state="prepared",
                            nc_path="/Documents/Pexels/2026-12-10 - UPLOADED/PXL_20261210_1.jpg")
        twin = self._contrib(self.alex, filename="IMG_0001.HEIC", state="prepared",
                             nc_path="/Documents/Pexels/2026-12-10 - UPLOADED/IMG_0001__42.jpg")
        lookalike = self._contrib(self.alex, filename="IMGX0002.jpg", state="prepared",
                                  nc_path="/Documents/Pexels/2026-12-10 - UPLOADED/IMGX0002.jpg")
        csv_text = ("File,Location,Alt text,Keywords\n"
                    '"PXL_20261210_1.jpg","Rotorua","Steam over the lake","steam, lake"\n'
                    '"IMG_0001__42.jpg","Victoria","",""\n'
                    '"IMG_0002.jpg","","",""\n')
        found = self._import(self.alex, csv=csv_text, state="submitted", date_submitted="2026-12-10")
        self.assertIn(rec, found)
        self.assertEqual(rec.state, "submitted")
        self.assertEqual(rec.filename, "PXL_20261210_1.heic", "the entry stays tied to its original")
        self.assertEqual(rec.alt_text, "Steam over the lake")
        self.assertEqual(twin.state, "submitted")
        self.assertEqual(lookalike.state, "prepared", "an underscore is not a wildcard")
        new = found - rec - twin
        self.assertEqual(new.mapped("filename"), ["IMG_0002.jpg"])
        self.assertEqual(self.Contribution.with_user(self.alex).search_count(
            [("filename", "=", "PXL_20261210_1.jpg")]), 0, "no duplicate for the retouched copy")

    def test_import_does_not_touch_another_persons_record(self):
        theirs = self._contrib(self.sam)
        mine = self._import(self.alex, csv=CSV)
        self.assertFalse(mine & theirs)
        self.assertFalse(theirs.alt_text)

    def test_import_refuses_bad_input(self):
        cases = {
            "no File column": {"csv": "Name,Alt text\nx.jpg,y\n"},
            "folder in a name": {"csv": "File\n../../etc/passwd\n"},
            "folder in the list": {"filenames": "Pictures/x.jpg"},
            "nothing": {},
            "not UTF-8": {"csv_file": base64.b64encode("File\nété.jpg\n".encode("latin-1"))},
        }
        for label, vals in cases.items():
            with self.assertRaises(UserError, msg=label), self.env.cr.savepoint():
                self._import(self.alex, **vals)
        self.assertFalse(self.Contribution.with_user(self.alex).search([]))

    # --- links ------------------------------------------------------------

    def test_open_nextcloud(self):
        rec = self._contrib(self.alex, nc_path="/Documents/Pexels/2026-12-03 - UPLOADED/a b.jpg")
        self.env["ir.config_parameter"].sudo().set_param("bf_photos.nextcloud_url", False)
        with self.assertRaises(UserError):
            rec.action_open_nextcloud()
        self.env["ir.config_parameter"].sudo().set_param("bf_photos.nextcloud_url", "https://cloud.test/")
        url = rec.action_open_nextcloud()["url"]
        self.assertEqual(url, "https://cloud.test/apps/files/files?dir=/Documents/Pexels/"
                              "2026-12-03%20-%20UPLOADED&scrollto=a%20b.jpg")
        self.env["ir.config_parameter"].sudo().set_param("bf_photos.nextcloud_url", "javascript:alert(1)")
        with self.assertRaises(UserError):
            rec.action_open_nextcloud()
