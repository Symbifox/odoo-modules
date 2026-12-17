"""18.0.9.0.0: moves from any status to any other, retouching keeps a photo, one viewer, downloads."""
import io
import zipfile
from unittest.mock import patch
from urllib.parse import unquote

from odoo import fields
from odoo.exceptions import AccessError, UserError
from odoo.tests import HttpCase, TransactionCase, new_test_user, tagged

from ..controllers import download as dl_mod
from ..models import bf_photo_contribution as contrib_mod
from ..models import bf_photo_page as page_mod
from .test_pages import EV, FakeResponse, _setup

EDITED = "/Documents/Pexels/(Next for consideration)/Edited for Pexels"
DAV = "/remote.php/dav/files/household"


def fake_folders(files):
    """A Nextcloud whose folders hold `files` ({household path: bytes}), for PROPFIND Depth 1."""
    calls = []

    def fake(method, url, **kw):
        assert method == "PROPFIND", method
        assert kw["headers"]["Depth"] == "1"
        folder = unquote(url.split(DAV, 1)[1]).rstrip("/")
        calls.append(folder)
        rows = "".join(
            f"<d:response><d:href>{DAV}{p.replace(' ', '%20')}</d:href><d:propstat><d:prop>"
            f"<d:getcontentlength>{len(data)}</d:getcontentlength></d:prop></d:propstat></d:response>"
            for p, data in files.items() if p.rsplit("/", 1)[0] == folder)
        body = ('<?xml version="1.0"?><d:multistatus xmlns:d="DAV:">'
                f"<d:response><d:href>{DAV}{folder.replace(' ', '%20')}/</d:href></d:response>{rows}"
                "</d:multistatus>").encode()
        return FakeResponse(status=207, content=body, ctype="application/xml")

    fake.calls = calls
    return fake


class FakeStream:
    """A Nextcloud GET: `data` by chunks of 4 bytes, cut after the first when `cut`."""

    def __init__(self, data, status=200, cut=False, length=None):
        self.status_code = status
        self._data = data
        self._cut = cut
        self.headers = {"Content-Type": "image/jpeg", "Content-Length": str(len(data) if length is None else length)}
        self.closed = False
        self.raw = self

    def stream(self, size, decode_content=True):
        assert decode_content is False, "the bytes are counted as they come"
        for i in range(0, len(self._data), 4):
            if self._cut and i:
                raise dl_mod.requests.ConnectionError("cut")
            yield self._data[i:i + 4]

    def close(self):
        self.closed = True


def fake_get(files, cut=(), asked=None, no_length=()):
    """requests.get over `files`; `asked` collects the paths read; `no_length`: paths served
    without a Content-Length header (chunked)."""
    def get(url, **kw):
        path = unquote(url.split(DAV, 1)[1])
        if asked is not None:
            asked.append(path)
        if path in files:
            stream = FakeStream(files[path], cut=path in cut)
            if path in no_length:
                del stream.headers["Content-Length"]
            return stream
        return FakeStream(b"", status=404)
    return get


