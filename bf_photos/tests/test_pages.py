import base64
import io
from datetime import datetime
from unittest.mock import patch

from PIL import Image
from psycopg2 import IntegrityError

from odoo import fields
from odoo.exceptions import AccessError, UserError, ValidationError
from odoo.tests import HttpCase, TransactionCase, new_test_user, tagged
from odoo.tools import mute_logger

from ..models import bf_photo_page as page_mod
from ..models.bf_photo_page import DEFAULT_ROOTS, PHOTO_EXT, clean_path

EV = "/Photos/Events/2026/Trip"
RAW = "/Photos/RAW/2026/Trip"


class FakeResponse:
    def __init__(self, status=200, content=b"", ctype="image/jpeg", json_data=None):
        self.status_code = status
        self.content = content
        self.headers = {"Content-Type": ctype}
        self._json = json_data

    def json(self):
        if self._json is None:
            raise ValueError("no json")
        return self._json

    # as requests gives it with stream=True (18.0.13.2.0 reads an original that way)
    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def iter_content(self, size):
        for i in range(0, len(self.content), size):
            yield self.content[i:i + size]


def naive(*args):
    """A UTC instant as Odoo keeps it: without a time zone."""
    return datetime(*args)  # noqa: DTZ001


def png(width, height):
    buf = io.BytesIO()
    Image.new("RGB", (width, height), (10, 120, 200)).save(buf, "PNG")
    return buf.getvalue()


def fake_propfind(size=(3000, 4000), epoch=1796764869, fileid="777"):
    size_xml = (f"<nc:metadata-photos-size><width>{size[0]}</width><height>{size[1]}</height>"
                "</nc:metadata-photos-size>") if size else ""
    body = ('<?xml version="1.0"?><d:multistatus xmlns:d="DAV:" xmlns:oc="http://owncloud.org/ns" '
            'xmlns:nc="http://nextcloud.org/ns"><d:response><d:href>/x</d:href><d:propstat><d:prop>'
            f"<oc:fileid>{fileid}</oc:fileid>{size_xml}"
            f"<nc:metadata-photos-original_date_time>{epoch}</nc:metadata-photos-original_date_time>"
            "</d:prop></d:propstat></d:response></d:multistatus>").encode()

    def fake(method, url, **kw):
        assert method == "PROPFIND"
        return FakeResponse(status=207, content=body, ctype="application/xml")

    return fake


# 18.0.15.0.0: the folders a test expects are the module's defaults, whatever the base it runs on
# says (a base in use carries its own folders, which the tests must not depend on)
PATH_PARAMS = ("bf_photos.nc_path_map", "bf_photos.page_roots", "bf_photos.raw_root", "bf_photos.copy_root")


def _neutral_paths(env):
    icp = env["ir.config_parameter"].sudo()
    for key in PATH_PARAMS:
        icp.set_param(key, False)


def _setup(env):
    _neutral_paths(env)
    icp = env["ir.config_parameter"].sudo()
    icp.set_param("bf_photos.nextcloud_url", "https://nc.example.test")
    icp.set_param("bf_photos.nc_user", "household")
    icp.set_param("bf_photos.nc_app_password", "app-password")


