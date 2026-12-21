"""18.0.12.0.0: photos put on a page from the mosaic, grouping by day, month, year or place, and a
map whose positions never get better than about 1 km."""
import importlib.util
import pathlib
from datetime import datetime
from unittest.mock import patch

import requests

from odoo.exceptions import AccessError, UserError
from odoo.tests import HttpCase, TransactionCase, new_test_user, tagged

from ..controllers.pages import BfPhotoPages
from ..models import bf_photo_page as page_mod
from ..models.bf_photo_page import map_round, page_path, place_of
from .test_pages import EV, FakeResponse, _setup

PEX = "/Documents/Pexels/2026-12-14 - UPLOADED"


def naive(*args):
    return datetime(*args)  # noqa: DTZ001 - a UTC instant as Odoo keeps it


def gps_propfind(lat, lon, fileid="900"):
    body = ('<?xml version="1.0"?><d:multistatus xmlns:d="DAV:" xmlns:oc="http://owncloud.org/ns" '
            'xmlns:nc="http://nextcloud.org/ns"><d:response><d:href>/x</d:href><d:propstat><d:prop>'
            f"<oc:fileid>{fileid}</oc:fileid>"
            "<nc:metadata-photos-size><width>4000</width><height>3000</height></nc:metadata-photos-size>"
            "<nc:metadata-photos-original_date_time>1796764869</nc:metadata-photos-original_date_time>"
            f"<nc:metadata-photos-gps><latitude>{lat}</latitude><longitude>{lon}</longitude>"
            "<altitude>12.5</altitude></nc:metadata-photos-gps>"
            "</d:prop></d:propstat></d:response></d:multistatus>").encode()

    def fake(method, url, **kw):
        assert method == "PROPFIND"
        assert "metadata-photos-gps" in kw.get("data", ""), "the position is asked for"
        return FakeResponse(status=207, content=body, ctype="application/xml")

    return fake


class Lot12Base:

    @classmethod
    def _users(cls):
        _setup(cls.env)
        cls.alex = new_test_user(cls.env, login="alex_l12", groups="base.group_user,bf_photos.group_photo_pages",
                                 tz="Pacific/Auckland", lang="en_US")
        cls.sam = new_test_user(cls.env, login="sam_l12", groups="base.group_user,bf_photos.group_photo_pages")
        cls.emp = new_test_user(cls.env, login="emp_l12", groups="base.group_user")
        cls.C = cls.env["bf.photo.contribution"]
        cls.Page = cls.env["bf.photo.page"]
        cls.Pick = cls.env["bf.photo.page.pick"]

    def _photo(self, name, state="to_consider", user=None, **vals):
        vals = {"filename": name, "platform": "pexels", "state": state,
                "source_path": f"{EV}/{name}", **vals}
        return self.C.with_user(user or self.alex).create(vals)

    def _pick(self, photos, user=None, **vals):
        user = user or self.alex
        return self.Pick.with_user(user).create({"contribution_ids": [(6, 0, photos.ids)], **vals})


