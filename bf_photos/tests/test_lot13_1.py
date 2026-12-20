"""18.0.13.1.0: a page that opens fast (its own reduced copies, photos not found no longer
asked for at every visit) and three looks to choose from."""
import io
from datetime import timedelta
from unittest.mock import patch

import requests
from PIL import Image, ImageCms

from odoo import fields
from odoo.exceptions import ValidationError
from odoo.tests import HttpCase, TransactionCase, new_test_user, tagged

from ..models import bf_photo_page as page_mod
from ..models.bf_photo_page import MISSING_RETRY, REDUCED
from .test_pages import EV, FakeResponse, _setup, naive


def jpeg_with_metadata(width=1024, height=683):
    """A preview as a Nextcloud could give it, carrying what a copy must never pass on."""
    im = Image.new("RGB", (width, height), (200, 90, 30))
    exif = Image.Exif()
    exif[0x010F] = "SecretCamMaker"  # Make
    exif[0x010E] = "lat 45.5017 lon -73.5673"  # ImageDescription
    buf = io.BytesIO()
    im.save(buf, "JPEG", exif=exif.tobytes(), icc_profile=b"FAKEICCPROFILEDATA" * 4)
    return buf.getvalue()


def propfind(fileid="501", etag="etag-1", status=207):
    body = ('<?xml version="1.0"?><d:multistatus xmlns:d="DAV:" xmlns:oc="http://owncloud.org/ns" '
            'xmlns:nc="http://nextcloud.org/ns"><d:response><d:href>/x</d:href><d:propstat><d:prop>'
            f'<oc:fileid>{fileid}</oc:fileid><d:getetag>"{etag}"</d:getetag>'
            "<nc:metadata-photos-size><width>3000</width><height>2000</height></nc:metadata-photos-size>"
            "<nc:metadata-photos-original_date_time>1796764869</nc:metadata-photos-original_date_time>"
            "</d:prop></d:propstat></d:response></d:multistatus>").encode()
    calls = []

    def fake(method, url, **kw):
        assert method == "PROPFIND"
        calls.append(url)
        return FakeResponse(status=status, content=body if status == 207 else b"", ctype="application/xml")

    return fake, calls


def preview_server(content=None):
    calls = []

    def fake(url, **kw):
        calls.append(kw.get("params"))
        return FakeResponse(content=content or jpeg_with_metadata(), ctype="image/jpeg")

    return fake, calls


