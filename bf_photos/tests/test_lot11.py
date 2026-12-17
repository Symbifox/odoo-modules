"""18.0.11.0.0: storages, the SHA-1 identity, the mosaic's tabs and orders, the Pipeline's folds."""
import json
from datetime import datetime, timedelta, timezone
from unittest.mock import patch

from odoo import fields
from odoo.exceptions import AccessError, UserError, ValidationError
from odoo.tests import TransactionCase, new_test_user, tagged
from odoo.tools import SQL

from ..models import bf_photo_page as page_mod
from ..models import bf_photo_storage as st_mod
from ..models.bf_photo_storage import BfPhotoStorage, NcStorageError, clean_folder, sha1_of, taken_from
from .test_pages import EV, FakeResponse, _setup

CAM = "/Pictures/Camera"


def epoch(*args):
    """Nextcloud's EXIF time: the camera's wall clock read as if it were UTC."""
    return str(int(datetime(*args, tzinfo=timezone.utc).timestamp()))


def nc_file(path, fileid, sha1="", exif="", gps=None, size=1000):
    return {"path": path, "fileid": fileid, "sha1": sha1, "size": size, "exif": exif, "gps": gps, "ratio": 1.5}


class FakeSession:
    def __init__(self, post=None):
        self._post = post
        self.posted = []

    def post(self, url, **kw):
        self.posted.append((url, kw))
        return self._post