@tagged("post_install", "-at_install")
class TestPutOnPage(Lot12Base, TransactionCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls._users()

    # --- helpers ----------------------------------------------------------

    def test_place_of_a_file_name(self):
        self.assertEqual(place_of(f"{EV}/PXL_20261214_101112345__Pine-Hill.jpg"), "Pine Hill")
        self.assertEqual(place_of(f"{EV}/IMG_0001__Whakapapa-Village.HEIC"), "Whakapapa Village")
        self.assertFalse(place_of(f"{EV}/IMG_0001.jpg"))
        self.assertFalse(place_of("/Photos/Events/2026/Te__Aro/IMG_1.jpg"), "a folder's name is not the photo's")
        self.assertFalse(place_of(False))

    def test_the_retouched_version_when_there_is_one(self):
        cand = self._photo("a.jpg", "to_consider")
        kept = self._photo("b.jpg", "kept", nc_path=f"{PEX}/b.jpg")
        ready = self._photo("c.jpg", "prepared", nc_path=f"{PEX}/c.jpg")
        sent = self._photo("d.jpg", "submitted", nc_path=f"{PEX}/d.jpg")
        only_copy = self._photo("e.jpg", "submitted", source_path=False, nc_path=f"{PEX}/e.jpg")
        self.assertEqual(page_path(cand), f"{EV}/a.jpg")
        self.assertEqual(page_path(kept), f"{EV}/b.jpg", "kept, not retouched yet: the original")
        self.assertEqual(page_path(ready), f"{PEX}/c.jpg")
        self.assertEqual(page_path(sent), f"{PEX}/d.jpg")
        self.assertEqual(page_path(only_copy), f"{PEX}/e.jpg")

    # --- the position never better than about 1 km --------------------------

    def test_line_position_is_rounded_whoever_writes_it(self):
        page = self.Page.with_user(self.alex).create({"name": "Trip", "slug": "trip"})
        Line = self.env["bf.photo.page.line"]
        line = Line.with_user(self.alex).create({"page_id": page.id, "nc_path": f"{EV}/a.jpg",
                                                 "map_lat": -41.2923456, "map_lon": 174.7787654})
        self.assertEqual((line.map_lat, line.map_lon), (-41.29, 174.78))
        line.sudo().write({"map_lat": -39.2856789, "map_lon": 175.5612345})
        self.env.flush_all()
        self.env.cr.execute("SELECT map_lat, map_lon FROM bf_photo_page_line WHERE id = %s", [line.id])
        self.assertEqual(self.env.cr.fetchone(), (-39.29, 175.56), "stored rounded, not only shown rounded")
        self.assertEqual(map_round(-0.004), -0.0)

    # --- the wizard -------------------------------------------------------

    def test_new_page_from_a_selection(self):
        cand = self._photo("PXL_1__Pine-Hill.jpg", latitude=-41.2923456, longitude=174.7787654,
                           taken_at=naive(2026, 12, 14, 1, 0, 0))
        ready = self._photo("PXL_2.jpg", "prepared", nc_path=f"{PEX}/PXL_2.jpg", location="Lakeside",
                            alt_text="A tui", taken_at=naive(2026, 12, 13, 1, 0, 0))
        wiz = self._pick(cand | ready, name="Été à Lakeside !", group_by="place")
        res = wiz.action_put()
        page = self.Page.with_user(self.alex).search([("name", "=", "Été à Lakeside !")])
        self.assertEqual(len(page), 1)
        self.assertEqual(page.slug, "ete-a-lakeside")
        self.assertEqual((page.visibility, page.published, page.group_by, page.show_map, page.map_open),
                         ("private", False, "place", True, True),
                         "private, unpublished; its map on and open on arrival (18.0.15.0.0)")
        self.assertEqual(res["params"]["next"]["res_id"], page.id, "the new page opens")
        lines = page.line_ids
        self.assertEqual(lines.mapped("nc_path"), [f"{PEX}/PXL_2.jpg", f"{EV}/PXL_1__Pine-Hill.jpg"],
                         "oldest first; the retouched copy of the prepared photo")
        by_path = {line.nc_path: line for line in lines}
        first = by_path[f"{EV}/PXL_1__Pine-Hill.jpg"]
        self.assertEqual(first.place, "Pine Hill")
        self.assertEqual((first.map_lat, first.map_lon), (-41.29, 174.78))
        self.assertEqual(first.taken_at, naive(2026, 12, 14, 1, 0, 0))
        second = by_path[f"{PEX}/PXL_2.jpg"]
        self.assertEqual((second.place, second.alt_text, second.contribution_id), ("Lakeside", "A tui", ready))
        self.assertEqual((second.map_lat, second.map_lon), (0.0, 0.0), "no position, none invented")

    def test_free_address_for_a_new_page(self):
        self.Page.with_user(self.sam).create({"name": "Trip", "slug": "trip"})
        self._pick(self._photo("a.jpg"), name="Trip").action_put()
        self._pick(self._photo("b.jpg"), name="Trip").action_put()
        self.assertEqual(sorted(self.Page.with_user(self.alex).search([]).mapped("slug")), ["trip-2", "trip-3"],
                         "another person's page keeps its address")
        self._pick(self._photo("c.jpg"), name="!!!").action_put()
        self.assertIn("photos", self.Page.with_user(self.alex).search([]).mapped("slug"))

    def test_existing_page_skips_what_it_has_and_what_it_may_not_show(self):
        page = self.Page.with_user(self.alex).create({"name": "Trip", "slug": "trip"})
        a, b = self._photo("a.jpg"), self._photo("b.jpg")
        outside = self._photo("c.jpg", source_path="/Documents/Contracts/c.jpg")
        self._pick(a, target="existing", page_id=page.id).action_put()
        res = self._pick(a | b | outside, target="existing", page_id=page.id).action_put()
        self.assertEqual(page.line_ids.mapped("nc_path"), [f"{EV}/a.jpg", f"{EV}/b.jpg"])
        msg = res["params"]["message"]
        self.assertIn("1 photo(s) put", msg)
        self.assertIn("1 already", msg)
        self.assertIn("1 left out", msg)
        self.assertEqual(res["params"]["type"], "warning")
        self.assertGreater(page.line_ids[1].sequence, page.line_ids[0].sequence, "added after")

    def test_a_photo_already_on_the_page_by_hand(self):
        page = self.Page.with_user(self.alex).create(
            {"name": "Trip", "slug": "trip", "line_ids": [(0, 0, {"nc_path": f"{EV}/a.jpg"})]})
        self._pick(self._photo("a.jpg"), target="existing", page_id=page.id).action_put()
        self.assertEqual(len(page.line_ids), 1)

    def test_only_ones_own_photos_and_pages(self):
        mine = self._photo("a.jpg")
        theirs = self._photo("z.jpg", user=self.sam)
        their_page = self.Page.with_user(self.sam).create({"name": "Theirs", "slug": "theirs"})
        # a wizard given someone else's ids puts none of them anywhere
        wiz = self.Pick.with_user(self.alex).create({"contribution_ids": [(6, 0, (mine | theirs).sudo().ids)],
                                                     "name": "Mine"})
        wiz.action_put()
        page = self.Page.with_user(self.alex).search([("name", "=", "Mine")])
        self.assertEqual(page.line_ids.mapped("nc_path"), [f"{EV}/a.jpg"])
        # someone else's page: refused at once (its title would read back through the wizard)
        with self.assertRaises(AccessError), self.env.cr.savepoint():
            self.Pick.with_user(self.alex).create({"contribution_ids": [(6, 0, mine.ids)], "target": "existing",
                                                   "page_id": their_page.id})
        # and, past that check, the page is searched under the rules: never filled
        wiz = self.Pick.with_user(self.alex).create({"contribution_ids": [(6, 0, mine.ids)], "target": "existing"})
        wiz.sudo().page_id = their_page
        with self.assertRaisesRegex(UserError, "Choose the page"):
            wiz.action_put()
        self.assertFalse(their_page.sudo().line_ids)
        # nor someone else's wizard
        with self.assertRaises(AccessError):
            wiz.with_user(self.sam).read(["target"])

    def test_a_picked_photo_stays_on_a_following_page(self):
        page = self.Page.with_user(self.alex).create({"name": "Pexels", "slug": "pexels-l12", "follow_platform": "pexels"})
        kept = self._photo("k.jpg", "kept")
        self._pick(kept, target="existing", page_id=page.id).action_put()
        line = page.line_ids
        self.assertTrue(line.picked)
        kept.with_user(self.alex).write({"rating": 3})  # any write of a synced entry syncs the page
        page.sudo()._sync_followed()
        self.assertTrue(line.active, "put there by hand: the following page keeps it")

    def test_an_archived_line_is_put_back(self):
        sent = self._photo("s.jpg", "published", nc_path=f"{PEX}/s.jpg")
        page = self.Page.with_user(self.alex).create({"name": "Pexels", "slug": "pexels-l12", "follow_platform": "pexels"})
        line = page.line_ids
        sent.sudo().write({"state": "submitted"})
        page.sudo()._sync_followed()
        self.assertFalse(line.active, "no longer published: let go")
        res = self._pick(sent, target="existing", page_id=page.id).action_put()
        self.assertTrue(line.active and line.picked, "put back, by hand now")
        self.assertIn("1 photo(s) put", res["params"]["message"])
        self.assertEqual(len(page.with_context(active_test=False).line_ids), 1, "not doubled")

    def test_two_entries_of_one_file(self):
        page = self.Page.with_user(self.alex).create({"name": "Trip", "slug": "trip"})
        a = self._photo("a.jpg")
        b = self._photo("a.jpg", platform="flickr")
        res = self._pick(a | b, target="existing", page_id=page.id).action_put()
        self.assertEqual(len(page.line_ids), 1)
        self.assertIn("1 already", res["params"]["message"])

    def test_another_file_takes_its_own_place_and_position(self):
        page = self.Page.with_user(self.alex).create({"name": "Trip", "slug": "trip"})
        Line = self.env["bf.photo.page.line"].with_user(self.alex)
        line = Line.create({"page_id": page.id, "nc_path": f"{EV}/IMG_1__Pine-Hill.jpg"})
        line.sudo().write({"map_lat": -41.29, "map_lon": 174.78})
        line.write({"nc_path": f"{EV}/IMG_2__Riverbend.jpg"})
        self.assertEqual((line.place, line.map_lat, line.map_lon), ("Riverbend", 0.0, 0.0))
        line.write({"place": "Ahuriri"})
        line.write({"nc_path": f"{EV}/IMG_3__Taupo.jpg"})
        self.assertEqual(line.place, "Ahuriri", "a place written by hand stays")
        self.assertFalse(place_of(f"{EV}/Screenshot__2026-12-14.png"), "a date is not a place")

    def test_refresh_drops_a_position_taken_off_the_file(self):
        page = self.Page.with_user(self.alex).create({"name": "Trip", "slug": "trip"})
        line = self.env["bf.photo.page.line"].with_user(self.alex).create({"page_id": page.id, "nc_path": f"{EV}/h.jpg"})
        line.sudo().write({"nc_fileid": "1", "ratio": 1.5, "map_lat": -41.29, "map_lon": 174.78})
        from .test_pages import fake_propfind
        with patch.object(page_mod.requests, "request", side_effect=fake_propfind()):
            page.action_refresh_from_nextcloud()
        self.assertEqual((line.map_lat, line.map_lon, line.nc_fileid), (0.0, 0.0, "777"))

    def test_refresh_keeps_the_id_of_a_moved_file(self):
        page = self.Page.with_user(self.alex).create({"name": "Trip", "slug": "trip"})
        line = self.env["bf.photo.page.line"].with_user(self.alex).create({"page_id": page.id, "nc_path": f"{EV}/m.jpg"})
        line.sudo().write({"nc_fileid": "55", "ratio": 1.5, "map_lat": -41.29, "map_lon": 174.78})
        # not at its path; its preview by id still comes (moved), or Nextcloud does not answer
        def moved(url, **kw):
            return FakeResponse(status=200, content=b"x", ctype="image/jpeg")

        def down(url, **kw):
            raise requests.ConnectionError("down")

        def maintenance(url, **kw):
            return FakeResponse(status=503, content=b"", ctype="text/html")

        for get in (moved, down, maintenance):
            with patch.object(page_mod.requests, "request", return_value=FakeResponse(status=404)), \
                    patch.object(page_mod.requests, "get", get):
                page.action_refresh_from_nextcloud()
        self.assertEqual((line.nc_fileid, line.ratio, line.map_lat), ("55", 1.5, -41.29),
                         "not found at its path: everything it had stays")

    def test_a_first_read_keeps_the_position_the_line_has(self):
        page = self.Page.with_user(self.alex).create({"name": "Trip", "slug": "trip"})
        line = self.env["bf.photo.page.line"].with_user(self.alex).create(
            {"page_id": page.id, "nc_path": f"{EV}/f.jpg", "map_lat": -41.29, "map_lon": 174.78})
        from .test_pages import fake_propfind
        with patch.object(page_mod.requests, "request", side_effect=fake_propfind()):
            line._ensure_meta()
        self.assertEqual((line.nc_fileid, line.map_lat, line.map_lon), ("777", -41.29, 174.78))

    def test_same_file_written_again_resets_nothing(self):
        page = self.Page.with_user(self.alex).create({"name": "Trip", "slug": "trip"})
        line = self.env["bf.photo.page.line"].with_user(self.alex).create({"page_id": page.id, "nc_path": f"{EV}/a.jpg"})
        line.sudo().write({"nc_fileid": "9", "ratio": 1.5, "map_lat": -41.29, "map_lon": 174.78,
                           "taken_at": naive(2026, 12, 1, 0, 0, 0)})
        vals = {"nc_path": f"{EV}/a.jpg", "caption": "Same"}
        line.write(vals)
        self.assertEqual((line.nc_fileid, line.map_lat, line.taken_at), ("9", -41.29, naive(2026, 12, 1, 0, 0, 0)))
        self.assertEqual(vals, {"nc_path": f"{EV}/a.jpg", "caption": "Same"}, "the caller's dict untouched")

    def test_picking_a_followed_photo_keeps_it(self):
        sent = self._photo("s.jpg", "published", nc_path=f"{PEX}/s.jpg")
        page = self.Page.with_user(self.alex).create({"name": "Pexels", "slug": "pexels-l12", "follow_platform": "pexels"})
        line = page.line_ids
        self.assertFalse(line.picked)
        res = self._pick(sent, target="existing", page_id=page.id).action_put()
        self.assertIn("1 already", res["params"]["message"])
        self.assertTrue(line.picked)
        sent.sudo().write({"state": "submitted"})
        page.sudo()._sync_followed()
        self.assertTrue(line.active, "put there by hand too: stays")

    def test_put_back_as_the_photo_is_today(self):
        sent = self._photo("s.jpg", "published", nc_path=f"{PEX}/s.jpg")
        page = self.Page.with_user(self.alex).create({"name": "Pexels", "slug": "pexels-l12", "follow_platform": "pexels"})
        line = page.line_ids
        sent.sudo().write({"state": "submitted"})
        page.sudo()._sync_followed()
        sent.sudo().write({"nc_path": f"{PEX}/s-v2.jpg"})
        self._pick(sent, target="existing", page_id=page.id).action_put()
        self.assertEqual((line.active, line.nc_path), (True, f"{PEX}/s-v2.jpg"))

    def test_reading_is_bounded_in_time(self):
        page = self.Page.with_user(self.alex).create({"name": "Trip", "slug": "trip"})
        Line = self.env["bf.photo.page.line"].with_user(self.alex)
        lines = Line.create([{"page_id": page.id, "nc_path": f"{EV}/{i}.jpg"} for i in range(3)])
        clock = iter([0.0, 0.0, 9.0, 9.0, 9.0])
        with patch.object(page_mod.requests, "request", side_effect=gps_propfind("-41.3", "174.8")), \
                patch.object(page_mod.time, "monotonic", side_effect=lambda: next(clock)):
            lines._ensure_meta(budget=5)
        self.assertEqual(lines.mapped("nc_fileid"), ["900", False, False], "one read, the rest another time")

    def test_wizard_needs_the_pages_group(self):
        photo = self._photo("a.jpg", user=self.emp)
        with self.assertRaises(AccessError):
            self.Pick.with_user(self.emp).create({"contribution_ids": [(6, 0, photo.ids)], "name": "x"})

    def test_title_or_page_required(self):
        with self.assertRaises(UserError):
            self._pick(self._photo("a.jpg"), name="  ").action_put()
        with self.assertRaises(UserError):
            self._pick(self._photo("b.jpg"), target="existing").action_put()

    def test_defaults_from_a_list_selection(self):
        a, b = self._photo("a.jpg"), self._photo("b.jpg")
        vals = self.Pick.with_user(self.alex).with_context(
            active_model="bf.photo.contribution", active_ids=(a | b).ids).default_get(["contribution_ids"])
        self.assertEqual(vals["contribution_ids"], [(6, 0, (a | b).ids)])
        vals = self.Pick.with_user(self.alex).with_context(
            active_model="res.partner", active_ids=[1]).default_get(["contribution_ids"])
        self.assertFalse(vals.get("contribution_ids"))

    def test_following_page_lines_get_place_and_position(self):
        sent = self._photo("PXL_9__Lakeside.jpg", "published", nc_path=f"{PEX}/PXL_9__Lakeside.jpg",
                           latitude=-41.2856, longitude=174.7671)
        page = self.Page.with_user(self.alex).create({"name": "Pexels", "slug": "pexels-l12", "follow_platform": "pexels"})
        line = page.line_ids
        self.assertEqual(line.contribution_id, sent)
        self.assertEqual((line.place, line.map_lat, line.map_lon), ("Lakeside", -41.29, 174.77))

    # --- Nextcloud's reading ---------------------------------------------------

    def test_nextcloud_position_rounded_and_the_entrys_instant_kept(self):
        page = self.Page.with_user(self.alex).create({"name": "Trip", "slug": "trip"})
        hand = self.env["bf.photo.page.line"].with_user(self.alex).create({"page_id": page.id, "nc_path": f"{EV}/h.jpg"})
        photo = self._photo("p.jpg", taken_at=naive(2026, 12, 14, 8, 0, 0), latitude=-39.1, longitude=175.6)
        self._pick(photo, target="existing", page_id=page.id).action_put()
        tied = page.line_ids - hand
        with patch.object(page_mod.requests, "request", side_effect=gps_propfind("-41.2923456", "174.7787654")):
            (hand | tied)._ensure_meta()
        self.assertEqual((hand.map_lat, hand.map_lon), (-41.29, 174.78), "read in Nextcloud, rounded")
        self.assertEqual(hand.taken_at, naive(2026, 12, 8, 21, 21, 9), "no entry: Nextcloud's instant")
        self.assertEqual(tied.taken_at, naive(2026, 12, 14, 8, 0, 0), "the entry's corrected instant wins")
        self.assertEqual((tied.map_lat, tied.map_lon), (-39.1, 175.6), "the entry's position wins")
        self.assertEqual(tied.nc_fileid, "900")


@tagged("post_install", "-at_install")
class TestGrouping(Lot12Base, TransactionCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls._users()
        page = cls.Page.with_user(cls.alex).create({"name": "Trip", "slug": "trip", "lang": "en_US"})
        Line = cls.env["bf.photo.page.line"].sudo()
        rows = [  # path, UTC instant, place
            ("a.jpg", naive(2026, 11, 30, 12, 0, 0), "Lakeside"),   # 1 December in Auckland
            ("b.jpg", naive(2026, 12, 14, 1, 0, 0), "Pine Hill"),
            ("c.jpg", naive(2026, 12, 13, 22, 0, 0), "Pine Hill"),
            ("d.jpg", naive(2025, 6, 1, 0, 0, 0), "Lakeside"),
            ("e.jpg", False, "Riverbend"),
            ("f.jpg", naive(2026, 12, 20, 0, 0, 0), False),
        ]
        for path, when, place in rows:
            Line.create({"page_id": page.id, "nc_path": f"{EV}/{path}", "taken_at": when, "place": place})
        cls.page = page

    def _names(self, by, order="asc"):
        figures = BfPhotoPages._figures(self.page)
        return [(sec["label"], [line.nc_path.rsplit("/", 1)[1] for line in sec["lines"]])
                for sec in BfPhotoPages._sections(self.page, figures, by, order)]

    def test_by_day_in_the_authors_time_zone(self):
        self.assertEqual(self._names("day"), [
            ("Sunday, June 1, 2025", ["d.jpg"]),
            ("Tuesday, December 1, 2026", ["a.jpg"]),
            ("Monday, December 14, 2026", ["c.jpg", "b.jpg"]),
            ("Sunday, December 20, 2026", ["f.jpg"]),
            (False, ["e.jpg"]),
        ])
        self.assertEqual(self._names("day", "desc"), [
            ("Sunday, December 20, 2026", ["f.jpg"]),
            ("Monday, December 14, 2026", ["b.jpg", "c.jpg"]),
            ("Tuesday, December 1, 2026", ["a.jpg"]),
            ("Sunday, June 1, 2025", ["d.jpg"]),
            (False, ["e.jpg"]),
        ], "undated last, either way")

    def test_by_month_and_year(self):
        self.assertEqual(self._names("month"), [
            ("June 2025", ["d.jpg"]), ("December 2026", ["a.jpg", "c.jpg", "b.jpg", "f.jpg"]), (False, ["e.jpg"])])
        self.assertEqual(self._names("year", "desc"), [
            ("2026", ["f.jpg", "b.jpg", "c.jpg", "a.jpg"]), ("2025", ["d.jpg"]), (False, ["e.jpg"])])

    def test_by_place_in_the_order_of_the_trip(self):
        self.assertEqual(self._names("place"), [
            ("Lakeside", ["d.jpg", "a.jpg"]), ("Pine Hill", ["c.jpg", "b.jpg"]), ("Riverbend", ["e.jpg"]), (False, ["f.jpg"])])
        self.assertEqual(self._names("place", "desc"), [
            ("Pine Hill", ["b.jpg", "c.jpg"]), ("Lakeside", ["a.jpg", "d.jpg"]), ("Riverbend", ["e.jpg"]), (False, ["f.jpg"])])

    def test_the_pages_default(self):
        self.page.write({"group_by": "year", "sort_order": "desc"})
        figures = BfPhotoPages._figures(self.page)
        self.assertEqual([sec["label"] for sec in BfPhotoPages._sections(self.page, figures)], ["2026", "2025", False])

    def test_no_position_without_the_map(self):
        self.page.show_map = False  # on by default since 18.0.15.0.0
        self.page.line_ids[0].sudo().write({"map_lat": -41.2923, "map_lon": 174.7788})
        self.assertFalse(any(fig["lat"] for fig in BfPhotoPages._figures(self.page).values()))
        self.page.show_map = True
        located = [fig for fig in BfPhotoPages._figures(self.page).values() if fig["lat"]]
        self.assertEqual([(fig["lat"], fig["lon"]) for fig in located], [("-41.29", "174.78")])


@tagged("post_install", "-at_install")
class TestMigration(Lot12Base, TransactionCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls._users()

    def test_existing_lines_get_place_position_and_instant(self):
        photo = self._photo("PXL_5.jpg", "published", nc_path=f"{PEX}/PXL_5.jpg", location="Riverbend",
                            latitude=-39.4928123, longitude=176.9120456, taken_at=naive(2026, 12, 1, 2, 0, 0))
        page = self.Page.with_user(self.alex).create({"name": "Old", "slug": "old"})
        Line = self.env["bf.photo.page.line"].sudo()
        tied = Line.create({"page_id": page.id, "nc_path": f"{PEX}/PXL_5.jpg", "contribution_id": photo.id})
        hand = Line.create({"page_id": page.id, "nc_path": f"{EV}/IMG_1__Pine-Hill.jpg"})
        bare = Line.create({"page_id": page.id, "nc_path": f"{EV}/IMG_2.jpg"})
        # as before 18.0.12.0.0: nothing filled, Nextcloud's instant
        self.env.cr.execute("UPDATE bf_photo_page_line SET place = NULL, map_lat = 0, map_lon = 0, "
                            "taken_at = '2026-12-01 15:00:00' WHERE page_id = %s", [page.id])
        Line.invalidate_model()
        path = pathlib.Path(__file__).parent.parent / "migrations/18.0.12.0.0/post-migrate.py"
        spec = importlib.util.spec_from_file_location("bf_photos_mig_12", path)
        mig = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mig)
        mig.migrate(self.env.cr, "18.0.11.1.1")
        Line.invalidate_model()
        self.assertEqual((tied.place, tied.map_lat, tied.map_lon, tied.taken_at),
                         ("Riverbend", -39.49, 176.91, naive(2026, 12, 1, 2, 0, 0)))
        self.assertEqual(hand.place, "Pine Hill")
        self.assertEqual((bare.place, bare.taken_at), (False, naive(2026, 12, 1, 15, 0, 0)), "untouched")

    def test_published_page_gets_only_the_places_it_already_shows(self):
        page = self.Page.with_user(self.alex).create({"name": "Live", "slug": "live", "published": True})
        Line = self.env["bf.photo.page.line"].sudo()
        shown = Line.create({"page_id": page.id, "nc_path": f"{EV}/IMG_1__Pine-Hill.jpg", "caption": "Pine Hill"})
        hidden = Line.create({"page_id": page.id, "nc_path": f"{EV}/IMG_2__Lakeside.jpg"})
        self.env.cr.execute("UPDATE bf_photo_page_line SET place = NULL WHERE page_id = %s", [page.id])
        Line.invalidate_model()
        path = pathlib.Path(__file__).parent.parent / "migrations/18.0.12.0.0/post-migrate.py"
        spec = importlib.util.spec_from_file_location("bf_photos_mig_12b", path)
        mig = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mig)
        mig.migrate(self.env.cr, "18.0.11.1.1")
        Line.invalidate_model()
        self.assertEqual(shown.place, "Pine Hill", "already shown as its caption")
        self.assertFalse(hidden.place, "nothing new on a published page without its author")


@tagged("post_install", "-at_install")
class TestPageHttpLot12(HttpCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        _setup(cls.env)
        cls.env["ir.config_parameter"].sudo().set_param("bf_photos.pages_host", "127.0.0.1")
        alex = new_test_user(cls.env, login="alex_http12", groups="base.group_user,bf_photos.group_photo_pages",
                             tz="Pacific/Auckland")
        cls.page = cls.env["bf.photo.page"].with_user(alex).create({
            "name": "Trip", "slug": "trip12", "published": True, "group_by": "month", "sort_order": "desc",
            "show_map": False,  # turned off by its author (on by default since 18.0.15.0.0)
            "line_ids": [(0, 0, {"nc_path": f"{EV}/a__Pine-Hill.jpg"}), (0, 0, {"nc_path": f"{EV}/b.jpg"})]})
        a, b = cls.page.line_ids
        a.sudo().write({"nc_fileid": "1", "ratio": 1.5, "taken_at": naive(2026, 12, 14, 1, 0, 0),
                        "map_lat": -41.2923456, "map_lon": 174.7787654})
        b.sudo().write({"nc_fileid": "2", "ratio": 1.5, "taken_at": naive(2026, 11, 2, 1, 0, 0)})
        cls.token = cls.page.sudo().access_token

    def test_controls_show_the_authors_default(self):
        r = self.url_open(f"/photos/s/{self.token}")
        self.assertEqual(r.status_code, 200)
        self.assertRegex(r.text, r'<option value="month" selected="[^"]+">')
        self.assertRegex(r.text, r'<option value="desc" selected="[^"]+">')
        self.assertNotRegex(r.text, r'<option value="(day|year|place|asc)" selected')
        self.assertIn('data-kplace="Pine Hill"', r.text)
        self.assertLess(r.text.index("December 2026"), r.text.index("November 2026"), "newest first")
        self.assertNotIn('id="mapbtn"', r.text, "no map unless the author turns it on")
        self.assertNotIn("41.29", r.text, "nor any position")
        self.assertRegex(r.text, r'data-t="[01]"')
        self.assertNotRegex(r.text, r'data-t="\d{4,}"', "the order of the photos, never their hour")

    def test_map_carries_rounded_positions_only(self):
        self.page.sudo().show_map = True
        r = self.url_open(f"/photos/s/{self.token}")
        self.assertIn('id="mapbtn"', r.text)
        self.assertIn('data-lat="-41.29"', r.text)
        self.assertIn('data-lon="174.78"', r.text)
        for exact in ("41.2923", "174.7787", "41.292", "174.778"):
            self.assertNotIn(exact, r.text)
        self.assertNotIn("/Photos/Events", r.text)