@tagged("post_install", "-at_install")
class TestReducedCopies(TransactionCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        _setup(cls.env)
        cls.alex = new_test_user(cls.env, login="alex_l131", groups="base.group_user,bf_photos.group_photo_pages")
        cls.Page = cls.env["bf.photo.page"]

    def _page(self, n=1, **vals):
        return self.Page.with_user(self.alex).create({
            "name": "Trip", "slug": vals.pop("slug", "trip-l131"),
            "line_ids": [(0, 0, {"nc_path": f"{EV}/p{i}.jpg"}) for i in range(n)], **vals})

    def test_copy_is_small_webp_without_metadata(self):
        page = self._page()
        line = page.line_ids
        line.sudo().write({"nc_fileid": "501", "ratio": 1.5})
        fake, calls = preview_server()
        with patch.object(page_mod.requests, "get", fake):
            data, key = line.sudo()._reduced("t")
        self.assertEqual(calls[0]["fileId"], "501")
        self.assertEqual(calls[0]["x"], REDUCED["t"][1], "the preview asked is the copy's source size")
        im = Image.open(io.BytesIO(data))
        self.assertEqual(im.format, "WEBP")
        self.assertLessEqual(im.width, REDUCED["t"][0][0])
        self.assertLessEqual(im.height, REDUCED["t"][0][1])
        self.assertEqual(im.height, 640, "a landscape preview fits the row height of a dense screen")
        for secret in (b"SecretCamMaker", b"45.5017", b"FAKEICCPROFILE", b"EXIF", b"Exif", b"ICCP", b"XMP"):
            self.assertNotIn(secret, data, f"nothing of the preview's metadata: {secret}")
        self.assertFalse(im.info.get("exif") or im.info.get("icc_profile"))
        self.assertEqual(len(key), 16)
        self.assertEqual(line.thumb_key, key)
        # kept: asked again, Nextcloud is not
        with patch.object(page_mod.requests, "get", fake):
            again, key2 = line.sudo()._reduced("t")
        self.assertEqual((again, key2), (data, key))
        self.assertEqual(len(calls), 1)

    def test_copy_gives_the_shape_nextcloud_did_not(self):
        page = self._page()
        line = page.line_ids
        line.sudo().write({"nc_fileid": "501"})  # a HEIC: no size in Nextcloud's answer
        fake, _calls = preview_server(jpeg_with_metadata(683, 1024))
        with patch.object(page_mod.requests, "get", fake):
            line.sudo()._ensure_reduced("t")
        self.assertAlmostEqual(line.ratio, 683 / 1024, places=2)

    def test_no_preview_no_copy(self):
        page = self._page()
        line = page.line_ids
        line.sudo().write({"nc_fileid": "501", "ratio": 1.5})

        def refused(url, **kw):
            return FakeResponse(status=404, content=b"", ctype="text/html")

        with patch.object(page_mod.requests, "get", refused):
            self.assertEqual(line.sudo()._reduced("t"), (False, False))
        self.assertFalse(line.thumb_key)

    def test_not_found_is_remembered_not_asked_at_every_visit(self):
        page = self._page(2)
        found, gone = page.line_ids
        fake_ok, _ = propfind()
        fake_gone, gone_calls = propfind(status=404)
        with patch.object(page_mod.requests, "request", fake_ok):
            found._ensure_meta()
        with patch.object(page_mod.requests, "request", fake_gone):
            gone._ensure_meta()
            self.assertTrue(gone.nc_missing)
            self.assertEqual(len(gone_calls), 1)
            page.line_ids._ensure_meta(budget=8)  # the next visits
            page.line_ids._ensure_meta(budget=8)
            self.assertEqual(len(gone_calls), 1, "not asked again before the delay")
            self.assertFalse(gone._fileid(), "an image request does not ask either")
            self.assertEqual(len(gone_calls), 1)
            gone.sudo().nc_missing = fields.Datetime.now() - MISSING_RETRY - timedelta(minutes=1)
            page.line_ids._ensure_meta(budget=8)
            self.assertEqual(len(gone_calls), 2, "asked again once the delay is over")
            gone._ensure_meta(force=True)
            self.assertEqual(len(gone_calls), 3, "Refresh asks at once")
        self.assertEqual(page._shown_lines(), found, "left off the page")
        self.assertEqual(page.missing_count, 1)
        self.assertEqual(page.photo_count, 2)
        # found again: back on the page
        fake_back, _ = propfind(fileid="777")
        with patch.object(page_mod.requests, "request", fake_back):
            page.line_ids._ensure_meta(force=True)
        self.assertFalse(gone.nc_missing)
        self.assertEqual(page._shown_lines(), page.line_ids)
        self.assertEqual(page.missing_count, 0)

    def test_nextcloud_down_is_not_a_missing_file(self):
        page = self._page()

        def down(method, url, **kw):
            raise requests.ConnectionError("down")

        with patch.object(page_mod.requests, "request", down):
            page.line_ids._ensure_meta()
        self.assertFalse(page.line_ids.nc_missing)
        self.assertEqual(page._shown_lines(), page.line_ids)
        # maintenance, a changed password, a lock: only a 404 says the file is gone
        for status in (503, 401, 423, 500):
            fake, _calls = propfind(status=status)
            with patch.object(page_mod.requests, "request", fake):
                page.line_ids._ensure_meta(force=True)
            self.assertFalse(page.line_ids.nc_missing, status)
        self.assertEqual(page._shown_lines(), page.line_ids)

    def test_a_moved_file_with_an_id_stays_on_the_page(self):
        page = self._page()
        line = page.line_ids
        line.sudo().write({"nc_fileid": "501", "ratio": 1.5})
        line.sudo().write({"thumb_key": "k"})
        fake_gone, _ = propfind(status=404)
        fake_prev, prev_calls = preview_server()
        with patch.object(page_mod.requests, "request", fake_gone), patch.object(page_mod.requests, "get", fake_prev):
            line._ensure_meta(force=True)
        self.assertEqual(prev_calls[-1]["fileId"], "501", "asked for by its id")
        self.assertTrue(line.nc_missing)
        self.assertEqual(line.nc_fileid, "501", "its id is kept (Refresh clears nothing)")
        self.assertEqual(line.thumb_key, "k")
        self.assertEqual(page._shown_lines(), line, "Nextcloud still gives its preview by id")

    def test_a_deleted_file_leaves_the_page_with_its_copies(self):
        page = self._page()
        line = page.line_ids
        line.sudo().write({"nc_fileid": "501", "ratio": 1.5, "thumb_key": "k", "nc_etag": "e"})
        fake_gone, _ = propfind(status=404)

        def no_preview(url, **kw):
            return FakeResponse(status=404, content=b"", ctype="text/html")

        with patch.object(page_mod.requests, "request", fake_gone), patch.object(page_mod.requests, "get", no_preview):
            line._ensure_meta()  # a visit: an id and a shape, not looked up
            self.assertEqual(line.thumb_key, "k")
            line._ensure_meta(force=True)  # Refresh
        self.assertFalse(line.nc_fileid or line.thumb_key or line.nc_etag)
        self.assertFalse(page._shown_lines(), "off the page")
        self.assertEqual(page.missing_count, 1)

    def test_refresh_makes_again_only_the_copies_of_changed_files(self):
        page = self._page(2)
        fake_meta, _ = propfind(etag="v1")
        fake_prev, prev_calls = preview_server()
        with patch.object(page_mod.requests, "request", fake_meta), patch.object(page_mod.requests, "get", fake_prev):
            page.with_user(self.alex).action_refresh_from_nextcloud()
        self.assertEqual(len(prev_calls), 2)
        first, second = page.line_ids
        self.assertEqual((first.thumb_etag, first.nc_etag), ("v1", "v1"))
        key = first.thumb_key
        with patch.object(page_mod.requests, "request", fake_meta), patch.object(page_mod.requests, "get", fake_prev):
            page.with_user(self.alex).action_refresh_from_nextcloud()
        self.assertEqual(len(prev_calls), 2, "same versions: no copy made again")
        # the first photo retouched in place: a new version
        calls = {"n": 0}

        def meta_one_changed(method, url, **kw):
            calls["n"] += 1
            return propfind(etag="v2" if url.endswith("p0.jpg") else "v1")[0](method, url, **kw)

        other_prev, other_calls = preview_server(jpeg_with_metadata(1024, 700))
        with patch.object(page_mod.requests, "request", meta_one_changed), \
                patch.object(page_mod.requests, "get", other_prev):
            page.with_user(self.alex).action_refresh_from_nextcloud()
        self.assertEqual(len(other_calls), 1, "only the changed photo")
        self.assertEqual(first.thumb_etag, "v2")
        self.assertNotEqual(first.thumb_key, key, "a new key: the visitor's browser takes the new copy")
        self.assertEqual(second.thumb_etag, "v1")

    def test_a_copy_made_before_its_version_was_known_is_made_again(self):
        page = self._page()
        line = page.line_ids
        line.sudo().write({"nc_fileid": "501", "ratio": 1.5, "thumb_key": "k", "thumb_etag": False})
        self.assertFalse(line._reduced_stale("t"), "nothing known: kept")
        line.sudo().nc_etag = "v1"
        self.assertTrue(line._reduced_stale("t"), "Refresh learnt the version: made again")
        line.sudo().thumb_etag = "v1"
        self.assertFalse(line._reduced_stale("t"))

    def test_another_file_drops_the_copies(self):
        page = self._page()
        line = page.line_ids
        line.sudo().write({"nc_fileid": "501", "ratio": 1.5, "thumb_key": "k", "thumb_etag": "e",
                           "cover_key": "c", "nc_missing": fields.Datetime.now()})
        line.with_user(self.alex).nc_path = f"{EV}/other.jpg"
        self.assertFalse(line.thumb_key or line.cover_key or line.nc_missing or line.nc_fileid)

    def test_another_file_at_the_same_path_drops_the_copies(self):
        page = self._page()
        line = page.line_ids
        line.sudo().write({"nc_fileid": "501", "ratio": 1.5, "thumb_key": "k"})
        fake, _ = propfind(fileid="999")
        with patch.object(page_mod.requests, "request", fake):
            line._ensure_meta(force=True)
        self.assertEqual(line.nc_fileid, "999")
        self.assertFalse(line.thumb_key)

    def test_cover(self):
        page = self._page(3, template="journal")
        a, b, c = page.line_ids
        a.sudo().write({"nc_fileid": "1", "ratio": 0.75})
        b.sudo().write({"nc_fileid": "2", "ratio": 1.5})
        c.sudo().write({"nc_fileid": "3", "ratio": 1.5})
        self.assertEqual(page._cover(), b, "the first landscape photo")
        page.with_user(self.alex).cover_line_id = c
        self.assertEqual(page._cover(), c, "the one chosen")
        c.sudo().write({"nc_fileid": False, "nc_missing": fields.Datetime.now()})
        self.assertEqual(page._cover(), b, "a chosen photo left off the page is not the cover")
        (a | b).sudo().write({"ratio": 0.75})
        self.assertEqual(page._cover(), a, "no landscape photo: the first one")
        self.assertEqual(c.display_name, "p2.jpg")
        c.sudo().caption = "Tui"
        self.assertEqual(c.display_name, "p2.jpg · Tui")

    def test_cover_is_one_of_the_pages_own_photos(self):
        sam = new_test_user(self.env, login="sam_l131", groups="base.group_user,bf_photos.group_photo_pages")
        alex_page = self._page()
        sam_page = self.Page.with_user(sam).create({"name": "Sam", "slug": "sam-l131", "line_ids": [
            (0, 0, {"nc_path": f"{EV}/s.jpg"})]})
        with self.assertRaises(ValidationError):
            sam_page.with_user(sam).cover_line_id = alex_page.line_ids.id
        with self.assertRaises(ValidationError):
            alex_page.with_user(self.alex).cover_line_id = sam_page.line_ids.sudo().id
        sam_page.with_user(sam).cover_line_id = sam_page.with_user(sam).line_ids
        self.assertEqual(sam_page.cover_line_id, sam_page.line_ids)

    def test_a_copy_made_while_the_line_is_held_is_given_not_kept(self):
        page = self._page()
        line = page.line_ids
        line.sudo().write({"nc_fileid": "501", "ratio": 1.5})
        fake, calls = preview_server()
        with patch.object(page_mod.requests, "get", fake), \
                patch.object(type(line), "_try_lock", lambda self: False):
            data, key = line.sudo()._reduced("t")
        self.assertTrue(data and key)
        self.assertFalse(line.thumb_key, "not kept: Refresh or another visit holds the line")
        with patch.object(page_mod.requests, "get", fake):
            data2, key2 = line.sudo()._reduced("t")
        self.assertEqual(key2, key, "the same bytes, the same address")
        self.assertEqual(line.thumb_key, key)
        self.assertTrue(line._try_lock(), "a free line is taken")

    def test_a_visit_skips_a_held_line(self):
        page = self._page()
        fake, calls = propfind()
        with patch.object(page_mod.requests, "request", fake), \
                patch.object(type(page.line_ids), "_try_lock", lambda self: False):
            page.line_ids._ensure_meta(budget=8)
            self.assertEqual(calls, [])
            page.line_ids._ensure_meta(force=True)  # Refresh holds them: it reads
            self.assertEqual(len(calls), 1)

    def test_cover_stays_put_and_its_copy_goes_with_it(self):
        page = self._page(3, template="journal")
        a, b, c = page.line_ids
        a.sudo().write({"nc_fileid": "1", "ratio": 0})  # a HEIC, its shape not known yet
        b.sudo().write({"nc_fileid": "2", "ratio": 1.5, "cover_key": "kb"})
        c.sudo().write({"nc_fileid": "3", "ratio": 1.5})
        self.assertEqual(page._cover(), b)
        a.sudo().ratio = 1.8  # its copy gave its shape: the cover does not move
        self.assertEqual(page._cover(), b)
        page.with_user(self.alex).cover_line_id = c
        self.assertFalse(b.cover_key, "the old cover's large copy is let go")
        c.sudo().cover_key = "kc"
        page.with_user(self.alex).cover_line_id = False
        self.assertFalse(c.cover_key, "emptied by hand: back to the first landscape photo")
        self.assertEqual(page._cover(), a)
        a.sudo().cover_key = "ka"
        page.with_user(self.alex).template = "gallery"
        self.assertFalse(a.cover_key, "no cover in a gallery")

    def test_colours_turned_into_srgb_profile_dropped(self):
        page = self._page()
        line = page.line_ids
        line.sudo().write({"nc_fileid": "501", "ratio": 1.5})
        for space in ("sRGB", "LAB"):  # a conversion that works, and one that does not
            icc = ImageCms.ImageCmsProfile(ImageCms.createProfile(space)).tobytes()
            buf = io.BytesIO()
            Image.new("RGB", (800, 600), (30, 120, 200)).save(buf, "JPEG", icc_profile=icc)
            fake, _ = preview_server(buf.getvalue())
            with patch.object(page_mod.requests, "get", fake):
                data = line.sudo()._make_reduced("t")
            self.assertTrue(data, space)
            self.assertNotIn(b"ICCP", data, space)
            self.assertFalse(Image.open(io.BytesIO(data)).info.get("icc_profile"), space)

    def test_refresh_says_done_only_when_all_was_read(self):
        page = self._page()
        fake, _ = propfind(fileid="501", etag="v1")
        prev, _ = preview_server()
        with patch.object(page_mod.requests, "request", fake), patch.object(page_mod.requests, "get", prev):
            self.assertIs(page.with_user(self.alex).action_refresh_from_nextcloud(), True)
        self.assertEqual(page.line_ids.thumb_etag, "v1")

        def down(method, url, **kw):
            raise requests.ConnectionError("down")

        with patch.object(page_mod.requests, "request", down), patch.object(page_mod.requests, "get", prev):
            res = page.with_user(self.alex).action_refresh_from_nextcloud()
        self.assertIsInstance(res, dict, "Nextcloud not answering: the photo was not read again")

    def test_refresh_counts_an_out_of_date_copy_as_left(self):
        page = self._page()
        line = page.line_ids
        line.sudo().write({"nc_fileid": "501", "ratio": 1.5, "thumb_key": "k", "thumb_etag": "old"})
        fake, _ = propfind(fileid="501", etag="new")
        # read in time, its new copy not made (out of time, or Nextcloud gave no preview)
        with patch.object(page_mod.requests, "request", fake), \
                patch.object(type(line), "_ensure_reduced", lambda self, variant, budget=None: None):
            res = page.with_user(self.alex).action_refresh_from_nextcloud()
        self.assertEqual(line.nc_etag, "new")
        self.assertIsInstance(res, dict, "the copy could not be made in time: said so")

    def test_form_offers_looks_cover_and_refresh(self):
        arch = self.Page.get_view(view_type="form")["arch"]
        for needle in ('name="template"', 'name="cover_line_id"', 'name="action_refresh_from_nextcloud"',
                       'name="missing_count"'):
            self.assertIn(needle, arch)
        self.assertEqual(self.Page.with_user(self.alex).create({"name": "X", "slug": "x-l131"}).template, "mosaic")


@tagged("post_install", "-at_install")
class TestReducedHttp(HttpCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        _setup(cls.env)
        cls.env["ir.config_parameter"].sudo().set_param("bf_photos.pages_host", "127.0.0.1")
        alex = new_test_user(cls.env, login="alex_l131h", groups="base.group_user,bf_photos.group_photo_pages",
                             tz="Pacific/Auckland")
        Page = cls.env["bf.photo.page"].with_user(alex)
        cls.page = Page.create({"name": "Trip", "slug": "trip-h131", "published": True, "line_ids": [
            (0, 0, {"nc_path": f"{EV}/a.jpg", "caption": "Tui at dawn"}),
            (0, 0, {"nc_path": f"{EV}/b.jpg"}),
            (0, 0, {"nc_path": f"{EV}/gone.jpg"})]})
        cls.other = Page.create({"name": "Other", "slug": "other-h131", "published": True,
                                 "line_ids": [(0, 0, {"nc_path": f"{EV}/z.jpg"})]})
        cls.token = cls.page.sudo().access_token
        cls.a, cls.b, cls.gone = cls.page.line_ids
        cls.a.sudo().write({"nc_fileid": "11", "ratio": 1.5, "taken_at": naive(2026, 12, 7, 1, 0, 0)})
        cls.b.sudo().write({"nc_fileid": "12", "ratio": 0.75, "taken_at": naive(2026, 12, 18, 1, 0, 0)})
        cls.gone.sudo().write({"nc_missing": fields.Datetime.now()})
        cls.other.line_ids.sudo().write({"nc_fileid": "13", "ratio": 1.5})

    def _url(self, line, variant="t", version=None, kind="s", key=None):
        return f"/photos/r/{line.id}/{variant}/{version or line.thumb_key or '0'}/{kind}/{key or self.token}"

    def test_page_uses_the_copies_sized_before_the_script(self):
        r = self.url_open(f"/photos/s/{self.token}")
        self.assertEqual(r.status_code, 200)
        self.assertIn(f"/photos/r/{self.a.id}/t/0/s/{self.token}", r.text)
        self.assertNotIn("srcset", r.text, "one copy per photo: a dense screen no longer takes the 2048")
        self.assertNotIn(f"/photos/i/{self.a.id}/512/", r.text)
        self.assertIn(f"/photos/i/{self.a.id}/2048/s/{self.token}", r.text, "the viewer's large photo")
        self.assertIn('style="--r:1.5"', r.text)
        self.assertIn('loading="lazy"', r.text)
        self.assertNotIn(f"/photos/r/{self.gone.id}/", r.text, "a photo not found is left off")
        self.assertNotIn(f"/photos/i/{self.gone.id}/", r.text)
        self.assertIn('class="tpl-mosaic"', r.text)
        self.assertIn("2 photos", r.text)
        self.assertIn('<span class="n">1 photo</span>', r.text, "one photo a day, in the singular")
        self.assertIn("2026", r.text)

    def test_copy_route(self):
        fake, calls = preview_server()
        with patch.object(page_mod.requests, "get", fake):
            r = self.url_open(self._url(self.a))
            self.assertEqual(r.status_code, 200)
            self.assertEqual(r.headers["Content-Type"], "image/webp")
            self.assertEqual(r.headers["Cache-Control"], "private, max-age=300", "an old address: briefly")
            self.assertIn("noindex", r.headers["X-Robots-Tag"])
            self.assertEqual(r.headers["Referrer-Policy"], "no-referrer")
            self.a.invalidate_recordset()
            key = self.a.thumb_key
            self.assertTrue(key)
            self.assertEqual(r.headers["ETag"], f'"{key}"')
            r2 = self.url_open(self._url(self.a, version=key))
            self.assertEqual(r2.status_code, 200)
            self.assertEqual(r2.headers["Cache-Control"], "private, max-age=31536000, immutable")
            self.assertEqual(r2.content, r.content)
            r3 = self.url_open(self._url(self.a, version=key), headers={"If-None-Match": f'"{key}"'})
            self.assertEqual(r3.status_code, 304)
            self.assertEqual(len(calls), 1, "Nextcloud asked once, for the first visit")
            n = len(calls)
            for bad in (self._url(self.other.line_ids), self._url(self.a, variant="x"),
                        self._url(self.a, kind="x"), self._url(self.a, key="wrong"),
                        self._url(self.a, kind="p", key="trip-h131"), self._url(self.gone),
                        self._url(self.a, variant="c"), self._url(self.a, version="v" * 41)):
                self.assertEqual(self.url_open(bad).status_code, 404, bad)
            self.assertEqual(len(calls), n, "nothing asked of Nextcloud for a refused request")
        # the page now gives the copy's own address
        self.assertIn(f"/photos/r/{self.a.id}/t/{key}/s/{self.token}", self.url_open(f"/photos/s/{self.token}").text)

    def test_relay_refuses_a_photo_left_off(self):
        fake, calls = preview_server()
        with patch.object(page_mod.requests, "get", fake):
            self.assertEqual(self.url_open(f"/photos/i/{self.gone.id}/2048/s/{self.token}").status_code, 404)
        self.assertFalse(calls)

    def test_image_routes_never_look_for_a_photo_left_off(self):
        # past the delay, a visit of the page looks again; a request for its image does not
        self.gone.sudo().nc_missing = fields.Datetime.now() - MISSING_RETRY - timedelta(hours=1)
        fake_meta, meta_calls = propfind(status=404)
        fake_prev, prev_calls = preview_server()
        with patch.object(page_mod.requests, "request", fake_meta), patch.object(page_mod.requests, "get", fake_prev):
            for url in (self._url(self.gone), f"/photos/i/{self.gone.id}/2048/s/{self.token}"):
                self.assertEqual(self.url_open(url).status_code, 404, url)
        self.assertEqual((meta_calls, prev_calls), ([], []))

    def test_render_waits_on_no_preview(self):
        """A HEIC (no size from Nextcloud): the page no longer measures it on a preview; its copy
        gives the shape, and the next visit lays it out right."""
        heic = self.env["bf.photo.page.line"].sudo().create({"page_id": self.page.id, "nc_path": f"{EV}/c.heic"})
        meta = propfind(fileid="77")[0]
        no_size = []

        def meta_without_size(method, url, **kw):
            r = meta(method, url, **kw)
            r.content = r.content.replace(b"<width>3000</width><height>2000</height>", b"")
            no_size.append(url)
            return r

        fake_prev, prev_calls = preview_server(jpeg_with_metadata(683, 1024))
        with patch.object(page_mod.requests, "request", meta_without_size), \
                patch.object(page_mod.requests, "get", fake_prev):
            r = self.url_open(f"/photos/s/{self.token}")
            self.assertEqual(r.status_code, 200)
            self.assertEqual(prev_calls, [], "no preview waited for by the page")
            heic.invalidate_recordset()
            self.assertEqual(heic.nc_fileid, "77")
            self.assertFalse(heic.ratio)
            n = len(no_size)
            self.url_open(f"/photos/s/{self.token}")
            self.assertEqual(len(no_size), n, "not looked up again at the next visit")
            self.assertEqual(self.url_open(self._url(heic)).status_code, 200)
        heic.invalidate_recordset()
        self.assertAlmostEqual(heic.ratio, 683 / 1024, places=2)

    def test_public_copy_is_cached_publicly(self):
        self.env["ir.config_parameter"].sudo().set_param("bf_photos.public_pages_allowed", "1")
        self.page.sudo().write({"visibility": "public"})
        fake, _calls = preview_server()
        with patch.object(page_mod.requests, "get", fake):
            r = self.url_open(self._url(self.a, kind="p", key="trip-h131"))
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.headers["Cache-Control"], "public, max-age=300")
        self.a.invalidate_recordset()
        r = self.url_open(self._url(self.a, kind="p", key="trip-h131", version=self.a.thumb_key))
        self.assertEqual(r.headers["Cache-Control"], "public, max-age=604800",
                         "a week in a shared cache: unpublishing closes it within days")
        self.assertNotIn("X-Robots-Tag", r.headers)

    def test_journal_has_its_cover(self):
        self.page.sudo().write({"template": "journal", "intro": "Ten days up north"})
        fake, calls = preview_server()
        with patch.object(page_mod.requests, "get", fake):
            r = self.url_open(f"/photos/s/{self.token}")
            self.assertIn('class="tpl-journal"', r.text)
            self.assertIn(f"/photos/r/{self.a.id}/c/0/s/{self.token}", r.text, "the first landscape photo")
            self.assertIn("<figcaption>Tui at dawn</figcaption>", r.text)
            c = self.url_open(f"/photos/r/{self.a.id}/c/0/s/{self.token}")
            self.assertEqual(c.status_code, 200)
            self.assertEqual(calls[-1]["x"], REDUCED["c"][1])
            self.assertLessEqual(Image.open(io.BytesIO(c.content)).width, REDUCED["c"][0][0])
            self.assertEqual(self.url_open(f"/photos/r/{self.b.id}/c/0/s/{self.token}").status_code, 404,
                             "only the cover has a cover copy")
            self.page.sudo().template = "gallery"
            self.assertEqual(self.url_open(f"/photos/r/{self.a.id}/c/0/s/{self.token}").status_code, 404,
                             "a gallery has no cover")
            r = self.url_open(f"/photos/s/{self.token}")
            self.assertIn('class="tpl-gallery"', r.text)
            self.assertNotIn('class="cover"', r.text)

    def test_french_span(self):
        self.env["res.lang"]._activate_lang("fr_CA")
        self.page.sudo().lang = "fr_CA"
        r = self.url_open(f"/photos/s/{self.token}")
        self.assertIn("déc.", r.text)