@tagged("post_install", "-at_install")
class TestStorages(TransactionCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        _setup(cls.env)
        cls.alex = new_test_user(cls.env, login="alex_st", groups="base.group_user,bf_photos.group_photo_pages",
                                 tz="Pacific/Auckland")
        cls.sam = new_test_user(cls.env, login="sam_st", groups="base.group_user")
        cls.S = cls.env["bf.photo.storage"]
        cls.C = cls.env["bf.photo.contribution"]
        cls.patch_sel = patch.object(BfPhotoStorage, "_selection_nc_config", lambda self: [("1", "Household")])
        cls.patch_sel.start()
        cls.addClassCleanup(cls.patch_sel.stop)

    def _storage(self, user=None, **vals):
        vals.setdefault("name", "Camera")
        vals.setdefault("path", CAM)
        vals.setdefault("nc_config", "1")
        return self.S.with_user(user or self.alex).create(vals)

    def _scan(self, storage, files, hashes=None):
        hashed = []

        def fake_hash(self_, session, dav, path, size):
            hashed.append(path)
            return (hashes or {}).get(path, False)

        with patch.object(BfPhotoStorage, "_nc_list", lambda self_: (files, None, "dav")), \
                patch.object(BfPhotoStorage, "_fetch_thumbnail", lambda self_, s, fid: False), \
                patch.object(BfPhotoStorage, "_nc_hash", fake_hash):
            storage._scan()
        return hashed

    def _mine(self, storage):
        return self.C.with_user(self.alex).with_context(active_test=False).search(
            [("storage_id", "=", storage.id)], order="source_path")

    # --- definition ---------------------------------------------------------------

    def test_helpers(self):
        self.assertEqual(clean_folder(" Pictures//Camera/ "), "/Pictures/Camera")
        self.assertFalse(clean_folder("/Pictures/../Documents"))
        self.assertFalse(clean_folder(""))
        self.assertEqual(sha1_of("MD5:abc SHA1:" + "A" * 40 + " ADLER32:1"), "a" * 40)
        self.assertFalse(sha1_of("SHA1:nothex MD5:" + "b" * 32))
        # 19:09:10 on the camera, in Auckland (UTC+13 in December): 06:09:10 UTC, the 2nd
        instant, day = taken_from("IMG_1.jpg", epoch(2026, 12, 2, 19, 9, 10), st_mod.ZoneInfo("Pacific/Auckland"))
        self.assertEqual((instant, str(day)), (datetime(2026, 12, 2, 6, 9, 10), "2026-12-02"))  # noqa: DTZ001
        instant, day = taken_from("PXL_20261202_190910476.jpg", "", st_mod.ZoneInfo("UTC"))
        self.assertEqual(str(day), "2026-12-02")
        self.assertEqual(taken_from("IMG_20374310_101555.jpg", "", st_mod.ZoneInfo("UTC")), (False, False))

    def test_path_is_cleaned_and_checked(self):
        st = self._storage(path="Pictures//Camera/")
        self.assertEqual(st.path, CAM)
        with self.assertRaises(ValidationError):
            self._storage(path="/Pictures/../Documents", name="x")

    def test_at_most_every_fifteen_minutes(self):
        with self.assertRaises(ValidationError):
            self._storage(interval_number=14, interval_type="minutes")
        st = self._storage(interval_number=15, interval_type="minutes")
        with self.assertRaises(ValidationError):
            st.interval_number = 0

    def test_own_only(self):
        st = self._storage()
        self.assertFalse(self.S.with_user(self.sam).search([]))
        with self.assertRaises(AccessError):
            st.with_user(self.sam).read(["name"])
        with self.assertRaises(AccessError):
            self.S.with_user(self.sam).create({"name": "x", "path": "/x", "nc_config": "1", "user_id": self.alex.id})
        with self.assertRaises(AccessError):
            st.with_user(self.alex).write({"user_id": self.sam.id})

    def test_a_script_storage_is_made_by_its_script(self):
        with self.assertRaises(UserError):
            self._storage(kind="script")
        S = self.S.with_user(self.alex)
        info = S.register_script_storage(EV + "/", "Events")
        self.assertTrue(info["due"], "never checked: due at once")
        self.assertEqual(info["interval_minutes"], 15)
        again = S.register_script_storage(EV, "Events")
        self.assertEqual(again["id"], info["id"], "registered once")
        st = S.browse(info["id"])
        # a run of 4 minutes: the next one is counted from its start, and the cron's next tick
        # (15 minutes after the start, a little before or after) finds it due
        started = fields.Datetime.to_datetime(info["started"]) - timedelta(minutes=4)
        st.script_done("3 proposed", False, fields.Datetime.to_string(started))
        self.assertEqual(st.last_result, "3 proposed")
        self.assertEqual(st.next_check, started + timedelta(minutes=15))
        self.assertFalse(S.register_script_storage(EV, "Events")["due"])
        with patch.object(fields.Datetime, "now", lambda *a: started + timedelta(minutes=14, seconds=30)):
            self.assertTrue(S.register_script_storage(EV, "Events")["due"], "the next tick reads it")
        st.script_done("again", False, "2001-01-01 00:00:00")  # not of the last day: from now
        self.assertGreater(st.next_check, fields.Datetime.now() + timedelta(minutes=14))
        st.script_done("again", False, "nonsense")
        self.assertGreater(st.next_check, fields.Datetime.now() + timedelta(minutes=14))
        st.write({"interval_number": 2, "interval_type": "hours"})
        self.assertEqual(st.next_check, st.last_check + timedelta(hours=2))
        st.action_check_now()
        self.assertTrue(S.register_script_storage(EV, "Events")["due"])
        st.active = False
        self.assertFalse(S.register_script_storage(EV, "Events")["due"], "paused: the script leaves it")
        # another person's script cannot speak for it
        with self.assertRaises(AccessError):
            st.with_user(self.sam).script_done("x")

    def test_adopt_photos(self):
        info = self.S.with_user(self.alex).register_script_storage(EV, "Events")
        st = self.S.browse(info["id"]).with_user(self.alex)
        mine = self.C.with_user(self.alex).create({"filename": "a.jpg", "platform": "pexels", "state": "to_consider",
                                                    "source_path": f"{EV}/a.jpg"})
        other = self.C.with_user(self.alex).create({"filename": "b.jpg", "platform": "pexels", "state": "to_consider",
                                                     "source_path": "/Photos/Eventsx/b.jpg"})
        sams = self.C.with_user(self.sam).create({"filename": "c.jpg", "platform": "pexels", "state": "to_consider",
                                                   "source_path": f"{EV}/c.jpg"})
        self.env.flush_all()
        self.env.cr.execute("UPDATE bf_photo_contribution SET write_date = '2026-01-02 03:04:05' WHERE id = %s",
                            (mine.id,))
        self.env.invalidate_all()
        self.assertEqual(st.adopt_photos(), 1)
        self.assertEqual(mine.storage_id, st)
        self.assertEqual(str(mine.write_date), "2026-01-02 03:04:05",
                         "tied to its storage, not edited: the script reads its write date")
        self.assertFalse(other.storage_id, "a folder whose name begins the same is another folder")
        self.assertFalse(sams.sudo().storage_id, "never another person's photos")

    def test_folder_does_not_change_once_used(self):
        st = self._storage()
        self._scan(st, [nc_file(f"{CAM}/a.jpg", "1", "1" * 40)])
        with self.assertRaises(UserError):
            st.path = "/Pictures/Other"
        st.name = "Phone"  # the rest does

    # --- the check ----------------------------------------------------------------

    def test_first_check_proposes(self):
        st = self._storage(exclude="Screenshots")
        files = [
            nc_file(f"{CAM}/2026/Trip/PXL_20261202_190910476__Lakeside.jpg", "11", "1" * 40,
                    exif=epoch(2026, 12, 2, 19, 9, 10), gps=(-36.9, 174.8, 12.0)),
            nc_file(f"{CAM}/2026/Trip/IMG_0001.JPG", "12"),  # no SHA-1 in Nextcloud: read once
            nc_file(f"{CAM}/2026/Other/IMG_0001.JPG", "13", "3" * 40),  # same name, another photo
            nc_file(f"{CAM}/Screenshots/s.png", "14", "4" * 40),
            nc_file(f"{CAM}/2026/Trip/clip.mp4", "15", "5" * 40),
        ]
        hashed = self._scan(st, files, hashes={f"{CAM}/2026/Trip/IMG_0001.JPG": "2" * 40})
        self.assertEqual(hashed, [f"{CAM}/2026/Trip/IMG_0001.JPG"], "only the file without a SHA-1 is read")
        recs = self._mine(st)
        self.assertEqual(recs.mapped("source_fileid"), ["13", "12", "11"])
        self.assertEqual(set(recs.mapped("state")), {"to_consider"})
        self.assertEqual(recs.mapped("filename").count("IMG_0001.JPG"), 2)
        pxl = recs.filtered(lambda r: r.source_fileid == "11")
        self.assertEqual((pxl.content_sha1, pxl.location, pxl.batch, str(pxl.taken_on)),
                         ("1" * 40, "Lakeside", "Trip", "2026-12-02"))
        self.assertEqual(pxl.taken_at, datetime(2026, 12, 2, 6, 9, 10))  # noqa: DTZ001
        self.assertEqual((pxl.latitude, pxl.longitude, pxl.altitude), (-36.9, 174.8, 12.0))
        self.assertTrue(st.first_scan_done)
        self.assertFalse(st.last_error)
        self.assertEqual(st.status, "ok")
        self.assertGreater(st.next_check, fields.Datetime.now() + timedelta(minutes=50))
        self.assertIn("3", st.last_result)

    def test_the_same_content_is_proposed_once(self):
        self.C.with_user(self.alex).create({"filename": "kept.jpg", "platform": "pexels", "state": "published",
                                             "content_sha1": "1" * 40})
        st = self._storage()
        files = [nc_file(f"{CAM}/copy.jpg", "21", "1" * 40), nc_file(f"{CAM}/twice-a.jpg", "22", "2" * 40),
                 nc_file(f"{CAM}/twice-b.jpg", "23", "2" * 40)]
        self._scan(st, files)
        self.assertEqual(self._mine(st).mapped("source_fileid"), ["22"])
        self.assertEqual(sorted(json.loads(st.seen_duplicates)), ["21", "23"])
        self.assertIn("same content", st.last_result)
        # a duplicate without a SHA-1 in Nextcloud is not read again at the next check
        hashed = self._scan(st, files)
        self.assertEqual(hashed, [])
        self.assertEqual(len(self._mine(st)), 1)

    def test_renamed_or_moved_is_followed(self):
        st = self._storage()
        self._scan(st, [nc_file(f"{CAM}/a.jpg", "31", "1" * 40)])
        self._scan(st, [nc_file(f"{CAM}/Trip/renamed.jpg", "31", "1" * 40)])
        rec = self._mine(st)
        self.assertEqual(len(rec), 1)
        self.assertEqual((rec.source_path, rec.batch), (f"{CAM}/Trip/renamed.jpg", "Trip"))
        self.assertEqual(rec.filename, "a.jpg", "the name it was proposed under stays")

    def test_first_check_can_set_aside_what_is_there(self):
        st = self._storage(first_scan="archive")
        thumbs = []
        with patch.object(BfPhotoStorage, "_nc_list", lambda self_: ([nc_file(f"{CAM}/old.jpg", "41")], None, "dav")), \
                patch.object(BfPhotoStorage, "_fetch_thumbnail", lambda self_, s, fid: thumbs.append(fid)), \
                patch.object(BfPhotoStorage, "_nc_hash", lambda *a: self.fail("an archived photo is not read")):
            st._scan()
        old = self._mine(st)
        self.assertEqual((old.state, old.active), ("dismissed", False))
        self.assertFalse(thumbs, "no preview for what nobody will look at")
        self._scan(st, [nc_file(f"{CAM}/old.jpg", "41"), nc_file(f"{CAM}/new.jpg", "42", "4" * 40)])
        new = self._mine(st).filtered(lambda r: r.source_fileid == "42")
        self.assertEqual((new.state, new.active), ("to_consider", True), "added later: proposed")

    def test_guard_then_propose_anyway_by_batches(self):
        st = self._storage()
        files = [nc_file(f"{CAM}/{i}.jpg", str(100 + i), f"{i:040x}") for i in range(5)]
        with patch.object(st_mod, "GUARD", 3), patch.object(st_mod, "PER_RUN", 2):
            self._scan(st, files)
            self.assertFalse(self._mine(st), "more than the guard: nothing")
            self.assertEqual(st.status, "refused")
            self.assertEqual(st.backlog, 5)
            st.action_propose_anyway()
            self._scan(st, files)
            self.assertEqual(len(self._mine(st)), 2)
            self.assertEqual((st.backlog, st.status), (3, "busy"))
            self.assertLessEqual(st.next_check, fields.Datetime.now(), "the rest at the very next run")
            self._scan(st, files)
            self._scan(st, files)
        self.assertEqual(len(self._mine(st)), 5)
        self.assertEqual((st.backlog, st.status, st.force_once), (0, "ok", False))

    def test_a_check_stops_in_time(self):
        """A single cron worker is killed at limit_time_real: past its time, a check leaves the rest."""
        st = self._storage()
        files = [nc_file(f"{CAM}/{i}.jpg", str(300 + i), f"{i + 7:040x}") for i in range(5)]
        with patch.object(st_mod, "SCAN_SECONDS", -1), patch.object(st_mod, "SCAN_AT_LEAST", 2):
            self._scan(st, files)
        self.assertEqual(len(self._mine(st)), 2, "a few at least, then nothing more")
        self.assertEqual((st.backlog, st.status), (3, "busy"))
        self.assertLessEqual(st.next_check, fields.Datetime.now(), "the rest at the very next tick")
        self._scan(st, files)
        self.assertEqual(len(self._mine(st)), 5)
        self.assertEqual(st.backlog, 0)

    def test_cron_checks_what_is_due_as_its_owner(self):
        due = self._storage()
        later = self._storage(name="Later", path="/Pictures/Later")
        later.next_check = fields.Datetime.now() + timedelta(hours=1)
        broken = self._storage(name="Broken", path="/Pictures/Broken")
        seen = []

        def fake_scan(self_):
            seen.append((self_.name, self_.env.uid))
            # pushed back before it is read: a worker killed here leaves it behind the others
            self.assertGreater(self_.next_check, fields.Datetime.now() + timedelta(minutes=50))
            if self_.name == "Broken":
                raise NcStorageError("This folder is not in your Nextcloud: /Pictures/Broken")
            self_._checked(result="fine")

        cr = self.env.cr
        with patch.object(BfPhotoStorage, "_scan", fake_scan), patch.object(cr, "commit", lambda: None), \
                patch.object(cr, "rollback", lambda: None):
            self.S._cron_scan()
        self.assertEqual(sorted(seen), [("Broken", self.alex.id), ("Camera", self.alex.id)])
        self.assertEqual(due.last_result, "fine")
        self.assertIn("not in your Nextcloud", broken.last_error)
        self.assertEqual(broken.status, "error")
        self.assertFalse(later.last_check)

    def test_share_with_the_service_account(self):
        st = self._storage()
        ok = FakeResponse(json_data={"ocs": {"meta": {"status": "ok"}, "data": {"id": 77, "file_target": "/Camera"}}})
        ok.status_code = 200
        session = FakeSession(ok)
        with patch.object(BfPhotoStorage, "_nc_session", lambda self_: ("dav", session, "https://nc.example.test")):
            st.action_share_with_service()
        self.assertEqual((st.service_path, st.share_id), ("/Camera", "77"))
        self.assertEqual(session.posted[0][1]["data"],
                         {"path": CAM, "shareType": 0, "shareWith": "household", "permissions": 1})
        # the service account now reads it: the viewer, the downloads and the batches
        Page = self.env["bf.photo.page"].with_user(self.alex).sudo()  # as the callers do
        self.assertEqual(Page._nc_path(f"{CAM}/Trip/a.jpg"), "/Camera/Trip/a.jpg")
        self.assertIn(CAM, Page._roots())
        # a storage's path is in its owner's Nextcloud: never mapped for anyone else
        for_sam = self.env["bf.photo.page"].with_user(self.sam).sudo()
        self.assertNotEqual(for_sam._nc_path(f"{CAM}/Trip/a.jpg"), "/Camera/Trip/a.jpg")
        self.assertNotIn(CAM, for_sam._roots())
        self.assertEqual(for_sam.with_context(bf_photos_owner=self.alex.id)._nc_path(f"{CAM}/a.jpg"), "/Camera/a.jpg")
        rpc_sam = self.env["bf.photo.page"].with_user(self.sam).with_context(bf_photos_owner=self.alex.id)
        self.assertNotEqual(rpc_sam._nc_path(f"{CAM}/a.jpg"), "/Camera/a.jpg", "the context is not a caller's")
        # paused: no longer checked, still read through
        st.active = False
        self.assertEqual(Page._nc_path(f"{CAM}/a.jpg"), "/Camera/a.jpg")
        st.active = True
        # where the service account sees it: only the share says it
        with self.assertRaises(AccessError):
            st.with_user(self.alex).write({"service_path": "/RAW"})
        with self.assertRaises(AccessError):
            self._storage(name="Forged", path="/Pictures/Forged", service_path="/RAW")
        # another folder (before its first check): the share said nothing of it
        st.sudo().first_scan_done = False
        st.with_user(self.alex).path = "/Pictures/Camera/Trip"
        self.assertEqual((st.service_path, st.share_id), (False, False))
        refused = FakeResponse(json_data={"ocs": {"meta": {"message": "Sharing failed"}, "data": []}})
        refused.status_code = 404
        other = self._storage(name="Other", path="/Pictures/Other")
        with patch.object(BfPhotoStorage, "_nc_session", lambda self_: ("dav", FakeSession(refused), "x")), \
                self.assertRaises(UserError):
            other.action_share_with_service()
        self.assertFalse(other.service_path)


@tagged("post_install", "-at_install")
class TestMosaicIndex(TransactionCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        _setup(cls.env)
        cls.alex = new_test_user(cls.env, login="alex_idx", groups="base.group_user,bf_photos.group_photo_pages")
        cls.C = cls.env["bf.photo.contribution"].with_user(cls.alex)
        mk = cls.C.create
        cls.p1 = mk({"filename": "p1.jpg", "platform": "pexels", "state": "published", "taken_on": "2026-12-01", "rating": 5})
        cls.p2 = mk({"filename": "p2.jpg", "platform": "pexels", "state": "published", "taken_on": "2026-12-03"})
        cls.s1 = mk({"filename": "s1.jpg", "platform": "pexels", "state": "submitted", "taken_on": "2026-12-02", "rating": 3})
        cls.k1 = mk({"filename": "k1.jpg", "platform": "pexels", "state": "kept", "taken_on": "2026-12-03"})
        cls.c1 = mk({"filename": "c1.jpg", "platform": "pexels", "state": "to_consider"})
        cls.d1 = mk({"filename": "d1.jpg", "platform": "pexels", "state": "dismissed", "taken_on": "2026-11-30"})

    def test_tab_counts(self):
        counts = self.C.tab_counts([])
        self.assertEqual(counts, {"published": 2, "submitted": 1, "kept": 1, "to_consider": 1, "dismissed": 1})
        self.assertEqual(self.C.tab_counts([["rating", ">=", 3]]), {"published": 1, "submitted": 1})

    def test_by_date_one_group_newest_first_undated_last(self):
        idx = self.C.mosaic_index([], "date")
        self.assertEqual(len(idx["segments"]), 1)
        self.assertEqual(idx["total"], 6)
        self.assertEqual(idx["segments"][0]["days"],
                         [["2026-12-03", 2], ["2026-12-02", 1], ["2026-12-01", 1], ["2026-11-30", 1], [False, 1]])
        # the order the photos are read in agrees with the days: undated last
        recs = self.C.search([], order=idx["order"])
        self.assertEqual(recs[-1], self.c1)

    def test_published_first_and_pipeline(self):
        idx = self.C.mosaic_index([], "published")
        self.assertEqual([s["key"] for s in idx["segments"]], ["published", "submitted", "kept", "to_consider", "dismissed"])
        self.assertEqual(idx["segments"][0]["count"], 2)
        self.assertEqual(idx["segments"][0]["domain"], [["state", "=", "published"]])
        idx = self.C.mosaic_index([["state", "in", ["published", "kept", "to_consider"]]], "pipeline")
        self.assertEqual([s["key"] for s in idx["segments"]], ["to_consider", "kept", "published"])

    def test_by_stars_and_by_storage(self):
        idx = self.C.mosaic_index([], "rating")
        self.assertEqual([(s["key"], s["count"]) for s in idx["segments"]], [("r5", 1), ("r3", 1), ("r0", 4)])
        info = self.env["bf.photo.storage"].with_user(self.alex).register_script_storage(EV, "Events")
        (self.p1 | self.k1).sudo().storage_id = info["id"]
        idx = self.C.mosaic_index([], "source")
        self.assertEqual([(s["label"], s["count"]) for s in idx["segments"]], [("Events", 2), ("No storage", 4)])
        self.assertEqual(self.C.search_count(idx["segments"][1]["domain"]), 4)

    def test_unknown_order_is_by_date(self):
        self.assertEqual(len(self.C.mosaic_index([], "nonsense")["segments"]), 1)

    def test_pipeline_folds_set_aside_and_empty_columns(self):
        res = self.C.with_context(bf_photos_board=1).web_read_group([], ["state"], ["state"])
        folds = {g["state"]: g["__fold"] for g in res["groups"]}
        self.assertTrue(folds["dismissed"], "thousands of cards: folded")
        self.assertTrue(folds["declined"] and folds["withdrawn"] and folds["prepared"], "empty: folded")
        self.assertFalse(folds["to_consider"] or folds["published"] or folds["kept"])
        plain = self.C.web_read_group([], ["state"], ["state"])
        self.assertFalse(any("__fold" in g for g in plain["groups"]), "only the Pipeline")

    def test_open_view_keeps_the_photos(self):
        dom = [["state", "in", ["published"]], ["rating", ">=", 3]]
        act = self.C.action_open_view("list", dom)
        self.assertEqual((act["res_model"], act["domain"], act["context"]), ("bf.photo.contribution", dom, {}))
        act = self.C.action_open_view("pipeline", dom)
        self.assertEqual(act["context"], {"bf_photos_board": 1})
        with self.assertRaises(UserError):
            self.C.action_open_view("form", dom)


@tagged("post_install", "-at_install")
class TestHomonyms(TransactionCase):
    """Two photos of one name are two photos: the batch and the import tell them apart."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        _setup(cls.env)
        cls.alex = new_test_user(cls.env, login="alex_hom", groups="base.group_user,bf_photos.group_photo_pages")
        cls.C = cls.env["bf.photo.contribution"].with_user(cls.alex)

    def test_batch_gives_homonyms_their_own_name(self):
        a = self.C.create({"filename": "IMG_0001.jpg", "platform": "pexels", "state": "prepared",
                           "source_path": f"{EV}/2026/A/IMG_0001.jpg"})
        b = self.C.create({"filename": "IMG_0001.jpg", "platform": "pexels", "state": "prepared",
                           "source_path": f"{EV}/2026/B/IMG_0001.jpg"})
        c = self.C.create({"filename": "c.jpg", "platform": "pexels", "state": "prepared", "source_path": f"{EV}/c.jpg"})
        calls = []

        def fake(method, url, **kw):
            calls.append((method, kw.get("headers", {})))
            return FakeResponse(status=201)

        with patch.object(page_mod.requests, "request", fake):
            (a | b | c).action_prepare_batch()
        dests = sorted(h["Destination"].rsplit("/", 1)[1] for m, h in calls if m == "COPY")
        self.assertEqual(dests, sorted([f"IMG_0001__{a.id}.jpg", f"IMG_0001__{b.id}.jpg", "c.jpg"]))
        self.assertNotEqual(a.nc_path, b.nc_path)
        # a later batch the same day, with a third IMG_0001: the name already taken is not reused
        d = self.C.create({"filename": "IMG_0001.jpg", "platform": "pexels", "state": "prepared",
                           "source_path": f"{EV}/2026/D/IMG_0001.jpg"})
        a.nc_path = a.nc_path.replace(f"__{a.id}", "")
        calls.clear()
        with patch.object(page_mod.requests, "request", fake):
            d.action_prepare_batch()
        self.assertTrue(d.nc_path.endswith(f"/IMG_0001__{d.id}.jpg"))

    def test_import_never_guesses_between_homonyms(self):
        folder = "/Documents/Pexels/2026-12-03 - UPLOADED"
        a = self.C.create({"filename": "IMG_0001.jpg", "platform": "pexels", "state": "prepared",
                           "nc_path": f"{folder}/IMG_0001.jpg"})
        # copied under the same name in another batch: the name alone cannot tell
        b = self.C.create({"filename": "IMG_0001.jpg", "platform": "pexels", "state": "prepared",
                           "nc_path": "/Documents/Pexels/2026-12-01 - UPLOADED/IMG_0001.jpg"})
        Wiz = self.env["bf.photo.contribution.import"].with_user(self.alex)
        with self.assertRaises(UserError):
            Wiz.create({"platform": "pexels", "state": "submitted", "filenames": "IMG_0001.jpg"}).action_import()
        self.assertEqual((a.state, b.state), ("prepared", "prepared"), "nothing imported")
        Wiz.create({"platform": "pexels", "state": "submitted", "filenames": "IMG_0001.jpg",
                    "folder": folder}).action_import()
        self.assertEqual((a.state, b.state), ("submitted", "prepared"))


@tagged("post_install", "-at_install")
class TestFillSha1(TransactionCase):

    def test_fill_only_own_empty_and_never_twice(self):
        _setup(self.env)
        alex = new_test_user(self.env, login="alex_fill", groups="base.group_user")
        sam = new_test_user(self.env, login="sam_fill", groups="base.group_user")
        C = self.env["bf.photo.contribution"]
        a = C.with_user(alex).create({"filename": "a.jpg", "platform": "pexels", "state": "to_consider"})
        b = C.with_user(alex).create({"filename": "b.jpg", "platform": "pexels", "state": "dismissed", "active": False})
        c = C.with_user(alex).create({"filename": "c.jpg", "platform": "pexels", "state": "to_consider",
                                      "content_sha1": "c" * 40})
        s = C.with_user(sam).create({"filename": "s.jpg", "platform": "pexels", "state": "to_consider"})
        self.env.flush_all()
        self.env.cr.execute("UPDATE bf_photo_contribution SET write_date = '2026-01-02 03:04:05' WHERE id = %s", (a.id,))
        self.env.invalidate_all()
        res = C.with_user(alex).fill_content_sha1({str(a.id): "A" * 40, b.id: "a" * 40, c.id: "d" * 40,
                                                   s.id: "e" * 40, 999999: "f" * 40, a.id + 1000: "nothex"})
        self.assertEqual(res["written"], 1)
        self.assertEqual(res["same"], [b.id], "the same content as a: refused, said")
        self.assertEqual((a.content_sha1, b.content_sha1, c.content_sha1), ("a" * 40, False, "c" * 40))
        self.assertFalse(s.sudo().content_sha1, "never another person's photo")
        self.assertEqual(str(a.write_date), "2026-01-02 03:04:05", "its identity, not an edit")


@tagged("post_install", "-at_install")
class TestRenamedFrench(TransactionCase):
    """The migration's gate: the delivered French is replaced, an adapted one is not."""

    def _migrate(self):
        import importlib.util
        from odoo.tools.misc import file_path
        spec = importlib.util.spec_from_file_location(
            "bf_photos_post_11", file_path("bf_photos/migrations/18.0.11.0.0/post-migrate.py"))
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        mod.migrate(self.env.cr, "18.0.10.0.0")
        self.env.invalidate_all()

    def _set_fr(self, rec, value):
        self.env.cr.execute(SQL("UPDATE %s SET name = jsonb_set(name, '{fr_CA}', to_jsonb(%s::text)) WHERE id = %s",
                                SQL.identifier(rec._table), value, rec.id))
        self.env.invalidate_all()

    def _fr(self, rec):
        self.env.cr.execute(SQL("SELECT name->>'fr_CA' FROM %s WHERE id = %s", SQL.identifier(rec._table), rec.id))
        return self.env.cr.fetchone()[0]

    def test_only_the_delivered_french_is_replaced(self):
        cand = self.env.ref("bf_photos.menu_candidates")
        mosaic = self.env.ref("bf_photos.action_candidates_mosaic")
        lst = self.env.ref("bf_photos.menu_contributions")
        root = self.env.ref("bf_photos.menu_photos_root")
        self._set_fr(cand, "À considérer")
        self._set_fr(mosaic, "À considérer")
        self._set_fr(lst, "Mes contributions")  # adapted by someone: kept
        self._set_fr(root, "À considérer")  # not in the list: never touched
        self._migrate()
        self.assertEqual((self._fr(cand), self._fr(mosaic)), ("Photos", "Photos"))
        self.assertEqual(self._fr(lst), "Mes contributions")
        self.assertEqual(self._fr(root), "À considérer")
        self._set_fr(lst, "Contributions")
        self._migrate()
        self.assertEqual(self._fr(lst), "Liste")


@tagged("post_install", "-at_install")
class TestWithoutRetouchService(TransactionCase):
    """Where no retouch service runs: nothing is asked of it, and a kept photo is made Ready by hand."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.icp = cls.env["ir.config_parameter"].sudo()
        cls.icp.set_param("bf_photos.retouch_service", False)
        cls.alex = new_test_user(cls.env, login="alex_noretouch", groups="base.group_user")
        cls.C = cls.env["bf.photo.contribution"].with_user(cls.alex)

    def _kept(self, name="k.jpg", state="kept", **vals):
        vals.setdefault("source_path", f"/Photos/Events/2026/Trip/{name}")
        return self.C.create({"filename": name, "platform": "pexels", "state": state, **vals})

    def _refused(self, call):
        """The call raises UserError, measured WITHOUT assertRaises' savepoint: a gate placed
        after a write would leave that write here, where the test can see it."""
        try:
            call()
        except UserError:
            return True
        return False

    def test_the_retouch_is_not_asked(self):
        rec = self._kept()
        aside = self._kept("a.jpg", state="dismissed")
        self.assertFalse(rec.retouch_service)
        self.assertFalse(self.C.retouch_service_enabled())
        self.assertTrue(self._refused(lambda: rec.request_enhance("minimal")))
        self.assertTrue(self._refused(lambda: rec.set_adjustments({"exposure": 0.2})))
        self.assertTrue(self._refused(lambda: aside.set_crop({"x": 0.1, "y": 0.1, "w": 0.5, "h": 0.5})))
        self.assertTrue(self._refused(lambda: rec.action_retry_enhance()))
        self.assertTrue(self._refused(lambda: self.C.retry_failed_enhance()))
        self.assertFalse(rec.enhance_requested)
        self.assertFalse(rec.edit_exposure)
        self.assertEqual(aside.state, "dismissed", "a refused crop keeps nothing first")
        self.assertFalse(aside.crop_w)
        rec.move_to("prepared")
        self.assertTrue(self._refused(lambda: rec.request_describe()))
        self.assertFalse(rec.describe_requested)

    def test_kept_is_made_ready_by_hand_from_its_original(self):
        rec = self._kept()
        labels = dict(rec._fields["state"]._description_selection(self.env))
        self.assertEqual(labels["kept"], "Kept", "nothing to wait for")
        self.assertEqual(rec.move_to("prepared"), {"moved": 1})
        # no retouched file is made up: the batch takes the original (nc_path or source_path)
        self.assertEqual((rec.state, rec.nc_path), ("prepared", False))
        other = self._kept("o.jpg")
        other.with_context(bf_photos_board=True).write({"state": "prepared"})  # the Pipeline's drag
        self.assertEqual(other.state, "prepared")

    def test_ready_needs_a_file(self):
        good = self._kept("g.jpg")
        lost = self._kept("lost.jpg", source_path=False)
        with self.assertRaises(UserError):
            (good | lost).move_to("prepared")
        self.assertEqual((good.state, lost.state), ("kept", "kept"), "a mixed batch moves nothing")
        with self.assertRaises(UserError):
            lost.with_context(bf_photos_board=True).write({"state": "prepared"})

    def test_requests_left_from_the_service_are_dropped(self):
        rec = self._kept(enhance_requested=fields.Datetime.now(), enhance_error="boom")
        queue = self.C.enhance_queue()
        self.assertEqual((queue["service"], queue["waiting"], queue["failed"], queue["stalled_minutes"]),
                         (False, 0, 0, 0))
        rec.move_to("prepared")
        self.assertEqual((rec.enhance_requested, rec.enhance_error), (False, False),
                         "nothing would ever handle them")

    def test_state_labels_in_french(self):
        self.env["res.lang"]._activate_lang("fr_CA")
        self.env["ir.module.module"]._load_module_terms(["bf_photos"], ["fr_CA"], overwrite=True)
        Fr = self.C.with_context(lang="fr_CA")
        labels = dict(Fr._fields["state"]._description_selection(Fr.env))
        self.assertEqual(labels["kept"], "Retenue")
        self.assertEqual(labels["prepared"], "Prête pour l'envoi")
        self.icp.set_param("bf_photos.retouch_service", "1")
        labels = dict(Fr._fields["state"]._description_selection(Fr.env))
        self.assertEqual(labels["kept"], "Retenue · en attente de retouche")

    def test_with_the_service_kept_waits_for_it(self):
        self.icp.set_param("bf_photos.retouch_service", "1")
        rec = self._kept()
        labels = dict(rec._fields["state"]._description_selection(self.env))
        self.assertEqual(labels["kept"], "Kept · waiting for retouch")
        self.assertTrue(self.C.enhance_queue()["service"])
        with self.assertRaises(UserError):
            rec.move_to("prepared")  # the retouch makes its file: it gets there by itself
        self.assertFalse(rec.nc_path)


@tagged("post_install", "-at_install")
class TestRetouchServiceMigration(TransactionCase):
    """An install that upgrades keeps its retouch; one that already says otherwise is left alone."""

    def _migrate(self, version):
        import importlib.util
        from odoo.tools.misc import file_path
        spec = importlib.util.spec_from_file_location(
            "bf_photos_post_11_1", file_path("bf_photos/migrations/18.0.11.1.0/post-migrate.py"))
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        mod.migrate(self.env.cr, version)
        self.env["ir.config_parameter"].invalidate_model()
        self.env.registry.clear_cache()  # get_param is cached by the registry

    def test_upgrade_keeps_the_retouch(self):
        icp = self.env["ir.config_parameter"].sudo()
        icp.search([("key", "=", "bf_photos.retouch_service")]).unlink()
        self._migrate(None)  # a new install: nothing
        self.assertFalse(icp.get_param("bf_photos.retouch_service"))
        self._migrate("18.0.11.0.0")
        self.assertEqual(icp.get_param("bf_photos.retouch_service"), "1")
        icp.set_param("bf_photos.retouch_service", "0")
        self._migrate("18.0.11.0.0")
        self.assertEqual(icp.get_param("bf_photos.retouch_service"), "0", "a choice already made stays")