@tagged("post_install", "-at_install")
class TestMoves(TransactionCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        # the retouch service runs here (🪄, Adjust, Ask Gen again: see test_lot11 for without)
        cls.env["ir.config_parameter"].sudo().set_param("bf_photos.retouch_service", "1")
        _setup(cls.env)
        cls.alex = new_test_user(cls.env, login="alex_l9", groups="base.group_user,bf_photos.group_photo_pages")
        cls.sam = new_test_user(cls.env, login="sam_l9", groups="base.group_user,bf_photos.group_photo_pages")
        cls.C = cls.env["bf.photo.contribution"]

    def _photo(self, user=None, **vals):
        vals.setdefault("filename", f"PXL_l9_{len(self.C.sudo().search([]))}.jpg")
        vals.setdefault("platform", "pexels")
        vals.setdefault("state", "to_consider")
        vals.setdefault("source_path", f"{EV}/{vals['filename']}")
        return self.C.with_user(user or self.alex).create(vals)

    # --- moves -----------------------------------------------------------------

    def test_every_move_without_consequence_is_made_at_once(self):
        rec = self._photo()
        for target in ("kept", "to_consider", "dismissed", "declined", "withdrawn",
                       "to_consider", "submitted", "published", "submitted"):
            self.assertEqual(rec.move_to(target), {"moved": 1}, target)
            self.assertEqual(rec.state, target)

    def test_leaving_sent_asks_first_and_moves_nothing(self):
        sent = self._photo(state="submitted")
        published = self._photo(state="published")
        both = sent | published
        res = both.move_to("dismissed")
        self.assertEqual(list(res), ["confirm"])
        self.assertEqual(len(res["confirm"]), 1)
        self.assertIn("2", res["confirm"][0])
        self.assertEqual(both.mapped("state"), ["submitted", "published"], "nothing moved on the first ask")
        self.assertEqual(both.move_to("dismissed", True), {"moved": 2})
        self.assertEqual(set(both.mapped("state")), {"dismissed"})

    def test_ready_only_with_its_retouched_file(self):
        # Ready to upload is the retouch's to give: without its file the scripts cannot use it
        cand = self._photo()
        with self.assertRaises(UserError):
            cand.move_to("prepared", True)
        with self.assertRaises(UserError):
            cand.move_warnings("prepared")
        board = self.C.with_user(self.alex).with_context(bf_photos_board=1).browse(cand.id)
        with self.assertRaises(UserError):
            board.write({"state": "prepared"})
        retouched = self._photo(state="dismissed", nc_path=f"{EDITED}/p.jpg")
        self.assertEqual(retouched.move_to("prepared"), {"moved": 1})

    def test_a_consequence_that_appears_after_the_yes_is_asked_again(self):
        sent = self._photo(state="submitted", nc_path=f"{EDITED}/q.jpg")
        first = sent.move_to("dismissed")
        self.assertEqual(len(first["confirm"]), 1)
        # what was said yes to still holds: moved
        self.assertEqual(sent.move_to("dismissed", first["confirm"]), {"moved": 1})
        sent2 = self._photo(state="submitted", nc_path=f"{EDITED}/q2.jpg")
        shown = sent2.move_to("dismissed")["confirm"]
        # asked for Set aside, sent for Kept: a second consequence nobody saw
        again = sent2.move_to("kept", shown)
        self.assertEqual(len(again["confirm"]), 2)
        self.assertEqual(sent2.state, "submitted")

    def test_confirmed_move_from_the_pipeline_context(self):
        sent = self._photo(state="submitted")
        board = self.C.with_user(self.alex).with_context(bf_photos_board=1).browse(sent.id)
        self.assertEqual(board.move_to("dismissed", True), {"moved": 1})

    def test_between_sent_and_published_asks_nothing(self):
        sent = self._photo(state="submitted")
        self.assertEqual(sent.move_warnings("published"), [])
        self.assertEqual(sent.move_to("published"), {"moved": 1})

    def test_back_to_kept_with_a_retouch_asks_first(self):
        ready = self._photo(state="prepared", nc_path=f"{EDITED}/a.jpg")
        plain = self._photo(state="prepared")
        cand = self._photo(state="to_consider")
        self.assertEqual(plain.move_warnings("kept"), [], "no retouched file: nothing to redo")
        self.assertEqual(cand.move_warnings("kept"), [])
        # through To consider: the retouched file is still there, still asked
        back = self._photo(state="to_consider", nc_path=f"{EDITED}/back.jpg")
        self.assertEqual(len(back.move_warnings("kept")), 1)
        res = (ready | plain | cand).move_to("kept")
        self.assertIn("confirm", res)
        self.assertIn("1", res["confirm"][0])
        self.assertEqual(ready.state, "prepared")
        (ready | plain | cand).move_to("kept", confirmed=True)
        self.assertEqual(set((ready | plain | cand).mapped("state")), {"kept"})

    def test_both_consequences_are_said(self):
        sent = self._photo(state="submitted", nc_path=f"{EDITED}/s.jpg")
        self.assertEqual(len(sent.move_warnings("kept")), 2)

    def test_into_sent_dates_but_names_no_batch(self):
        # the batch CSV lists its photos by batch name: a move by hand must not join today's
        rec = self._photo(state="kept")
        rec.move_to("submitted")
        today = fields.Date.context_today(rec)
        self.assertEqual(rec.date_submitted, today)
        self.assertFalse(rec.batch)
        old = self._photo(state="kept", date_submitted="2026-01-02", batch="2026-01-02 - UPLOADED")
        old.move_to("published")
        self.assertEqual((str(old.date_submitted), old.batch, old.date_published),
                         ("2026-01-02", "2026-01-02 - UPLOADED", today), "what was there is kept")

    def test_unknown_status_is_refused(self):
        rec = self._photo()
        with self.assertRaises(UserError):
            rec.move_to("gone")
        with self.assertRaises(UserError):
            rec.move_warnings("gone")

    def test_someone_elses_photo_does_not_move(self):
        theirs = self._photo(user=self.sam, state="submitted")
        with self.assertRaises(AccessError):
            self.C.with_user(self.alex).browse(theirs.id).move_to("dismissed", True)
        self.assertEqual(theirs.state, "submitted")

    def test_board_write_refuses_what_was_not_confirmed(self):
        board = self.C.with_user(self.alex).with_context(bf_photos_board=1)
        sent = board.browse(self._photo(state="submitted").id)
        with self.assertRaises(UserError):
            sent.write({"state": "kept"})
        ready = board.browse(self._photo(state="prepared", nc_path=f"{EDITED}/b.jpg").id)
        with self.assertRaises(UserError):
            ready.write({"state": "kept"})
        ready.write({"state": "to_consider"})  # no consequence: made
        self.assertEqual((sent.state, ready.state), ("submitted", "to_consider"))

    # --- retouching keeps the photo -----------------------------------------------

    def test_enhance_keeps_a_photo_not_kept_yet(self):
        cand, aside = self._photo(), self._photo(state="dismissed")
        (cand | aside).request_enhance("minimal")
        for rec in (cand, aside):
            self.assertEqual(rec.state, "kept")
            self.assertTrue(rec.enhance_requested)
        for state in ("declined", "withdrawn"):  # their nc_path is the file that was sent
            gone = self._photo(state=state, nc_path=f"{EDITED}/{state}.jpg").with_context(bf_photos_confirmed=True)
            with self.assertRaises(UserError):  # refused for its status, even confirmed
                gone.request_enhance("minimal")
            self.assertEqual(gone.state, state)

    def test_a_keep_confirmed_for_other_warnings_is_refused(self):
        # the screen showed nothing (its copy of the photo was stale): the server asks again
        back = self._photo(state="to_consider", nc_path=f"{EDITED}/stale.jpg")
        with self.assertRaises(UserError):
            back.with_context(bf_photos_confirmed=[]).request_enhance("minimal")
        self.assertEqual(back.state, "to_consider")
        shown = (back | self._photo()).keep_warnings()
        self.assertEqual(len(shown), 1, "the server picks the photos it keeps first")
        back.with_context(bf_photos_confirmed=shown).request_enhance("minimal")
        self.assertEqual(back.state, "kept")
        kept = self._photo(state="kept", nc_path=f"{EDITED}/k3.jpg")
        self.assertEqual(kept.keep_warnings(), [], "already kept: nothing to keep first")
        ready = self._photo(state="prepared", nc_path=f"{EDITED}/r3.jpg")
        self.assertEqual(ready.keep_warnings(), [], "🪄 on a ready photo redoes it where it is: nothing asked")
        ready.with_context(bf_photos_confirmed=[]).request_enhance("minimal")
        self.assertEqual(ready.state, "prepared")

    def test_keeping_a_retouched_photo_is_confirmed_first(self):
        aside = self._photo(state="dismissed", nc_path=f"{EDITED}/k.jpg")
        for gesture in (lambda r: r.action_keep(), lambda r: r.request_enhance("minimal"),
                        lambda r: r.set_crop({"x": 0.1, "y": 0.1, "w": 0.5, "h": 0.5})):
            with self.assertRaises(UserError):
                gesture(aside)
            self.assertEqual(aside.state, "dismissed")
        aside.with_context(bf_photos_confirmed=True).request_enhance("minimal")
        self.assertEqual(aside.state, "kept")
        other = self._photo(state="dismissed", nc_path=f"{EDITED}/k2.jpg")
        other.with_context(bf_photos_confirmed=True).action_keep()
        self.assertEqual(other.state, "kept")

    def test_keep_and_enhance_from_the_pipeline_context(self):
        # the form opened from the Pipeline carries its context into the buttons
        cand = self._photo()
        board = self.C.with_user(self.alex).with_context(bf_photos_board=1)
        board.browse(cand.id).request_enhance("minimal")
        self.assertEqual(cand.state, "kept")
        aside = self._photo(state="dismissed")
        board.browse(aside.id).action_keep()
        self.assertEqual(aside.state, "kept")

    def test_ready_without_its_file_is_kept_again_by_a_retouch(self):
        bare = self._photo(state="dismissed")
        bare.sudo().write({"state": "prepared"})  # a state from before 18.0.9.0.0
        bare.request_enhance("minimal")
        self.assertEqual(bare.state, "kept")

    def test_enhance_leaves_a_sent_photo_alone(self):
        sent, cand = self._photo(state="submitted"), self._photo()
        with self.assertRaises(UserError):
            sent.request_enhance("minimal")
        (sent | cand).request_enhance("vivid")
        self.assertEqual((sent.state, bool(sent.enhance_requested)), ("submitted", False))
        self.assertEqual((cand.state, cand.enhance_setting), ("kept", "vivid"))

    def test_crop_keeps_a_photo_not_kept_yet(self):
        aside = self._photo(state="dismissed")
        aside.set_crop({"x": 0.1, "y": 0.1, "w": 0.5, "h": 0.5}, "free")
        self.assertEqual((aside.state, aside.crop_w), ("kept", 0.5))
        self.assertTrue(aside.enhance_requested)
        published = self._photo(state="published")
        with self.assertRaises(UserError):
            published.set_crop({"x": 0.1, "y": 0.1, "w": 0.5, "h": 0.5}, "free")

    def test_enhance_dialog_takes_every_photo_not_sent(self):
        cand, sent = self._photo(), self._photo(state="submitted")
        wiz = self.env["bf.photo.enhance"].with_user(self.alex).with_context(
            active_model="bf.photo.contribution", active_ids=(cand | sent).ids).create({})
        self.assertEqual(wiz.contribution_ids, cand.with_user(self.alex))
        wiz.action_confirm()
        self.assertEqual(cand.state, "kept")

    # --- viewer and download plan ---------------------------------------------------

    def test_viewer_opens_on_the_photos(self):
        a, b = self._photo(), self._photo()
        action = (a | b).action_open_viewer()
        self.assertEqual(action["tag"], "bf_photos.candidates_mosaic")
        self.assertEqual(action["params"], {"ids": [a.id, b.id], "open": a.id})
        self.assertEqual(a.action_download()["params"], {"ids": [a.id]})

    def test_plan_takes_the_retouch_else_the_original(self):
        retouched = self._photo(state="submitted", nc_path=f"{EDITED}/r.jpg")
        gone_retouch = self._photo(state="dismissed", nc_path=f"{EDITED}/thrown.jpg")
        lost = self._photo(state="kept")
        files = {f"{EDITED}/r.jpg": b"R" * 10, retouched.source_path: b"o" * 3,
                 gone_retouch.source_path: b"O" * 7}
        fake = fake_folders(files)
        with patch.object(page_mod.requests, "request", fake):
            plan = (retouched | gone_retouch | lost).with_user(self.alex).download_plan()
        self.assertEqual(plan["batches"], [[retouched.id, gone_retouch.id]])
        self.assertEqual(plan["sizes"], [17])
        self.assertEqual(plan["bytes"], 17, "10 for the retouch (not the 3 of the original), 7 for the fallback")
        self.assertEqual(plan["missing"], [lost.filename])
        self.assertEqual(sorted(fake.calls), sorted({EDITED, EV}), "one PROPFIND per folder")

    def test_plan_cuts_by_size_and_by_count(self):
        recs = self.C
        files = {}
        for _i in range(5):
            rec = self._photo()
            files[rec.source_path] = b"x" * 40
            recs |= rec
        with patch.object(page_mod.requests, "request", fake_folders(files)), \
                patch.object(contrib_mod, "DOWNLOAD_MAX_BYTES", 100):
            plan = recs.with_user(self.alex).download_plan()
        self.assertEqual([len(b) for b in plan["batches"]], [2, 2, 1])
        with patch.object(page_mod.requests, "request", fake_folders(files)), \
                patch.object(contrib_mod, "DOWNLOAD_MAX_FILES", 3):
            plan = recs.with_user(self.alex).download_plan()
        self.assertEqual([len(b) for b in plan["batches"]], [3, 2])
        self.assertEqual(plan["batches"][0] + plan["batches"][1], recs.ids, "the order of the selection")

    def test_plan_needs_the_photos_group(self):
        emp = new_test_user(self.env, login="emp_l9", groups="base.group_user")
        rec = self._photo(user=emp)
        with self.assertRaises(AccessError):
            rec.with_user(emp).download_plan()

    def test_plan_never_reads_outside_the_page_roots(self):
        rec = self._photo(source_path="/Documents/Taxes/2025.jpg", nc_path=f"{EV}/../../../Documents/x.jpg")
        self.assertEqual(rec._download_paths(), [])
        fake = fake_folders({})
        with patch.object(page_mod.requests, "request", fake):
            plan = rec.download_plan()
        self.assertEqual((plan["batches"], plan["missing"], fake.calls), ([], [rec.filename], []))


@tagged("post_install", "-at_install")
class TestDownloadRoute(HttpCase):

    def setUp(self):
        super().setUp()
        _setup(self.env)
        self.alex = new_test_user(self.env, login="alex_dl", password="alex_dl_pw",
                                  groups="base.group_user,bf_photos.group_photo_pages")
        self.sam = new_test_user(self.env, login="sam_dl", password="sam_dl_pw",
                                 groups="base.group_user,bf_photos.group_photo_pages")
        new_test_user(self.env, login="emp_dl", password="emp_dl_pw", groups="base.group_user")
        C = self.env["bf.photo.contribution"]
        self.retouched = C.with_user(self.alex).create({
            "filename": "a.heic", "platform": "pexels", "state": "submitted",
            "source_path": f"{EV}/a.heic", "nc_path": f"{EDITED}/a.jpg"})
        self.thrown = C.with_user(self.alex).create({
            "filename": "b.jpg", "platform": "pexels", "state": "dismissed",
            "source_path": f"{EV}/b.jpg", "nc_path": f"{EDITED}/b.jpg"})
        self.twin = C.with_user(self.alex).create({
            "filename": "c.jpg", "platform": "pexels", "state": "to_consider",
            "source_path": f"{EV}/sub/b.jpg"})
        self.lost = C.with_user(self.alex).create({
            "filename": "lost.jpg", "platform": "pexels", "state": "kept", "source_path": f"{EV}/lost.jpg"})
        self.theirs = C.with_user(self.sam).create({
            "filename": "s.jpg", "platform": "pexels", "state": "kept", "source_path": f"{EV}/s.jpg"})
        self.files = {f"{EDITED}/a.jpg": b"RETOUCHED-A", f"{EV}/a.heic": b"original-a",
                      f"{EV}/b.jpg": b"original-b", f"{EV}/sub/b.jpg": b"twin-b", f"{EV}/s.jpg": b"sam"}

    def _get(self, login, ids, files=None, cut=(), asked=None, no_length=(), **params):
        self.authenticate(login, f"{login}_pw")
        query = "&".join([f"ids={','.join(map(str, ids))}"] + [f"{k}={v}" for k, v in params.items()])
        with patch.object(dl_mod.requests, "get", fake_get(files or self.files, cut, asked, no_length)):
            return self.url_open(f"/bf_photos/download?{query}")

    def test_one_photo_comes_alone_retouched(self):
        with self._sizes():
            r = self._get("alex_dl", [self.retouched.id])
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.content, b"RETOUCHED-A")
        self.assertIn("attachment", r.headers["Content-Disposition"])
        self.assertIn("a.jpg", r.headers["Content-Disposition"])
        self.assertEqual(r.headers["Content-Type"], "image/jpeg")
        self.assertEqual(r.headers["Content-Length"], "11")

    def test_one_photo_whose_retouch_is_gone_comes_as_the_original(self):
        with self._sizes():
            r = self._get("alex_dl", [self.thrown.id])
        self.assertEqual((r.status_code, r.content), (200, b"original-b"))

    def _sizes(self, files=None):
        return patch.object(page_mod.requests, "request", fake_folders(files or self.files))

    def test_several_come_as_one_zip(self):
        ids = [self.retouched.id, self.thrown.id, self.twin.id, self.lost.id, self.theirs.id]
        with self._sizes():
            r = self._get("alex_dl", ids, part=2, of=3)
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.headers["Content-Type"], "application/zip")
        self.assertIn("(2 of 3).zip", unquote(r.headers["Content-Disposition"]))
        with zipfile.ZipFile(io.BytesIO(r.content)) as zf:
            self.assertIsNone(zf.testzip())
            names = zf.namelist()
            self.assertEqual(names, ["a.jpg", "b.jpg", "b (2).jpg", "_not-found.txt"],
                             "selection order; same name twice kept apart; someone else's photo left out")
            self.assertEqual(zf.read("a.jpg"), b"RETOUCHED-A")
            self.assertEqual(zf.read("b.jpg"), b"original-b")
            self.assertEqual(zf.read("b (2).jpg"), b"twin-b")
            self.assertEqual(zf.read("_not-found.txt"), b"lost.jpg\n")
            for zi in zf.infolist():
                self.assertEqual(zi.external_attr >> 16, 0o644, "readable once extracted")
                self.assertEqual(zi.extra, b"", "no Zip64 for files of known size")
        self.assertEqual(int(r.headers["Content-Length"]), len(r.content), "the length announced is exact")

    def test_zip_length_holds_for_any_name(self):
        names = {f"{EV}/été à Taupō.jpg": b"x" * 1000, f"{EV}/a.jpg": b"", f"{EV}/b.jpg": b"y" * 7}
        C = self.env["bf.photo.contribution"].with_user(self.alex)
        recs = [C.create({"filename": f"z{i}.jpg", "platform": "pexels", "state": "kept", "source_path": p})
                for i, p in enumerate(names)]
        with self._sizes(names):
            r = self._get("alex_dl", [rec.id for rec in recs], files=names)
        self.assertEqual(int(r.headers["Content-Length"]), len(r.content))
        with zipfile.ZipFile(io.BytesIO(r.content)) as zf:
            self.assertIsNone(zf.testzip())
            self.assertEqual(zf.read("été à Taupō.jpg"), b"x" * 1000)

    def test_a_cut_transfer_ends_short_and_stops(self):
        asked = []
        ids = [self.thrown.id, self.retouched.id]
        with self._sizes(), self.assertRaises(dl_mod.requests.RequestException):
            # the browser sees a failed download, never a whole-looking .zip missing a photo
            self._get("alex_dl", ids, cut={f"{EV}/b.jpg"}, asked=asked)
        self.assertEqual(asked, [f"{EV}/b.jpg"], "the files after the cut are not read for nothing")

    def test_a_file_whose_size_changed_ends_short(self):
        # the retouch rewrote it after the sizes were read: never fitted into the .zip
        for served in (b"original-b and more", b"orig", ):
            for no_length in ((), (f"{EV}/b.jpg",)):  # with or without its Content-Length
                asked = []
                with self._sizes(), self.assertRaises(dl_mod.requests.RequestException, msg=(served, no_length)):
                    self._get("alex_dl", [self.thrown.id, self.retouched.id],
                              files={**self.files, f"{EV}/b.jpg": served}, asked=asked, no_length=no_length)
                self.assertEqual(asked, [f"{EV}/b.jpg"])
        with self._sizes(), self.assertRaises(dl_mod.requests.RequestException):
            self._get("alex_dl", [self.thrown.id], files={**self.files, f"{EV}/b.jpg": b"original-b, longer"},
                      no_length=(f"{EV}/b.jpg",))

    def test_one_photo_comes_alone_whatever_its_size(self):
        with self._sizes(), patch.object(dl_mod, "DOWNLOAD_MAX_BYTES", 5):
            r = self._get("alex_dl", [self.retouched.id])
        self.assertEqual(r.content, b"RETOUCHED-A", "a batch of its own in the plan: served")

    def test_part_numbers_are_decimal_only(self):
        with self._sizes():
            r = self._get("alex_dl", [self.retouched.id, self.thrown.id], part="²", of="3")
        self.assertEqual(r.status_code, 200)

    def test_more_than_one_batch_is_refused(self):
        with self._sizes(), patch.object(dl_mod, "DOWNLOAD_MAX_BYTES", 15):
            r = self._get("alex_dl", [self.retouched.id, self.thrown.id])
        self.assertEqual(r.status_code, 404, "11 + 10 bytes: over a batch of 15")

    def test_refused(self):
        with self._sizes({**self.files, f"{EV}/e.jpg": b"emp"}):
            self.assertEqual(self._get("alex_dl", [self.theirs.id]).status_code, 404, "someone else's photo")
            self.assertEqual(self._get("alex_dl", [self.lost.id]).status_code, 404, "in no folder")
            # their own photo, readable by its record rules: only the group check refuses it
            emp = self.env["res.users"].search([("login", "=", "emp_dl")])
            own = self.env["bf.photo.contribution"].with_user(emp).create({
                "filename": "e.jpg", "platform": "pexels", "state": "kept", "source_path": f"{EV}/e.jpg"})
            self.assertEqual(self._get("emp_dl", [own.id], files={f"{EV}/e.jpg": b"emp"}).status_code, 404,
                             "without the photos group")
            # one of their own among too many ids: only the cap refuses it
            too_many = [self.retouched.id] + list(range(10 ** 6, 10 ** 6 + contrib_mod.DOWNLOAD_MAX_FILES))
            self.assertEqual(self._get("alex_dl", too_many).status_code, 404, "over the cap")
            at_cap = too_many[:contrib_mod.DOWNLOAD_MAX_FILES]
            self.assertEqual(self._get("alex_dl", at_cap).status_code, 200, "at the cap: served")
            self.authenticate("alex_dl", "alex_dl_pw")
            self.assertEqual(self.url_open("/bf_photos/download?ids=1,x").status_code, 404)