@tagged("post_install", "-at_install")
class TestPages(TransactionCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        _setup(cls.env)
        cls.alex = new_test_user(cls.env, login="alex_pages", groups="base.group_user,bf_photos.group_photo_pages")
        cls.sam = new_test_user(cls.env, login="sam_pages", groups="base.group_user,bf_photos.group_photo_pages")
        cls.emp = new_test_user(cls.env, login="emp_pages", groups="base.group_user")
        cls.Page = cls.env["bf.photo.page"]

    def _page(self, user=None, **vals):
        vals.setdefault("name", "Trip")
        vals.setdefault("slug", "trip")
        return self.Page.with_user(user or self.alex).create(vals)

    # --- paths ------------------------------------------------------------

    def test_clean_path(self):
        roots = DEFAULT_ROOTS.splitlines()
        self.assertEqual(clean_path(f"{EV}/a.jpg", roots, PHOTO_EXT), f"{EV}/a.jpg")
        self.assertEqual(clean_path("/Documents/Pexels/b/c.JPG", roots, PHOTO_EXT), "/Documents/Pexels/b/c.JPG")
        for bad in (f"{EV}/../../../Documents/secret.jpg", f"{EV}//a.jpg", f"{EV}/./a.jpg",
                    "/Documents/Pexels2/a.jpg", "/Documents/Contracts/a.jpg", f"{EV}/a.pdf",
                    f"{EV}/a.jpg/", "/Documents/Pexels", "", f"{EV}/a\n.jpg", f"{EV}\\a.jpg"):
            self.assertFalse(clean_path(bad, roots, PHOTO_EXT), bad)

    def test_line_refuses_files_outside_the_roots(self):
        page = self._page()
        Line = self.env["bf.photo.page.line"].with_user(self.alex)
        Line.create({"page_id": page.id, "nc_path": f"{EV}/a.jpg"})
        for bad in ("/Documents/Contracts/lease.pdf", "/Documents/Contracts/scan.jpg", f"{EV}/clip.mp4"):
            with self.assertRaises(ValidationError), self.env.cr.savepoint():
                Line.create({"page_id": page.id, "nc_path": bad})
        with self.assertRaises(ValidationError), self.env.cr.savepoint():
            Line.create({"page_id": page.id, "nc_path": f"{EV}/b.jpg", "raw_path": f"{EV}/b.dng"})
        Line.create({"page_id": page.id, "nc_path": f"{EV}/b.jpg", "raw_path": f"{RAW}/b.dng"})

    # --- access -----------------------------------------------------------

    def test_pages_need_their_group(self):
        with self.assertRaises(AccessError):
            self.Page.with_user(self.emp).create({"name": "x", "slug": "x"})
        page = self._page()
        with self.assertRaises(AccessError):
            page.with_user(self.emp).read(["name"])
        self.assertFalse(self.env.ref("bf_photos.menu_pages").with_user(self.emp)._filter_visible_menus())

    def test_pages_are_private_to_their_author(self):
        page = self._page(user_id=self.sam.id)
        self.assertEqual(page.user_id, self.alex, "author forced")
        page.line_ids = [(0, 0, {"nc_path": f"{EV}/a.jpg"})]
        self.assertFalse(self.Page.with_user(self.sam).search([("id", "=", page.id)]))
        self.assertFalse(self.env["bf.photo.page.line"].with_user(self.sam).search([("page_id", "=", page.id)]))
        with self.assertRaises(AccessError):
            page.with_user(self.alex).write({"user_id": self.sam.id})

    def test_secret_link(self):
        page = self._page()
        token = page.sudo().access_token
        self.assertGreaterEqual(len(token), 30)
        with self.assertRaises(AccessError):
            page.with_user(self.alex).write({"access_token": "chosen"})
        page.with_user(self.alex).action_new_link()
        self.assertNotEqual(page.sudo().access_token, token)
        other = self._page(name="Other", slug="other")
        self.assertNotEqual(other.sudo().access_token, page.sudo().access_token)

    def test_slug(self):
        self._page()
        for bad in ("Trip", "trip page", "trip--x", "-trip", "trip/x", "x" * 81):
            with self.assertRaises(ValidationError), self.env.cr.savepoint():
                self._page(slug=bad, name=bad)
        with self.assertRaises(IntegrityError), mute_logger("odoo.sql_db"), self.env.cr.savepoint():
            self._page(user=self.sam)

    def test_public_waits_for_the_assessment(self):
        page = self._page(visibility="public")
        with self.assertRaises(ValidationError), self.env.cr.savepoint():
            page.published = True
        page.visibility = "private"
        page.published = True  # a private link may go out before the assessment
        self.env["ir.config_parameter"].sudo().set_param("bf_photos.public_pages_allowed", "1")
        page.visibility = "public"
        self.assertTrue(page.published)

    def test_contribution_of_someone_else_refused(self):
        theirs = self.env["bf.photo.contribution"].with_user(self.sam).create(
            {"filename": "s.jpg", "platform": "pexels", "nc_path": "/Documents/Pexels/s.jpg"})
        page = self._page()
        with self.assertRaises(ValidationError):
            self.env["bf.photo.page.line"].with_user(self.alex).create(
                {"page_id": page.id, "nc_path": "/Documents/Pexels/s.jpg", "contribution_id": theirs.id})

    def test_add_contributions(self):
        C = self.env["bf.photo.contribution"].with_user(self.alex)
        sent = C.create({"filename": "a.jpg", "platform": "pexels", "state": "submitted",
                         "nc_path": "/Documents/Pexels/L/a.jpg", "alt_text": "A tui",
                         "public_url": "https://www.pexels.com/photo/1/"})
        C.create({"filename": "b.jpg", "platform": "pexels", "state": "prepared", "nc_path": "/Documents/Pexels/L/b.jpg"})
        C.create({"filename": "c.jpg", "platform": "flickr", "state": "submitted", "nc_path": "/Documents/Pexels/L/c.jpg"})
        C.create({"filename": "d.jpg", "platform": "pexels", "state": "published", "nc_path": "/Documents/Private/d.jpg"})
        self.env["bf.photo.contribution"].with_user(self.sam).create(
            {"filename": "e.jpg", "platform": "pexels", "state": "submitted", "nc_path": "/Documents/Pexels/L/e.jpg"})
        page = self._page()
        wiz = self.env["bf.photo.page.add"].with_user(self.alex).create({"page_id": page.id, "platform": "pexels"})
        with patch.object(page_mod.requests, "request", fake_propfind()):
            wiz.action_add()
        self.assertEqual(page.line_ids.nc_fileid, "777", "looked up in Nextcloud when added")
        self.assertEqual(page.line_ids.contribution_id, sent)
        self.assertEqual(page.line_ids.alt_text, "A tui")
        self.assertEqual(page.line_ids.public_url, "https://www.pexels.com/photo/1/")
        wiz2 = self.env["bf.photo.page.add"].with_user(self.alex).create({"page_id": page.id, "platform": "pexels"})
        with patch.object(page_mod.requests, "request", fake_propfind()):
            wiz2.action_add()
        self.assertEqual(len(page.line_ids), 1, "never twice")

    def test_raw_link(self):
        page = self._page()
        line = self.env["bf.photo.page.line"].with_user(self.alex).create(
            {"page_id": page.id, "nc_path": f"{EV}/a.jpg", "raw_path": f"{RAW}/a.dng"})
        sent = {}

        def fake_post(url, **kw):
            sent.update(kw["data"], url=url)
            return FakeResponse(json_data={"ocs": {"data": {"token": "AbC123"}}})

        with patch.object(page_mod.requests, "post", fake_post):
            line.action_create_raw_link()
        self.assertEqual(line.raw_url, "https://nc.example.test/s/AbC123/download")
        self.assertEqual((sent["path"], sent["shareType"], sent["permissions"]), (f"{RAW}/a.dng", 3, 1))
        line.raw_path = f"{RAW}/b.dng"
        self.assertFalse(line.raw_url, "another RAW, another link")

        def bad_post(url, **kw):
            return FakeResponse(json_data={"ocs": {"data": {"token": "../x"}}})

        line.raw_path = f"{RAW}/c.dng"
        with patch.object(page_mod.requests, "post", bad_post), self.assertRaises(UserError):
            line.action_create_raw_link()
        self.assertFalse(line.raw_url)


@tagged("post_install", "-at_install")
class TestShapes(TransactionCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        _setup(cls.env)
        cls.alex = new_test_user(cls.env, login="alex_shapes", groups="base.group_user,bf_photos.group_photo_pages")

    def test_thumb_ratio(self):
        C = self.env["bf.photo.contribution"].with_user(self.alex)
        wide = C.create({"filename": "w.jpg", "platform": "pexels", "state": "to_consider",
                         "thumbnail": base64.b64encode(png(200, 100))})
        tall = C.create({"filename": "t.jpg", "platform": "pexels", "state": "to_consider",
                         "thumbnail": base64.b64encode(png(90, 120))})
        bare = C.create({"filename": "b.jpg", "platform": "pexels", "state": "to_consider"})
        self.assertAlmostEqual(wide.thumb_ratio, 2.0, places=3)
        self.assertAlmostEqual(tall.thumb_ratio, 0.75, places=3)
        self.assertFalse(bare.thumb_ratio)

    def test_meta_of_a_jpeg(self):
        page = self.env["bf.photo.page"].with_user(self.alex).create({"name": "P", "slug": "p"})
        line = self.env["bf.photo.page.line"].with_user(self.alex).create({"page_id": page.id, "nc_path": f"{EV}/a.jpg"})
        with patch.object(page_mod.requests, "request", fake_propfind()):
            line._ensure_meta()
        self.assertEqual(line.nc_fileid, "777")
        self.assertAlmostEqual(line.ratio, 0.75, places=3)
        self.assertEqual(line.taken_at, naive(2026, 12, 8, 21, 21, 9), "UTC, as Nextcloud keeps it")
        line.nc_path = f"{EV}/b.jpg"
        self.assertFalse(line.nc_fileid or line.ratio or line.taken_at, "another file, looked up again")

    def test_meta_of_a_heic_measures_its_preview(self):
        page = self.env["bf.photo.page"].with_user(self.alex).create({"name": "P", "slug": "p"})
        line = self.env["bf.photo.page.line"].with_user(self.alex).create({"page_id": page.id, "nc_path": f"{EV}/a.heic"})

        def fake_get(url, **kw):
            self.assertEqual(kw["params"]["fileId"], "777")
            return FakeResponse(content=png(400, 300), ctype="image/png")

        with patch.object(page_mod.requests, "request", fake_propfind(size=None)), \
                patch.object(page_mod.requests, "get", fake_get):
            line._ensure_meta()
        self.assertAlmostEqual(line.ratio, 4 / 3, places=3)

    def test_service_account_paths(self):
        icp = self.env["ir.config_parameter"].sudo()
        icp.set_param("bf_photos.nc_path_map", "/Photos/Events = /Events\n"
                      "/Photos = /Everything\n/Photos/RAW=/RAW\nbroken line")
        Page = self.env["bf.photo.page"]
        self.assertEqual(Page._nc_path(f"{EV}/a.jpg"), "/Events/2026/Trip/a.jpg", "longest prefix wins")
        self.assertEqual(Page._nc_path(f"{RAW}/a.dng"), "/RAW/2026/Trip/a.dng")
        self.assertFalse(Page._nc_path("/Documents/Pexels/a.jpg"), "not shared with the service account")
        self.assertEqual(Page._nc_path("/Photos/EventsX/a.jpg"), "/Everything/EventsX/a.jpg",
                         "a prefix matches whole folders only")
        page = Page.with_user(self.alex).create({"name": "P", "slug": "p"})
        line = self.env["bf.photo.page.line"].with_user(self.alex).create(
            {"page_id": page.id, "nc_path": "/Documents/Pexels/L/a.jpg", "raw_path": f"{RAW}/a.dng"})
        seen = []

        def spy(method, url, **kw):
            seen.append(url)
            return fake_propfind()(method, url, **kw)

        with patch.object(page_mod.requests, "request", spy):
            line._ensure_meta()
        self.assertFalse(seen, "an unshared path is never asked for")
        line.nc_path = f"{EV}/a.jpg"
        with patch.object(page_mod.requests, "request", spy):
            line._ensure_meta()
        self.assertTrue(seen[-1].endswith("/remote.php/dav/files/household/Events/2026/Trip/a.jpg"), seen)
        sent = {}

        def fake_post(url, **kw):
            sent.update(kw["data"])
            return FakeResponse(json_data={"ocs": {"data": {"token": "Tok1"}}})

        with patch.object(page_mod.requests, "post", fake_post):
            line.action_create_raw_link()
        self.assertEqual(sent["path"], "/RAW/2026/Trip/a.dng")
        line.raw_path = "/Photos/RAW/x/b.dng"
        icp.set_param("bf_photos.nc_path_map", "/Photos/Events = /Events")
        with patch.object(page_mod.requests, "post", fake_post), self.assertRaises(UserError):
            line.action_create_raw_link()

    def test_meta_unreachable_is_not_fatal(self):
        page = self.env["bf.photo.page"].with_user(self.alex).create({"name": "P", "slug": "p"})
        line = self.env["bf.photo.page.line"].with_user(self.alex).create({"page_id": page.id, "nc_path": f"{EV}/a.jpg"})

        def down(method, url, **kw):
            raise page_mod.requests.ConnectionError("down")

        with patch.object(page_mod.requests, "request", down):
            line._ensure_meta()
        self.assertFalse(line.nc_fileid)


@tagged("post_install", "-at_install")
class TestPagesHttp(HttpCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        _setup(cls.env)
        cls.env["ir.config_parameter"].sudo().set_param("bf_photos.pages_host", "127.0.0.1")
        alex = new_test_user(cls.env, login="alex_http", groups="base.group_user,bf_photos.group_photo_pages")
        Page = cls.env["bf.photo.page"].with_user(alex)
        cls.page = Page.create({"name": "Trip <b>", "slug": "trip", "published": True,
                                "line_ids": [(0, 0, {"nc_path": f"{EV}/a.jpg", "alt_text": "A tui",
                                                     "public_url": "https://www.pexels.com/photo/1/"})]})
        cls.other = Page.create({"name": "Other", "slug": "other", "published": True,
                                 "line_ids": [(0, 0, {"nc_path": f"{EV}/z.jpg"})]})
        cls.token = cls.page.sudo().access_token
        cls.line = cls.page.line_ids
        cls.line.sudo().write({"nc_fileid": "4242", "ratio": 0.75, "taken_at": naive(2026, 12, 8, 21, 21, 9)})
        cls.other.line_ids.sudo().write({"nc_fileid": "4343", "ratio": 1.5})
        alex.tz = "Pacific/Auckland"
        cls.alex = alex

    def _fake_get(self, ctype="image/jpeg"):
        calls = []

        def fake(url, **kw):
            calls.append((url, kw.get("params")))
            return FakeResponse(content=b"\xff\xd8preview", ctype=ctype)

        return fake, calls

    def test_private_page(self):
        r = self.url_open(f"/photos/s/{self.token}")
        self.assertEqual(r.status_code, 200)
        self.assertIn("noindex", r.headers.get("X-Robots-Tag", ""))
        self.assertEqual(r.headers.get("Referrer-Policy"), "no-referrer")
        self.assertIn("Trip &lt;b&gt;", r.text, "escaped")
        # 18.0.13.1.0: the row shows the page's own reduced copy
        self.assertIn(f"/photos/r/{self.line.id}/t/0/s/{self.token}", r.text)
        self.assertIn("https://www.pexels.com/photo/1/", r.text)
        self.assertNotIn("nc.example.test", r.text, "the visitor never sees Nextcloud")
        self.assertNotIn("/Photos/Events", r.text, "nor where the photos live")
        for bad in ("/photos/s/wrong", "/photos/trip", f"/photos/s/{self.token}x"):
            self.assertEqual(self.url_open(bad).status_code, 404, bad)

    def test_unpublished_or_other_host(self):
        self.page.sudo().published = False
        self.assertEqual(self.url_open(f"/photos/s/{self.token}").status_code, 404)
        self.page.sudo().published = True
        self.env["ir.config_parameter"].sudo().set_param("bf_photos.pages_host", "photos.example.test")
        self.assertEqual(self.url_open(f"/photos/s/{self.token}").status_code, 404)

    def test_image_relay(self):
        fake, calls = self._fake_get()
        with patch.object(page_mod.requests, "get", fake):
            r = self.url_open(f"/photos/i/{self.line.id}/512/s/{self.token}")
            self.assertEqual(r.status_code, 200)
            self.assertEqual(r.content, b"\xff\xd8preview")
            self.assertEqual(r.headers["Content-Type"], "image/jpeg")
            self.assertEqual(calls[-1][1]["fileId"], "4242")
            self.assertTrue(calls[-1][0].endswith("/index.php/core/preview"))
            n = len(calls)
            # a line of another page, opened with this page's key
            other_line = self.other.line_ids
            self.assertEqual(self.url_open(f"/photos/i/{other_line.id}/512/s/{self.token}").status_code, 404)
            # sizes and kinds outside the list, wrong key, public kind on a private page
            for bad in (f"/photos/i/{self.line.id}/4000/s/{self.token}", f"/photos/i/{self.line.id}/512/x/{self.token}",
                        f"/photos/i/{self.line.id}/512/s/wrong", f"/photos/i/{self.line.id}/512/p/trip"):
                self.assertEqual(self.url_open(bad).status_code, 404, bad)
            self.assertEqual(len(calls), n, "nothing asked of Nextcloud for a refused request")

    def test_relay_refuses_what_is_not_an_image(self):
        fake, _calls = self._fake_get(ctype="application/pdf")
        with patch.object(page_mod.requests, "get", fake):
            self.assertEqual(self.url_open(f"/photos/i/{self.line.id}/512/s/{self.token}").status_code, 404)

    def test_public_page_closes_when_the_assessment_is_withdrawn(self):
        icp = self.env["ir.config_parameter"].sudo()
        icp.set_param("bf_photos.public_pages_allowed", "1")
        self.page.sudo().write({"visibility": "public"})
        r = self.url_open("/photos/trip")
        self.assertEqual(r.status_code, 200)
        self.assertNotIn("noindex", r.headers.get("X-Robots-Tag", ""))
        self.assertEqual(self.url_open(f"/photos/s/{self.token}").status_code, 404, "no longer by token")
        icp.set_param("bf_photos.public_pages_allowed", False)
        self.assertEqual(self.url_open("/photos/trip").status_code, 404)

    def test_sections_by_day_in_the_authors_time_zone(self):
        Line = self.env["bf.photo.page.line"].sudo()
        Line.create({"page_id": self.page.id, "nc_path": f"{EV}/b.jpg", "nc_fileid": "1", "ratio": 1.5,
                     "taken_at": naive(2026, 12, 6, 23, 27, 13)})  # 7 December in Auckland
        Line.create({"page_id": self.page.id, "nc_path": f"{EV}/DSC0001.jpg", "nc_fileid": "2", "ratio": 1.5})
        r = self.url_open(f"/photos/s/{self.token}")
        self.assertEqual(r.status_code, 200)
        text = r.text
        i7, i9, nodate = text.index('data-key="2026-12-07"'), text.index('data-key="2026-12-09"'), text.index("No date")
        self.assertLess(i7, i9, "oldest day first")
        self.assertLess(i9, nodate, "undated last")
        self.assertIn('data-ratio="0.75"', text)

    def test_viewer_preview_route(self):
        C = self.env["bf.photo.contribution"]
        mine = C.with_user(self.alex).create({"filename": "m.jpg", "platform": "pexels", "state": "to_consider",
                                             "source_path": f"{EV}/m.jpg"})
        odd = C.with_user(self.alex).create({"filename": "o.jpg", "platform": "pexels", "state": "to_consider",
                                            "source_path": "/Documents/Contracts/o.jpg"})
        emp = new_test_user(self.env, login="emp_viewer", password="emp_viewer_pw", groups="base.group_user")
        theirs = C.with_user(emp).create({"filename": "t.jpg", "platform": "pexels", "state": "to_consider",
                                         "source_path": f"{EV}/t.jpg"})
        self.alex.password = "alex_viewer_pw"
        fake, calls = self._fake_get()
        with patch.object(page_mod.requests, "request", fake_propfind()), patch.object(page_mod.requests, "get", fake):
            self.authenticate("alex_http", "alex_viewer_pw")
            r = self.url_open(f"/bf_photos/preview/{mine.id}")
            self.assertEqual(r.status_code, 200)
            self.assertEqual(r.content, b"\xff\xd8preview")
            self.assertEqual(calls[-1][1]["x"], 2048)
            n = len(calls)
            self.assertEqual(self.url_open(f"/bf_photos/preview/{odd.id}").status_code, 404, "outside the roots")
            self.assertEqual(self.url_open(f"/bf_photos/preview/{theirs.id}").status_code, 404, "someone else's")
            self.authenticate("emp_viewer", "emp_viewer_pw")
            self.assertEqual(self.url_open(f"/bf_photos/preview/{theirs.id}").status_code, 404, "not in the group")
            self.assertEqual(len(calls), n, "nothing asked of Nextcloud for a refused request")


    def test_viewer_shows_the_retouched_version_once_ready(self):
        C = self.env["bf.photo.contribution"]
        kept = C.with_user(self.alex).create({
            "filename": "k.heic", "platform": "pexels", "state": "kept", "source_path": f"{EV}/k.heic",
            "nc_path": "/Documents/Pexels/(Next for consideration)/Edited for Pexels/k.jpg"})
        ready = C.with_user(self.alex).create({
            "filename": "r.heic", "platform": "pexels", "state": "prepared", "source_path": f"{EV}/r.heic",
            "nc_path": "/Documents/Pexels/(Next for consideration)/Edited for Pexels/r.jpg"})
        self.alex.password = "alex_viewer_pw"
        urls = []
        inner = fake_propfind()

        def spy(method, url, **kw):
            urls.append(url)
            return inner(method, url, **kw)
        fake, calls = self._fake_get()
        with patch.object(page_mod.requests, "request", spy), patch.object(page_mod.requests, "get", fake):
            self.authenticate("alex_http", "alex_viewer_pw")
            self.assertEqual(self.url_open(f"/bf_photos/preview/{kept.id}").status_code, 200)
            self.assertEqual(self.url_open(f"/bf_photos/preview/{ready.id}").status_code, 200)
        self.assertTrue(urls[0].endswith("/k.heic"), "kept: the original, the retouch is not done")
        self.assertTrue(urls[1].endswith("/Edited%20for%20Pexels/r.jpg"), "ready: what will be sent")

@tagged("post_install", "-at_install")
class TestPexelsBatch(TransactionCase):
    """Kept photos copied to a dated Pexels folder by the service account, then marked as sent."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        _setup(cls.env)
        cls.env["ir.config_parameter"].sudo().set_param(
            "bf_photos.nc_path_map",
            "/Photos/Events = /Events\n/Documents/Pexels = /Pexels")
        cls.alex = new_test_user(cls.env, login="alex_batch",
                                 groups="base.group_user,bf_photos.group_photo_pages")
        cls.sam = new_test_user(cls.env, login="sam_batch", groups="base.group_user")
        cls.C = cls.env["bf.photo.contribution"]

    def _rec(self, name, state="prepared", user=None, path=None):
        return self.C.with_user(user or self.alex).create({
            "filename": name, "platform": "pexels", "state": state,
            "source_path": path or f"{EV}/{name}"})

    def _spy(self, codes=None):
        calls = []

        def fake(method, url, **kw):
            calls.append((method, url, kw.get("headers", {}), kw.get("data")))
            status = (codes or {}).get(method, 201)
            if callable(status):
                status = status(url)
            return FakeResponse(status=status)
        return calls, fake

    def test_prepare_copies_kept_photos_into_dated_folder(self):
        a, b = self._rec("a b.jpg"), self._rec("c.heic")
        cand = self._rec("d.jpg", state="to_consider")
        recs = (a | b | cand).with_user(self.alex)
        batch = f"{recs[0]._upload_batch_name()}"
        self.assertTrue(batch.endswith(" - UPLOADED"))
        calls, fake = self._spy({"MKCOL": 405})  # the folder is already there: fine
        with patch.object(page_mod.requests, "request", fake):
            action = recs.action_prepare_batch()
        self.assertEqual(action["tag"], "display_notification")
        dav = "https://nc.example.test/remote.php/dav/files/household"
        folder = "/Pexels/" + batch.replace(" ", "%20")
        self.assertEqual(calls[0][:2], ("MKCOL", dav + folder))
        copies = [c for c in calls if c[0] == "COPY"]
        self.assertEqual(len(copies), 2, "the candidate is not part of the batch")
        self.assertEqual(copies[0][1], dav + "/Events/2026/Trip/a%20b.jpg")
        self.assertEqual(copies[0][2]["Destination"], dav + folder + "/a%20b.jpg")
        self.assertEqual(copies[0][2]["Overwrite"], "F")
        self.assertEqual(a.nc_path, f"/Documents/Pexels/{batch}/a b.jpg")
        self.assertEqual((a | b).mapped("batch"), [batch, batch])
        self.assertFalse(cand.nc_path)
        self.assertEqual(a.state, "prepared", "preparing does not mean sent")
        puts = [c for c in calls if c[0] == "PUT"]
        self.assertEqual(len(puts), 1)
        self.assertEqual(puts[0][1], dav + folder + "/_alt-text-and-keywords.csv")
        self.assertEqual(puts[0][2]["If-None-Match"], "*", "never overwrites")
        self.assertEqual(action["params"]["type"], "success")

    def test_prepare_writes_the_batch_csv(self):
        a = self._rec("PXL_1.heic")
        a.write({"nc_path": "/Documents/Pexels/(Next for consideration)/Edited for Pexels/PXL_1.jpg",
                 "alt_text": 'A tui, "singing"', "keywords": "tui, bird, Lakeside, New Zealand",
                 "location": "Lakeside", "taken_at": "2026-12-10 01:00:00"})
        b = self._rec("b.jpg")
        b.taken_at = "2026-12-10 02:00:00"
        calls, fake = self._spy()
        with patch.object(page_mod.requests, "request", fake):
            (a | b).with_user(self.alex).action_prepare_batch()
        body = [c for c in calls if c[0] == "PUT"][0][3].decode("utf-8-sig")
        import csv as csvmod
        import io as iomod
        rows = list(csvmod.reader(iomod.StringIO(body)))
        self.assertEqual(rows[0], ["File", "Location", "Alt text", "Keywords"])
        self.assertEqual(rows[1], ["PXL_1.jpg", "Lakeside", 'A tui, "singing"', "tui, bird, Lakeside, New Zealand"])
        self.assertEqual(rows[2], ["b.jpg", "", "", ""])
        # the import reads it back
        wiz = self.env["bf.photo.contribution.import"].with_user(self.alex).create({
            "platform": "pexels", "csv_file": base64.b64encode(body.encode())})
        wiz.action_import()

    def test_second_batch_the_same_day_gets_its_own_csv(self):
        a = self._rec("a.jpg")
        calls, fake = self._spy({"PUT": lambda url: 412 if url.endswith("/_alt-text-and-keywords.csv") else 201})
        with patch.object(page_mod.requests, "request", fake):
            action = a.with_user(self.alex).action_prepare_batch()
        puts = [c[1] for c in calls if c[0] == "PUT"]
        self.assertEqual(len(puts), 2)
        self.assertRegex(puts[1], r"_alt-text-and-keywords%20\d\d-\d\d-\d\d\.csv$")
        self.assertIn("_alt-text-and-keywords ", action["params"]["message"])

    def test_csv_refused_still_keeps_the_copies(self):
        a = self._rec("a.jpg")
        calls, fake = self._spy({"PUT": 403})
        with patch.object(page_mod.requests, "request", fake):
            action = a.with_user(self.alex).action_prepare_batch()
        self.assertEqual(action["params"]["type"], "warning")
        self.assertTrue(a.nc_path)

    def test_prepare_copies_the_retouched_version(self):
        a = self._rec("PXL_1.heic")
        a.nc_path = "/Documents/Pexels/(Next for consideration)/Edited for Pexels/PXL_1.jpg"
        kept = self._rec("k.jpg", state="kept")
        calls, fake = self._spy()
        with patch.object(page_mod.requests, "request", fake):
            (a | kept).with_user(self.alex).action_prepare_batch()
        copies = [c for c in calls if c[0] == "COPY"]
        self.assertEqual(len(copies), 1, "a kept photo waits for its retouch")
        self.assertTrue(copies[0][1].endswith("/Pexels/%28Next%20for%20consideration%29/Edited%20for%20Pexels/PXL_1.jpg"))
        self.assertTrue(copies[0][2]["Destination"].endswith("%20-%20UPLOADED/PXL_1.jpg"))
        self.assertTrue(a.nc_path.endswith(" - UPLOADED/PXL_1.jpg"))
        self.assertFalse(kept.nc_path)

    def test_prepare_again_is_harmless(self):
        a = self._rec("a.jpg")
        calls, fake = self._spy({"COPY": 412})
        with patch.object(page_mod.requests, "request", fake):
            a.with_user(self.alex).action_prepare_batch()
        self.assertTrue(a.nc_path)

    def test_refused_copy_stops_and_names_the_file(self):
        a = self._rec("a.jpg")
        calls, fake = self._spy({"COPY": 403})
        with patch.object(page_mod.requests, "request", fake), self.assertRaises(UserError) as e:
            a.with_user(self.alex).action_prepare_batch()
        self.assertIn("a.jpg", str(e.exception))
        self.assertFalse(a.nc_path)

    def test_prepare_needs_the_photo_pages_group(self):
        a = self._rec("a.jpg", user=self.sam)
        calls, fake = self._spy()
        with patch.object(page_mod.requests, "request", fake), self.assertRaises(AccessError):
            a.with_user(self.sam).action_prepare_batch()
        self.assertFalse(calls)

    def test_prepare_refuses_a_path_outside_the_library(self):
        a = self._rec("a.jpg", path="/Private/a.jpg")
        b = self._rec("b.jpg", path=f"{EV}/../../../Private/b.jpg")
        for rec in (a, b):
            calls, fake = self._spy()
            with patch.object(page_mod.requests, "request", fake), self.assertRaises(UserError):
                rec.with_user(self.alex).action_prepare_batch()
            self.assertFalse(calls, "nothing is asked of Nextcloud")

    def test_prepare_needs_kept_photos(self):
        cand = self._rec("a.jpg", state="to_consider")
        with self.assertRaises(UserError):
            cand.with_user(self.alex).action_prepare_batch()

    def test_mark_submitted(self):
        a, cand = self._rec("a.jpg"), self._rec("b.jpg", state="to_consider")
        (a | cand).with_user(self.alex).action_mark_submitted()
        self.assertEqual(a.state, "submitted")
        self.assertEqual(a.date_submitted, fields.Date.context_today(a.with_user(self.alex)))
        self.assertTrue(a.batch.endswith(" - UPLOADED"))
        self.assertEqual(cand.state, "to_consider")
        self.assertIn("a.jpg", self.C.with_user(self.alex).gone_filenames(), "its RAW is now kept")
        with self.assertRaises(UserError):
            cand.with_user(self.alex).action_mark_submitted()

    def test_actions_in_the_list(self):
        prep = self.env.ref("bf_photos.action_server_prepare_batch")
        mark = self.env.ref("bf_photos.action_server_mark_submitted")
        for act in (prep, mark):
            self.assertEqual(act.binding_model_id.model, "bf.photo.contribution")
            self.assertEqual(act.binding_view_types, "list")
        self.assertEqual(prep.groups_id, self.env.ref("bf_photos.group_photo_pages"))


@tagged("post_install", "-at_install")
class TestEnhance(TransactionCase):
    """🪄 Enhance the image: a request the retouch (outside Odoo) picks up within the minute."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        # the retouch service runs here (🪄, Adjust, Ask Gen again: see test_lot11 for without)
        cls.env["ir.config_parameter"].sudo().set_param("bf_photos.retouch_service", "1")
        cls.alex = new_test_user(cls.env, login="alex_enh", groups="base.group_user")
        cls.sam = new_test_user(cls.env, login="sam_enh", groups="base.group_user")
        cls.C = cls.env["bf.photo.contribution"]

    def _rec(self, name, state, user=None):
        return self.C.with_user(user or self.alex).create({
            "filename": name, "platform": "pexels", "state": state, "source_path": f"{EV}/{name}"})

    def test_request_marks_kept_and_ready_photos_only(self):
        kept, ready, cand, sent = (self._rec("k.jpg", "kept"), self._rec("r.jpg", "prepared"),
                                   self._rec("c.jpg", "to_consider"), self._rec("s.jpg", "submitted"))
        ready.enhance_error = "old failure"
        (kept | ready | cand | sent).with_user(self.alex).request_enhance("vivid")
        self.assertTrue(kept.enhance_requested and ready.enhance_requested)
        self.assertEqual((kept | ready).mapped("enhance_setting"), ["vivid", "vivid"])
        self.assertFalse(ready.enhance_error, "a new request clears the last failure")
        # 18.0.9.0.0: retouching a candidate keeps it; a photo already sent is left alone
        self.assertEqual((cand.state, cand.enhance_setting), ("kept", "vivid"))
        self.assertFalse(sent.enhance_requested)
        self.assertEqual(sent.state, "submitted")
        self.assertEqual(kept.state, "kept", "the state is the retouch's to change")
        with self.assertRaises(UserError):
            sent.with_user(self.alex).request_enhance("minimal")
        with self.assertRaises(UserError):
            kept.with_user(self.alex).request_enhance("rm -rf")

    def test_wizard_keeps_only_what_can_be_enhanced(self):
        kept, cand = self._rec("k.jpg", "kept"), self._rec("c.jpg", "to_consider")
        sent = self._rec("s.jpg", "submitted")
        theirs = self._rec("t.jpg", "kept", user=self.sam)
        W = self.env["bf.photo.enhance"].with_user(self.alex).with_context(
            active_model="bf.photo.contribution", active_ids=(kept | cand | sent).ids)
        wiz = W.create({})
        self.assertEqual(wiz.contribution_ids, kept | cand, "18.0.9.0.0: every photo not sent yet")
        self.assertEqual(wiz.setting, "minimal", "the safe setting by default")
        wiz.setting = "dark"
        wiz.action_confirm()
        self.assertEqual(kept.enhance_setting, "dark")
        with self.assertRaises(AccessError):
            self.env["bf.photo.enhance"].with_user(self.alex).create(
                {"contribution_ids": [(6, 0, theirs.ids)]}).action_confirm()
        self.assertFalse(theirs.enhance_requested)

    def test_wizard_is_private(self):
        wiz = self.env["bf.photo.enhance"].with_user(self.alex).create({})
        self.assertFalse(self.env["bf.photo.enhance"].with_user(self.sam).search([("id", "=", wiz.id)]))

    def test_wand_in_the_list_and_form(self):
        act = self.env.ref("bf_photos.action_enhance_wizard")
        self.assertEqual(act.binding_model_id.model, "bf.photo.contribution")
        form = self.env.ref("bf_photos.view_contribution_form").arch_db
        self.assertIn("action_open_enhance", form)
        action = self._rec("k.jpg", "kept").action_open_enhance()
        self.assertEqual(action["res_model"], "bf.photo.enhance")
