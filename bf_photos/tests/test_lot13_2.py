"""18.0.13.2.0: a photo Nextcloud gives no preview of (above its limits: a 108 MP JPEG, a file
over 50 MB) is read whole, reduced in Odoo and kept, for its row and for the viewer."""
import io
import random
from datetime import timedelta
from unittest.mock import patch

import requests
from PIL import Image

from odoo import fields
from odoo.tests import HttpCase, TransactionCase, new_test_user, tagged

from ..models import bf_photo_page as page_mod
from ..models.bf_photo_page import ORIGINAL_MAX_BYTES, ORIGINAL_RETRY, REDUCED
from .test_pages import EV, _setup

SECRETS = (b"SecretCamMaker", b"45.5017", b"FAKEICCPROFILE", b"EXIF", b"Exif", b"ICCP", b"XMP")


def noisy_jpeg(width, height, progressive=False):
    """A JPEG that does not compress: several MB, its header in the first bytes."""
    rnd = random.Random(7)
    im = Image.frombytes("RGB", (width, height), bytes(rnd.getrandbits(8) for _ in range(width * height * 3)))
    buf = io.BytesIO()
    im.save(buf, "JPEG", quality=90, progressive=progressive)
    return buf.getvalue()


def original_jpeg(width=4000, height=3000, orientation=None):
    """The photo itself, as the phone wrote it: its make, a position, a profile, an orientation."""
    im = Image.new("RGB", (width, height), (30, 140, 90))
    im.paste((220, 40, 40), (0, 0, width // 4, height // 4))  # a red corner, to see a turn
    exif = Image.Exif()
    exif[0x010F] = "SecretCamMaker"  # Make
    exif[0x010E] = "lat 45.5017 lon -73.5673"  # ImageDescription
    if orientation:
        exif[0x0112] = orientation
    buf = io.BytesIO()
    im.save(buf, "JPEG", quality=80, exif=exif.tobytes(), icc_profile=b"FAKEICCPROFILEDATA" * 4)
    return buf.getvalue()


class Stream:
    """A WebDAV GET as requests gives it with stream=True."""

    def __init__(self, status=200, content=b"", length=True):
        self.status_code = status
        self.content = content
        self.headers = {"Content-Type": "image/jpeg"}
        if length:
            self.headers["Content-Length"] = str(len(content))
        self.read = 0

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def iter_content(self, size):
        for i in range(0, len(self.content), size):
            self.read += min(size, len(self.content) - i)
            yield self.content[i:i + size]


def nextcloud(original=None, preview=None, status=200, length=True, preview_status=404):
    """A Nextcloud that refuses a preview (a 404, unless `preview` or `preview_status`) and
    gives the file itself on WebDAV."""
    calls = {"preview": [], "dav": [], "streams": []}

    def fake(url, **kw):
        if "/index.php/core/preview" in url:
            calls["preview"].append(kw.get("params"))
            if preview:
                return Stream(content=preview)
            if preview_status is None:
                raise requests.ConnectionError("Nextcloud does not answer")
            return Stream(status=preview_status, content=b"", length=False)
        assert "/remote.php/dav/files/" in url, url
        assert kw.get("stream") is True, "the original is streamed, never read at once"
        calls["dav"].append(url)
        s = Stream(status=status, content=original if original is not None else original_jpeg(), length=length)
        calls["streams"].append(s)
        return s

    return fake, calls


@tagged("post_install", "-at_install")
class TestOriginalFallback(TransactionCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        _setup(cls.env)
        cls.alex = new_test_user(cls.env, login="alex_l132", groups="base.group_user,bf_photos.group_photo_pages")
        cls.Page = cls.env["bf.photo.page"]

    def _line(self, **vals):
        page = self.Page.with_user(self.alex).create({
            "name": "Trip", "slug": vals.pop("slug", "trip-l132"),
            "line_ids": [(0, 0, {"nc_path": f"{EV}/big.jpg"})]})
        line = page.line_ids
        line.sudo().write({"nc_fileid": "777", **vals})
        return line

    def test_no_preview_the_original_is_reduced_without_metadata(self):
        line = self._line()
        fake, calls = nextcloud()
        with patch.object(page_mod.requests, "get", fake):
            data, key = line.sudo()._reduced("t")
        self.assertTrue(data, "a photo Nextcloud gives no preview of still gets its copy")
        self.assertEqual(len(calls["preview"]), 1, "the preview is asked first")
        self.assertEqual(len(calls["dav"]), 1)
        self.assertTrue(calls["dav"][0].endswith(f"/files/household{EV}/big.jpg"), calls["dav"][0])
        im = Image.open(io.BytesIO(data))
        self.assertEqual(im.format, "WEBP")
        self.assertLessEqual(im.width, REDUCED["t"][0][0])
        self.assertEqual(im.height, REDUCED["t"][0][1])
        for secret in SECRETS:
            self.assertNotIn(secret, data, f"nothing of the original's metadata: {secret}")
        self.assertFalse(im.info.get("exif") or im.info.get("icc_profile") or im.info.get("xmp"))
        self.assertEqual(line.thumb_key, key, "kept, like a copy made from a preview")
        self.assertAlmostEqual(line.ratio, 4 / 3, places=2, msg="the shape Nextcloud did not give comes with it")
        # asked again: neither the preview nor the file
        with patch.object(page_mod.requests, "get", fake):
            self.assertEqual(line.sudo()._reduced("t"), (data, key))
        self.assertEqual((len(calls["preview"]), len(calls["dav"])), (1, 1))

    def test_original_turned_by_its_orientation(self):
        line = self._line()
        fake, _calls = nextcloud(original_jpeg(4000, 3000, orientation=6))
        with patch.object(page_mod.requests, "get", fake):
            data, _key = line.sudo()._reduced("t")
        im = Image.open(io.BytesIO(data)).convert("RGB")
        self.assertGreater(im.height, im.width, "a photo taken upright is shown upright")
        # orientation 6 turns the top left corner to the top right
        r, g, _b = im.getpixel((im.width - 3, 3))
        self.assertGreater(r, 150)
        self.assertLess(g, 100)

    def test_decoded_at_a_reduced_scale(self):
        """The draft decodes a large JPEG at 1/2, 1/4 or 1/8: never at its full size."""
        page = self._line().page_id
        fake, _calls = nextcloud(original_jpeg(6000, 4000))
        with patch.object(page_mod.requests, "get", fake):
            im = page.sudo()._nc_original(f"{EV}/big.jpg", 1536)
        self.assertEqual(im.size, (3000, 2000), "1/2 of the photo: the smallest scale still at least 1536")
        self.assertGreaterEqual(min(im.size), 1536)
        with patch.object(page_mod.requests, "get", fake):
            im = page.sudo()._nc_original(f"{EV}/big.jpg", 512)
        self.assertEqual(im.size, (1500, 1000), "1/4: at 1/8 the height (500) would be under 512")

    def test_too_large_announced_not_read(self):
        line = self._line()
        fake, calls = nextcloud(original_jpeg(400, 300))
        big = {"Content-Length": str(ORIGINAL_MAX_BYTES + 1)}

        def announced(url, **kw):
            s = fake(url, **kw)
            if "/remote.php/dav/" in url:
                s.headers.update(big)
            return s

        with patch.object(page_mod.requests, "get", announced):
            self.assertEqual(line.sudo()._reduced("t"), (False, False))
        self.assertEqual(calls["streams"][0].read, 0, "a file announced too large is not read at all")
        self.assertFalse(line.thumb_key)

    def test_too_large_unannounced_stops_reading(self):
        line = self._line()
        content = original_jpeg(400, 300)
        fake, calls = nextcloud(content, length=False)
        with patch.object(page_mod, "ORIGINAL_MAX_BYTES", len(content) - 1), \
                patch.object(page_mod.requests, "get", fake):
            self.assertEqual(line.sudo()._reduced("t"), (False, False))
        self.assertLessEqual(calls["streams"][0].read, len(content))
        self.assertFalse(line.thumb_key)

    def test_only_a_jpeg_is_read_whole(self):
        line = self._line()
        buf = io.BytesIO()
        Image.new("RGB", (400, 300), (1, 2, 3)).save(buf, "PNG")
        fake, calls = nextcloud(buf.getvalue())
        with patch.object(page_mod.requests, "get", fake):
            self.assertEqual(line.sudo()._reduced("t"), (False, False))
        self.assertEqual(len(calls["dav"]), 1)
        self.assertFalse(line.thumb_key)

    def test_unreadable_original_is_not_read_again(self):
        line = self._line(nc_etag="e1")
        # a JPEG signature, then nothing Pillow can read (a file cut short still decodes, greyed:
        # Odoo loads truncated images)
        broken = b"\xff\xd8\xff\xe0" + bytes(range(256)) * 8
        fake, calls = nextcloud(broken)
        with patch.object(page_mod.requests, "get", fake):
            self.assertEqual(line.sudo()._reduced("t"), (False, False))
            self.assertEqual(line.sudo()._reduced("t"), (False, False))
            self.assertEqual(line.sudo()._reduced("v"), (False, False))
        self.assertEqual(len(calls["dav"]), 1, "a file that could not be reduced is read once, not at every visit")
        self.assertEqual(line.original_refused_etag, "e1")
        # another version of the file: tried again
        line.sudo().write({"nc_etag": "e2"})
        with patch.object(page_mod.requests, "get", fake):
            line.sudo()._reduced("t")
        self.assertEqual(len(calls["dav"]), 2)
        # the same version, after the delay: tried again
        line.sudo().write({"original_refused_on": fields.Datetime.now() - ORIGINAL_RETRY - timedelta(minutes=1)})
        with patch.object(page_mod.requests, "get", fake):
            line.sudo()._reduced("t")
        self.assertEqual(len(calls["dav"]), 3)
        self.assertFalse(line.thumb_key)

    def test_webdav_refusal_is_remembered(self):
        line = self._line()
        fake, calls = nextcloud(status=404)
        with patch.object(page_mod.requests, "get", fake):
            self.assertEqual(line.sudo()._reduced("t"), (False, False))
            line.sudo()._reduced("t")
        self.assertEqual(len(calls["dav"]), 1)
        self.assertTrue(line.original_refused_on)

    def test_webdav_down_is_not_a_refusal(self):
        line = self._line()
        fake, calls = nextcloud(status=503)
        with patch.object(page_mod.requests, "get", fake):
            self.assertEqual(line.sudo()._reduced("t"), (False, False))
            line.sudo()._reduced("t")
        self.assertEqual(len(calls["dav"]), 2, "Nextcloud in trouble concludes nothing about the file")
        self.assertFalse(line.original_refused_on)

    def test_nextcloud_down_never_reads_the_original(self):
        """No answer, or a 5xx, for the preview: the original is not read (it would add a whole
        file to every visit while Nextcloud struggles)."""
        line = self._line()
        for preview_status in (None, 500, 503):
            fake, calls = nextcloud(preview_status=preview_status)
            with patch.object(page_mod.requests, "get", fake):
                self.assertEqual(line.sudo()._reduced("t"), (False, False))
            self.assertEqual(len(calls["preview"]), 1)
            self.assertEqual(calls["dav"], [], f"preview {preview_status}: the original stays unread")
        self.assertFalse(line.original_refused_on)

    def test_not_a_jpeg_by_its_name_is_never_asked(self):
        page = self.Page.with_user(self.alex).create({
            "name": "Trip", "slug": "trip-l132-png", "line_ids": [(0, 0, {"nc_path": f"{EV}/big.png"})]})
        line = page.line_ids
        line.sudo().write({"nc_fileid": "778"})
        fake, calls = nextcloud()
        with patch.object(page_mod.requests, "get", fake):
            self.assertEqual(line.sudo()._reduced("t"), (False, False))
        self.assertEqual(calls["dav"], [], "a PNG over Nextcloud's limits is refused by its name, unread")
        self.assertTrue(line.original_refused_on)

    def test_not_a_jpeg_inside_stops_on_its_first_bytes(self):
        """A file named .jpg that is something else (a PNG renamed): refused on its signature,
        the rest unread."""
        line = self._line()
        buf = io.BytesIO()
        Image.new("RGB", (64, 64)).save(buf, "PNG")
        content = buf.getvalue() + bytes(range(256)) * 8192  # 2 MB past its header
        fake, calls = nextcloud(content)
        with patch.object(page_mod.requests, "get", fake):
            self.assertEqual(line.sudo()._reduced("t"), (False, False))
        self.assertLess(calls["streams"][0].read, len(content), "stopped on its first bytes")
        self.assertTrue(line.original_refused_on)

    def test_too_many_pixels_refused_on_its_header(self):
        line = self._line()
        content = noisy_jpeg(2400, 1600)
        self.assertGreater(len(content), 2 * 1024 * 1024)
        fake, calls = nextcloud(content)
        with patch.object(page_mod, "ORIGINAL_MAX_PIXELS", 1_000_000), \
                patch.object(page_mod.requests, "get", fake):
            self.assertEqual(line.sudo()._reduced("t"), (False, False))
        self.assertLess(calls["streams"][0].read, len(content), "stopped on its header, the rest unread")
        self.assertTrue(line.original_refused_on)

    def test_progressive_has_a_lower_limit(self):
        line = self._line()
        for progressive, made in ((True, False), (False, True)):
            line.sudo().write({k: False for k in ("original_refused_on", "original_refused_etag", "thumb", "thumb_key")})
            fake, _calls = nextcloud(noisy_jpeg(1600, 1200, progressive=progressive))
            with patch.object(page_mod, "ORIGINAL_MAX_PROGRESSIVE_PIXELS", 1_000_000), \
                    patch.object(page_mod.requests, "get", fake):
                data, _key = line.sudo()._reduced("t")
            self.assertEqual(bool(data), made, f"progressive={progressive}")

    def test_line_held_elsewhere_does_not_read_the_original(self):
        """One transaction reads an original at a time: the others do not read it too."""
        line = self._line()
        fake, calls = nextcloud()
        with patch.object(type(line), "_try_lock", lambda self: False), \
                patch.object(page_mod.requests, "get", fake):
            self.assertEqual(line.sudo()._reduced("t"), (False, False))
        self.assertEqual(calls["dav"], [])
        self.assertFalse(line.original_refused_on, "not a refusal: tried again by the next visit")

    def test_refresh_does_not_count_a_photo_that_cannot_be_reduced(self):
        line = self._line(nc_etag="e1")
        line.sudo().write({"original_refused_on": fields.Datetime.now(), "original_refused_etag": "e1"})
        with patch.object(type(line), "_ensure_meta", lambda self, **kw: self), \
                patch.object(type(line), "_ensure_reduced", lambda self, *a, **kw: None):
            res = line.page_id.with_user(self.alex).action_refresh_from_nextcloud()
        self.assertIs(res, True, "no « click again » for a photo that cannot be made: it would never end")

    def test_not_found_file_is_not_read_whole(self):
        """A line Nextcloud never found (no id) does not ask for the file: only a photo it has."""
        line = self._line()
        line.sudo().write({"nc_fileid": False})
        fake, calls = nextcloud()
        with patch.object(page_mod.requests, "get", fake), \
                patch.object(type(line), "_ensure_meta", lambda self, **kw: self.browse()):
            self.assertEqual(line.sudo()._reduced("t"), (False, False))
        self.assertEqual(calls["dav"], [])

    def test_with_a_preview_the_original_is_never_read(self):
        line = self._line()
        buf = io.BytesIO()
        Image.new("RGB", (1536, 1024), (5, 5, 5)).save(buf, "JPEG")
        fake, calls = nextcloud(preview=buf.getvalue())
        with patch.object(page_mod.requests, "get", fake):
            data, _key = line.sudo()._reduced("t")
        self.assertTrue(data)
        self.assertEqual(calls["dav"], [], "a preview is enough: the 13.1 path, unchanged")

    def test_view_copy_dropped_by_refresh_when_the_file_changed(self):
        line = self._line(nc_etag="e1")
        line.sudo().write({"view": b"eA==", "view_key": "k" * 16, "view_etag": "e1"})
        page = line.page_id
        with patch.object(type(line), "_ensure_meta", lambda self, **kw: self), \
                patch.object(type(line), "_ensure_reduced", lambda self, *a, **kw: None):
            page.with_user(self.alex).action_refresh_from_nextcloud()
        self.assertEqual(line.view_key, "k" * 16, "same version: kept")
        line.sudo().write({"nc_etag": "e2"})
        with patch.object(type(line), "_ensure_meta", lambda self, **kw: self), \
                patch.object(type(line), "_ensure_reduced", lambda self, *a, **kw: None):
            page.with_user(self.alex).action_refresh_from_nextcloud()
        self.assertFalse(line.view_key or line.view_etag, "another version: made again at the next view")

    def test_another_file_drops_every_copy(self):
        line = self._line()
        # written out here, not read from the module: a list the module shortened would shorten the test
        names = [f"{n}{s}" for n in ("thumb", "cover", "view") for s in ("", "_key", "_etag")]
        line.sudo().write({name: ("eA==" if name in ("thumb", "cover", "view") else "x") for name in names})
        line.sudo().write({"original_refused_on": fields.Datetime.now(), "original_refused_etag": "x"})
        names += ["original_refused_on", "original_refused_etag"]
        line.with_user(self.alex).write({"nc_path": f"{EV}/other.jpg"})
        for name in names:
            self.assertFalse(line[name], f"{name} emptied with the file")


@tagged("post_install", "-at_install")
class TestOriginalFallbackHttp(HttpCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        _setup(cls.env)
        cls.env["ir.config_parameter"].sudo().set_param("bf_photos.pages_host", "127.0.0.1")
        alex = new_test_user(cls.env, login="alex_l132h", groups="base.group_user,bf_photos.group_photo_pages")
        cls.page = cls.env["bf.photo.page"].with_user(alex).create({
            "name": "Trip", "slug": "trip-l132h", "published": True,
            "line_ids": [(0, 0, {"nc_path": f"{EV}/big.jpg"})]})
        cls.line = cls.page.line_ids
        cls.line.sudo().write({"nc_fileid": "777", "ratio": 4 / 3})
        cls.key = cls.page.sudo().access_token

    def _kept(self):
        self.line.invalidate_recordset()
        return self.line.sudo().view_key

    def test_viewer_gets_a_kept_copy_of_a_photo_without_preview(self):
        fake, calls = nextcloud()
        url = f"/photos/i/{self.line.id}/2048/s/{self.key}"
        with patch.object(page_mod.requests, "get", fake):
            r = self.url_open(url)
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.headers["Content-Type"], "image/webp")
        im = Image.open(io.BytesIO(r.content))
        self.assertEqual(im.size, (2048, 1536), "the viewer's size, from the photo itself")
        self.assertEqual(len(calls["preview"]), 1, "the refused preview is not asked a second time")
        for secret in SECRETS:
            self.assertNotIn(secret, r.content)
        self.assertTrue(self._kept(), "kept")
        # a second view: Nextcloud's preview is asked again (it may come back), the file is not read
        with patch.object(page_mod.requests, "get", fake):
            r2 = self.url_open(url)
        self.assertEqual(r2.content, r.content)
        self.assertEqual(len(calls["dav"]), 1, "the original is read once")

    def test_viewer_with_a_preview_passes_it_on(self):
        buf = io.BytesIO()
        Image.new("RGB", (2048, 1365), (5, 5, 5)).save(buf, "JPEG")
        fake, calls = nextcloud(preview=buf.getvalue())
        with patch.object(page_mod.requests, "get", fake):
            r = self.url_open(f"/photos/i/{self.line.id}/2048/s/{self.key}")
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.headers["Content-Type"], "image/jpeg")
        self.assertEqual(calls["dav"], [])
        self.assertFalse(self._kept(), "nothing kept when Nextcloud gives the preview")

    def test_view_copy_is_not_asked_by_the_copies_address(self):
        fake, calls = nextcloud()
        with patch.object(page_mod.requests, "get", fake):
            r = self.url_open(f"/photos/r/{self.line.id}/v/0/s/{self.key}")
        self.assertEqual(r.status_code, 404)
        self.assertEqual((calls["preview"], calls["dav"]), ([], []))
        self.assertFalse(self._kept())

    def _refusal_is_kept_by_the_visit(self, url):
        """Two visits of a photo that cannot be reduced: the original is read once. The
        refusal is written by the first visit and kept by it, though it answers 404."""
        broken = b"\xff\xd8\xff\xe0" + bytes(range(256)) * 8
        fake, calls = nextcloud(broken)
        with patch.object(page_mod.requests, "get", fake):
            r1 = self.url_open(url)
            r2 = self.url_open(url)
        self.assertEqual((r1.status_code, r2.status_code), (404, 404))
        self.assertEqual(len(calls["dav"]), 1, "the second visit does not read the original again")
        self.line.invalidate_recordset()
        self.assertTrue(self.line.sudo().original_refused_on)

    def test_refusal_kept_by_a_visit_of_the_row(self):
        self._refusal_is_kept_by_the_visit(f"/photos/r/{self.line.id}/t/0/s/{self.key}")

    def test_refusal_kept_by_a_visit_of_the_viewer(self):
        self._refusal_is_kept_by_the_visit(f"/photos/i/{self.line.id}/2048/s/{self.key}")

    def test_kept_view_served_while_nextcloud_is_down(self):
        fake, calls = nextcloud()
        url = f"/photos/i/{self.line.id}/2048/s/{self.key}"
        with patch.object(page_mod.requests, "get", fake):
            r = self.url_open(url)
        self.assertEqual(r.status_code, 200)
        down, calls_down = nextcloud(preview_status=None)
        with patch.object(page_mod.requests, "get", down):
            r2 = self.url_open(url)
        self.assertEqual(r2.status_code, 200, "the kept copy, without Nextcloud")
        self.assertEqual(r2.content, r.content)
        self.assertEqual(calls_down["dav"], [])

    def test_viewer_while_nextcloud_is_down_is_404_without_reading(self):
        fake, calls = nextcloud(preview_status=None)
        with patch.object(page_mod.requests, "get", fake):
            r = self.url_open(f"/photos/i/{self.line.id}/2048/s/{self.key}")
        self.assertEqual(r.status_code, 404)
        self.assertEqual(calls["dav"], [])
        self.assertFalse(self._kept())

    def test_viewer_of_a_photo_nextcloud_cannot_read_is_404(self):
        fake, _calls = nextcloud(status=404)
        with patch.object(page_mod.requests, "get", fake):
            r = self.url_open(f"/photos/i/{self.line.id}/2048/s/{self.key}")
        self.assertEqual(r.status_code, 404)
        self.assertFalse(self._kept())
