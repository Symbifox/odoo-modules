"""18.0.13.0.0: storages on another server (WebDAV, SFTP), and the copy of a kept photo into the
household's Nextcloud. Against real servers in memory (tests/fake_servers.py): what they received
is what Odoo sent."""
import hashlib
import io
import logging
from unittest.mock import patch

from PIL import Image

from odoo import fields
from odoo.exceptions import AccessError, UserError, ValidationError
from odoo.tests import TransactionCase, new_test_user, tagged

from ..models import bf_photo_copy as copy_mod
from ..models import photo_remote
from ..models.photo_remote import RemoteRefused, check_host, clean_fingerprint
from . import fake_servers
from .test_pages import _neutral_paths

try:
    import paramiko
except ImportError:  # the module runs without it; its SFTP tests are then skipped
    paramiko = None


def jpeg(color=(10, 120, 200), when=None, gps=None, size=(640, 480)):
    img = Image.new("RGB", size, color)
    exif = Image.Exif()
    if when:
        exif.get_ifd(0x8769)[36867] = when
    if gps:
        exif.get_ifd(0x8825).update({1: gps[0], 2: gps[1], 3: gps[2], 4: gps[3]})
    buf = io.BytesIO()
    img.save(buf, "JPEG", exif=exif)
    return buf.getvalue()


def sha1(data):
    return hashlib.sha1(data).hexdigest()  # noqa: S324


class RemoteCase(TransactionCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.other = fake_servers.FakeDav("jane", "jane-app-password", "/remote.php/dav/files/jane")
        cls.household = fake_servers.FakeDav("household", "household-app-password", "/remote.php/dav/files/household")
        cls.addClassCleanup(cls.other.stop)
        cls.addClassCleanup(cls.household.stop)
        _neutral_paths(cls.env)
        icp = cls.env["ir.config_parameter"].sudo()
        icp.set_param("bf_photos.retouch_service", False)  # these photos go to Ready by hand
        icp.set_param("bf_photos.nextcloud_url", cls.household.base)
        icp.set_param("bf_photos.nc_user", "household")
        icp.set_param("bf_photos.nc_app_password", "household-app-password")
        icp.set_param("bf_photos.nc_path_map", "")
        icp.set_param(photo_remote.PRIVATE_PARAM, "1")
        cls.alex = new_test_user(cls.env, login="alex_remote", groups="base.group_user")
        cls.sam = new_test_user(cls.env, login="sam_remote", groups="base.group_user")
        cls.Storage = cls.env["bf.photo.storage"].with_user(cls.alex)
        cls.Contribution = cls.env["bf.photo.contribution"].with_user(cls.alex)

    def setUp(self):
        super().setUp()
        for dav in (self.other, self.household):
            dav.files.clear()
            dav.folders.clear()
            dav.folders.add("/")
            dav.checksums.clear()
            dav.redirects.clear()
            dav.extra_hrefs.clear()
            dav.refuse_put = False
            dav.appear_on_put = None
            dav.replace_after_put = None
            dav.odd_length.clear()
            dav.fail_get.clear()
            dav.log.clear()
        self.other.password = "jane-app-password"
        self.household.folders.add("/Photos")
        # the crons commit and roll back per storage: a commit writes what is pending (as the real
        # one does, before its savepoints), and keeps the test's transaction
        for name, fake in (("commit", lambda *a: self.env.flush_all()), ("rollback", lambda *a: None)):
            patcher = patch.object(self.env.cr, name, fake)
            patcher.start()
            self.addCleanup(patcher.stop)

    def webdav(self, **vals):
        return self.Storage.create({
            "name": "Jane's phone", "kind": "webdav", "remote_url": self.other.url, "remote_user": "jane",
            "remote_secret_input": "jane-app-password", "path": "/Pictures", **vals})

    def requests_to(self, dav, method):
        return [e for e in dav.log if e["method"] == method]


@tagged("post_install", "-at_install")
class TestWebdavStorage(RemoteCase):

    def test_reads_photos_once_and_proposes_them(self):
        a = jpeg(when="2026:12:02 19:09:10", gps=("S", (41.0, 17.0, 24.0), "E", (174.0, 46.0, 48.0)))
        b = jpeg(color=(200, 10, 10))
        self.other.put("/Pictures/Trip/a.jpg", a)
        self.other.put("/Pictures/Trip/b.jpg", b)
        self.other.put("/Pictures/Trip/notes.txt", b"not a photo")
        storage = self.webdav()
        storage._scan()
        photos = self.Contribution.search([("storage_id", "=", storage.id)], order="filename")
        self.assertEqual(photos.mapped("filename"), ["a.jpg", "b.jpg"])
        self.assertEqual(photos.mapped("state"), ["to_consider", "to_consider"])
        self.assertEqual(photos.mapped("remote_path"), ["/Pictures/Trip/a.jpg", "/Pictures/Trip/b.jpg"])
        self.assertFalse(any(photos.mapped("source_path")), "not in the household's Nextcloud before its copy")
        self.assertEqual(photos.mapped("content_sha1"), [sha1(a), sha1(b)])
        self.assertTrue(all(photos.mapped("thumbnail")))
        first = photos[0]
        self.assertEqual(str(first.taken_on), "2026-12-02")
        self.assertAlmostEqual(first.latitude, -41.29, places=2)
        self.assertAlmostEqual(first.longitude, 174.78, places=2)
        self.assertEqual(len(self.requests_to(self.other, "GET")), 2, "each photo read once, the text file never")
        self.other.log.clear()
        storage._scan()
        self.assertEqual(self.Contribution.search_count([("storage_id", "=", storage.id)]), 2)
        self.assertFalse(self.requests_to(self.other, "GET"), "a photo already proposed is not read again")
        writes = [e for e in self.other.log if e["method"] in ("PUT", "MKCOL", "DELETE")]
        self.assertFalse(writes, "nothing is ever written on the other server")

    def test_a_photo_the_listing_says_is_known_is_not_read(self):
        data = jpeg()
        self.Contribution.create({"filename": "already.jpg", "platform": "pexels", "content_sha1": sha1(data),
                                  "state": "to_consider"})
        self.other.put("/Pictures/copy.jpg", data, checksum=True)
        storage = self.webdav()
        storage._scan()
        self.assertFalse(self.requests_to(self.other, "GET"))
        self.assertFalse(self.Contribution.search_count([("storage_id", "=", storage.id)]))
        self.assertIn("already in the register", storage.last_result)

    def test_answers_about_another_place_are_left_out(self):
        self.other.put("/Pictures/ok.jpg", jpeg())
        self.other.extra_hrefs.append("/remote.php/dav/files/someone-else/Pictures/theirs.jpg")
        self.other.extra_hrefs.append("/remote.php/dav/files/jane/Elsewhere/out.jpg")
        # another account whose name has the same length: cut at the prefix, it would fall in the folder
        self.other.extra_hrefs.append("/remote.php/dav/files/john/Pictures/theirs.jpg")
        storage = self.webdav()
        storage._scan()
        names = self.Contribution.search([("storage_id", "=", storage.id)]).mapped("filename")
        self.assertEqual(names, ["ok.jpg"])

    def test_the_password_is_never_read_back(self):
        storage = self.webdav()
        self.assertTrue(storage.remote_secret_set)
        self.assertFalse(storage.remote_secret_input, "the field typed in shows nothing")
        with self.assertRaises(AccessError):
            storage.read(["remote_secret"])
        with self.assertRaises(AccessError):
            storage.write({"remote_secret": "planted"})
        with self.assertRaises(AccessError):
            self.Storage.create({"name": "x", "kind": "webdav", "remote_url": self.other.url, "remote_user": "j",
                                 "remote_secret": "planted", "path": "/Other"})
        self.assertEqual(storage.sudo().remote_secret, "jane-app-password")
        storage.write({"remote_secret_input": "new-one"})
        self.assertEqual(storage.sudo().remote_secret, "new-one")
        storage.write({"name": "renamed"})
        self.assertEqual(storage.sudo().remote_secret, "new-one", "saving the form without typing keeps it")
        storage.action_forget_secrets()
        self.assertFalse(storage.remote_secret_set)
        # an administrator types it in its field too: never straight into the stored one
        admin = new_test_user(self.env, login="root_remote", groups="base.group_user,base.group_system")
        own = self.Storage.with_user(admin).create({
            "name": "Admin's", "kind": "webdav", "remote_url": self.other.url, "remote_user": "a",
            "remote_secret_input": "typed", "path": "/Admin"})
        with self.assertRaisesRegex(AccessError, "typed in its own field"):
            own.write({"remote_secret": "planted"})
        with self.assertRaisesRegex(AccessError, "typed in its own field"):
            own.write({"remote_key": "planted"})
        self.assertEqual(own.sudo().remote_secret, "typed")
        # another person sees neither the storage nor its secret
        with self.assertRaises(AccessError):
            storage.with_user(self.sam).read(["name"])

    def test_a_refused_password_is_said_without_it(self):
        self.other.put("/Pictures/a.jpg", jpeg())
        storage = self.webdav(remote_secret_input="wrong-secret-value")
        logs = []
        handler = logging.Handler()
        handler.emit = lambda record: logs.append(record.getMessage())
        logger = logging.getLogger("odoo.addons.bf_photos")
        logger.addHandler(handler)
        try:
            self.env["bf.photo.storage"]._cron_scan()
        finally:
            logger.removeHandler(handler)
        storage.invalidate_recordset()
        self.assertIn("refused the user name or the password (401)", storage.last_error)
        self.assertNotIn("wrong-secret-value", storage.last_error)
        self.assertFalse([m for m in logs if "wrong-secret-value" in m])

    def test_a_huge_picture_is_known_without_a_preview(self):
        data = jpeg(size=(400, 300))
        with patch.object(photo_remote, "THUMB_MAX_PIXELS", 400 * 300 - 1):
            info = photo_remote.read_photo([data], len(data))
        self.assertEqual(info["sha1"], sha1(data))
        self.assertFalse(info["thumbnail"])
        self.assertTrue(photo_remote.read_photo([data], len(data))["thumbnail"])

    def test_a_slow_server_is_read_within_the_time(self):
        for n in range(3):
            self.other.put(f"/Pictures/{n}.jpg", jpeg(color=(n, 0, 0)))
        storage = self.webdav()
        from ..models import bf_photo_storage as storage_mod
        with patch.object(storage_mod, "SCAN_MAX_SECONDS", -1):
            storage._scan()
        self.assertEqual(self.Contribution.search_count([("storage_id", "=", storage.id)]), 1,
                         "one photo per run at least, then the time stops it")
        self.assertIn("2 more at the next checks", storage.last_result)

    def test_a_photo_that_cannot_be_read_is_proposed_later(self):
        data = jpeg()
        self.other.put("/Pictures/a.jpg", data)
        self.other.fail_get.add("/Pictures/a.jpg")
        storage = self.webdav()
        storage._scan()
        self.assertFalse(self.Contribution.search_count([("storage_id", "=", storage.id)]),
                         "never proposed without its SHA-1, to be never read again")
        self.assertIn("could not be read on the server", storage.last_error)
        self.other.fail_get.clear()
        self.other.log.clear()
        storage._scan()
        photo = self.Contribution.search([("storage_id", "=", storage.id)])
        self.assertEqual(photo.content_sha1, sha1(data))
        self.assertTrue(photo.thumbnail)
        self.assertFalse(storage.last_error)
        self.assertEqual(len(self.requests_to(self.other, "GET")), 1)

    def test_a_server_refusing_every_read_is_left_after_a_few(self):
        for n in range(8):
            self.other.put(f"/Pictures/{n}.jpg", jpeg(color=(n, 0, 0)))
            self.other.fail_get.add(f"/Pictures/{n}.jpg")
        storage = self.webdav()
        storage._scan()
        from ..models import bf_photo_storage as storage_mod
        self.assertEqual(len(self.requests_to(self.other, "GET")), storage_mod.UNREAD_STOP)
        self.assertIn("could not be read", storage.last_error)

    def test_a_read_has_a_deadline(self):
        self.other.put("/Pictures/a.jpg", jpeg())
        storage = self.webdav()
        with patch.object(photo_remote, "READ_SECONDS", -1):
            storage._scan()
        self.assertFalse(self.Contribution.search_count([("storage_id", "=", storage.id)]))
        self.assertIn("could not be read", storage.last_error)

    def test_a_size_that_is_not_a_number(self):
        self.other.put("/Pictures/a.jpg", jpeg())
        self.other.odd_length.add("/Pictures/a.jpg")
        storage = self.webdav()
        storage._scan()
        self.assertEqual(self.Contribution.search_count([("storage_id", "=", storage.id)]), 1)

    def test_a_listing_is_bounded(self):
        for n in range(30):
            self.other.put(f"/Pictures/{n:03d}-a-rather-long-file-name-to-fill-the-answer.jpg", b"x")
        storage = self.webdav()
        with patch.object(photo_remote, "LIST_MAX_BYTES", 4000):
            with self.assertRaisesRegex(RemoteRefused, "larger than"):
                storage._scan()
        self.assertFalse(self.Contribution.search_count([("storage_id", "=", storage.id)]))
        self.assertFalse(self.requests_to(self.other, "GET"), "nothing read past a refused listing")

    def test_a_redirection_is_not_followed(self):
        self.household.put("/Pictures/bait.jpg", jpeg())
        self.other.redirects["/Pictures"] = self.household.url + "/Pictures/"
        storage = self.webdav()
        with self.assertRaisesRegex(RemoteRefused, "elsewhere"):
            storage._scan()
        self.assertFalse(self.household.log, "neither the request nor the password reached the other address")

    def test_a_server_on_a_private_network_waits_for_the_administrator(self):
        self.env["ir.config_parameter"].sudo().set_param(photo_remote.PRIVATE_PARAM, "")
        storage = self.webdav()
        with self.assertRaisesRegex(RemoteRefused, "https://"):
            storage._scan()
        storage.sudo().remote_url = self.other.url.replace("http://", "https://")
        with self.assertRaisesRegex(RemoteRefused, "private network"):
            storage._scan()
        self.assertFalse(self.other.log, "nothing reached the server")
        for host in ("127.0.0.1", "10.1.2.3", "192.168.1.20", "169.254.169.254", "::1", "localhost"):
            with self.assertRaises(RemoteRefused, msg=host):
                check_host(self.env, host, 443)
        self.env["ir.config_parameter"].sudo().set_param(photo_remote.PRIVATE_PARAM, "1")
        self.assertEqual(check_host(self.env, "127.0.0.1", 443), ["127.0.0.1"])

    def test_the_address_reached_is_checked_too(self):
        for addr, public in (("100.64.1.1", False), ("127.0.0.1", False), ("10.0.0.1", False),
                             ("::ffff:10.0.0.1", False), ("fd00::1", False), ("169.254.169.254", False),
                             ("64:ff9b::a00:1", False), ("64:ff9b:1::1", False), ("::a00:1", False),
                             ("fec0::1", False), ("8.8.8.8", True), ("2606:4700:4700::1111", True)):
            self.assertEqual(photo_remote.public_address(addr), public, addr)
        self.env["ir.config_parameter"].sudo().set_param(photo_remote.PRIVATE_PARAM, "")
        session = photo_remote.guarded_session(self.env)
        with self.assertRaisesRegex(RemoteRefused, "private network"):
            session.get(self.other.url + "/Pictures/", timeout=5)
        # a name that resolved to a public address when checked, and elsewhere when connected
        storage = self.webdav()
        storage.sudo().remote_url = self.other.url.replace("http://", "https://")
        with patch.object(photo_remote, "check_host", lambda env, host, port: ["93.184.215.14"]):
            with self.assertRaisesRegex(RemoteRefused, "private network"):
                storage._scan()
        self.assertFalse(self.other.log, "nothing sent, not even a TLS greeting answered")

    def test_the_address_carries_no_credentials(self):
        for url in ("https://jane:secret@cloud.example.org/remote.php/dav/files/jane",
                    "https://cloud.example.org/dav?token=1", "ftp://cloud.example.org/x", "cloud.example.org"):
            with self.assertRaises(ValidationError, msg=url):
                self.Storage.create({"name": "x", "kind": "webdav", "remote_url": url, "remote_user": "jane",
                                     "path": "/P"})

    def test_the_folder_does_not_change_once_photos_are_proposed(self):
        self.other.put("/Pictures/a.jpg", jpeg())
        storage = self.webdav()
        storage._scan()
        for vals in ({"remote_url": self.other.url + "/x"}, {"path": "/Other"}):
            with self.assertRaises(Exception, msg=vals):
                storage.write(vals)

    def test_default_copy_folder(self):
        storage = self.webdav(name="Jane / phone")
        self.assertEqual(storage.copy_folder, "/Photos/Imported/Jane - phone")
        # a second storage of the same name gets a folder of its own (anyone's storage counts)
        other = self.env["bf.photo.storage"].with_user(self.sam).create({
            "name": "Jane / phone", "kind": "webdav", "remote_url": self.other.url, "remote_user": "s",
            "remote_secret_input": "x", "path": "/Sam"})
        self.assertEqual(other.copy_folder, "/Photos/Imported/Jane - phone 2")
        for taken in ("/Photos/Imported/Jane - phone", "/Photos/Imported/Jane - phone/"):
            with self.assertRaisesRegex(ValidationError, "another storage", msg=taken):
                other.write({"copy_folder": taken})
        with self.assertRaises(ValidationError):
            self.webdav(name="other", path="/P2", copy_folder="/")

    def test_test_connection_counts_without_proposing(self):
        self.other.put("/Pictures/a.jpg", jpeg())
        self.other.put("/Pictures/sub/b.jpg", jpeg())
        storage = self.webdav()
        action = storage.action_test_connection()
        self.assertIn("2 photo", action["params"]["message"])
        self.assertFalse(self.Contribution.search_count([("storage_id", "=", storage.id)]))


@tagged("post_install", "-at_install")
class TestCopyToNextcloud(RemoteCase):

    def scanned(self, files, **vals):
        for path, data in files.items():
            self.other.put(path, data)
        storage = self.webdav(**vals)
        storage._scan()
        return storage, self.Contribution.search([("storage_id", "=", storage.id)], order="filename")

    def copy(self):
        self.env["bf.photo.contribution"]._cron_copy_kept()
        self.env.invalidate_all()

    def test_a_kept_photo_is_copied_and_the_original_left_alone(self):
        a, b = jpeg(), jpeg(color=(1, 2, 3))
        storage, photos = self.scanned({"/Pictures/Trip/a.jpg": a, "/Pictures/Trip/b.jpg": b})
        photos[0].move_to("kept")
        self.assertTrue(photos[0].copy_requested)
        self.assertFalse(photos[1].copy_requested, "a photo still to consider is not copied")
        self.copy()
        dest = "/Photos/Imported/Jane's phone/Trip/a.jpg"
        self.assertEqual(self.household.files.get(dest), a)
        self.assertEqual(photos[0].source_path, dest)
        self.assertFalse(photos[0].copy_requested)
        self.assertFalse(photos[0].copy_error)
        self.assertEqual(self.other.files["/Pictures/Trip/a.jpg"], a)
        self.assertFalse([e for e in self.other.log if e["method"] in ("PUT", "MKCOL", "DELETE")])
        puts = self.requests_to(self.household, "PUT")
        self.assertEqual(len(puts), 1)
        self.assertEqual(puts[0]["headers"].get("Content-Length"), str(len(a)), "sent with its length")
        self.household.log.clear()
        self.copy()
        self.assertFalse(self.household.log, "nothing to do twice")

    def test_a_copy_already_there_is_taken_as_it_is(self):
        a = jpeg()
        _storage, photos = self.scanned({"/Pictures/a.jpg": a})
        self.household.put("/Photos/Imported/Jane's phone/a.jpg", a)
        photos.move_to("kept")
        self.copy()
        self.assertEqual(photos.source_path, "/Photos/Imported/Jane's phone/a.jpg")
        self.assertFalse(self.requests_to(self.household, "PUT"))

    def test_another_file_of_the_same_name_is_never_overwritten(self):
        a, theirs = jpeg(), jpeg(color=(9, 9, 9))
        _storage, photos = self.scanned({"/Pictures/a.jpg": a})
        self.household.put("/Photos/Imported/Jane's phone/a.jpg", theirs)
        photos.move_to("kept")
        self.copy()
        self.assertEqual(self.household.files["/Photos/Imported/Jane's phone/a.jpg"], theirs)
        dest = f"/Photos/Imported/Jane's phone/a ({sha1(a)[:8]}).jpg"
        self.assertEqual(self.household.files.get(dest), a)
        self.assertEqual(photos.source_path, dest)

    def test_a_photo_changed_on_the_server_is_not_copied(self):
        _storage, photos = self.scanned({"/Pictures/a.jpg": jpeg()})
        self.other.files["/Pictures/a.jpg"] = jpeg(color=(250, 250, 0))
        photos.move_to("kept")
        self.copy()
        self.assertFalse(photos.source_path)
        self.assertIn("changed on the server", photos.copy_error)
        self.assertTrue(photos.copy_requested, "tried again later")
        self.assertNotIn("/Photos/Imported/Jane's phone/a.jpg", self.household.files, "the copy made is removed")
        deletes = self.requests_to(self.household, "DELETE")
        self.assertEqual(len(deletes), 1)
        self.assertTrue(deletes[0]["headers"].get("If-Match"), "only while it is still the file this run made")

    def test_a_file_replaced_right_after_the_copy_is_not_removed(self):
        _storage, photos = self.scanned({"/Pictures/a.jpg": jpeg()})
        self.other.files["/Pictures/a.jpg"] = jpeg(color=(250, 250, 0))
        dest = "/Photos/Imported/Jane's phone/a.jpg"
        theirs = jpeg(color=(3, 3, 3))
        self.household.replace_after_put = (dest, theirs)
        photos.move_to("kept")
        self.copy()
        self.assertIn("changed on the server", photos.copy_error)
        self.assertEqual(self.household.files[dest], theirs, "another writer's file is never deleted")

    def test_set_aside_before_the_copy_no_longer_asks_for_it(self):
        _storage, photos = self.scanned({"/Pictures/a.jpg": jpeg()})
        photos.move_to("kept")
        photos.move_to("dismissed")
        self.assertFalse(photos.copy_requested)
        self.copy()
        self.assertFalse(self.requests_to(self.household, "PUT"))

    def test_copies_stay_under_the_copy_root(self):
        for folder in ("/Documents/Pexels/2026", "/Photos", "/Photos/Imported", "/Photos/Imported/",
                       "/Photos/Imported-not", "/Photos/../Documents"):
            with self.assertRaises(ValidationError, msg=folder):
                self.webdav(name=folder, path="/P-" + folder, copy_folder=folder)
        _storage, photos = self.scanned({"/Pictures/a.jpg": jpeg()})
        photos.move_to("kept")
        # the administrator moves the copy root afterwards: what was set before is held to it
        self.env["ir.config_parameter"].sudo().set_param("bf_photos.copy_root", "/Photos/Other")
        self.copy()
        self.assertIn("is not under /Photos/Other", photos.copy_error)
        self.assertFalse(self.requests_to(self.household, "PUT"))
        self.assertFalse(self.requests_to(self.household, "MKCOL"))

    def test_outside_the_folders_read_for_the_household(self):
        self.env["ir.config_parameter"].sudo().set_param("bf_photos.copy_root", "/Elsewhere")
        _storage, photos = self.scanned({"/Pictures/a.jpg": jpeg()}, copy_folder="/Elsewhere/Phone")
        photos.move_to("kept")
        self.copy()
        self.assertIn("outside the folders", photos.copy_error)
        self.assertFalse(self.requests_to(self.household, "PUT"))

    def test_too_large_is_said(self):
        _storage, photos = self.scanned({"/Pictures/a.jpg": jpeg()})
        photos.move_to("kept")
        with patch.object(photo_remote, "READ_MAX_BYTES", 10):
            self.copy()
        self.assertIn("too large", photos.copy_error)
        self.assertFalse(self.requests_to(self.household, "PUT"))

    def test_a_photo_gone_from_the_server(self):
        _storage, photos = self.scanned({"/Pictures/a.jpg": jpeg()})
        del self.other.files["/Pictures/a.jpg"]
        photos.move_to("kept")
        self.copy()
        self.assertIn("no longer on the server", photos.copy_error)

    def test_a_file_appearing_during_the_copy_is_left_alone(self):
        a, theirs = jpeg(), jpeg(color=(7, 7, 7))
        _storage, photos = self.scanned({"/Pictures/a.jpg": a})
        dest = "/Photos/Imported/Jane's phone/a.jpg"
        self.household.folders.update({"/Photos/Imported", "/Photos/Imported/Jane's phone"})
        self.household.appear_on_put = (dest, theirs)
        photos.move_to("kept")
        self.copy()
        self.assertEqual(self.household.files[dest], theirs, "never overwritten, never deleted")
        self.assertIn("appeared at the destination", photos.copy_error)
        self.assertFalse(self.requests_to(self.household, "DELETE"))
        put = self.requests_to(self.household, "PUT")[0]
        self.assertEqual(put["headers"].get("If-None-Match"), "*")
        self.assertNotIn("OC-Checksum", put["headers"], "a checksum Nextcloud would keep unchecked")
        self.household.appear_on_put = None
        self.copy()
        self.assertEqual(photos.source_path, f"/Photos/Imported/Jane's phone/a ({sha1(a)[:8]}).jpg")

    def test_a_refused_copy_leaves_nothing_behind(self):
        _storage, photos = self.scanned({"/Pictures/a.jpg": jpeg()})
        self.household.refuse_put = True
        photos.move_to("kept")
        self.copy()
        self.assertIn("refused the copy (507)", photos.copy_error)
        self.assertFalse(photos.source_path)
        self.assertNotIn("/Photos/Imported/Jane's phone/a.jpg", self.household.files)
        self.assertFalse(self.requests_to(self.household, "DELETE"), "nothing made, nothing removed")

    def test_a_copy_goes_back_in_the_queue_before_its_transfer(self):
        _storage, photos = self.scanned({"/Pictures/a.jpg": jpeg()})
        photos.move_to("kept")
        photos.sudo().write({"copy_requested": "2020-01-01 00:00:00"})

        class Killed(BaseException):
            """limit_time_real: the worker dies mid-transfer"""

        def killed(*args, **kwargs):
            raise Killed
        # not assertRaises: Odoo's rolls back to a savepoint, which a dead worker never does
        died = False
        with patch.object(type(self.env["bf.photo.contribution"]), "_copy_put", killed):
            try:
                self.copy()
            except Killed:
                died = True
        self.assertTrue(died)
        self.assertGreater(photos.sudo().copy_requested, fields.Datetime.to_datetime("2020-01-02 00:00:00"),
                           "already behind the others when the worker died")

    def test_a_transfer_has_a_deadline(self):
        _storage, photos = self.scanned({"/Pictures/a.jpg": jpeg()})
        photos.move_to("kept")
        with patch.object(photo_remote, "COPY_TRANSFER_SECONDS", -1):
            self.copy()
        self.assertIn("The transfer was cut", photos.copy_error)  # requests wraps the TimeoutError
        self.assertFalse(photos.source_path)
        self.assertNotIn("/Photos/Imported/Jane's phone/a.jpg", self.household.files)

    def test_without_the_copy_cron_a_photo_is_still_kept(self):
        _storage, photos = self.scanned({"/Pictures/a.jpg": jpeg()})
        self.env.ref("bf_photos.cron_copy_kept").sudo().unlink()
        photos.move_to("kept")
        self.assertEqual(photos.state, "kept")
        self.assertTrue(photos.copy_requested, "copied once the cron is back")

    def test_a_duplicate_is_tied_to_no_storage(self):
        _storage, photos = self.scanned({"/Pictures/a.jpg": jpeg()})
        twin = photos.copy({"filename": "b.jpg"})
        self.assertFalse(twin.storage_id)
        self.assertFalse(twin.remote_path)

    def test_one_photo_failing_does_not_stop_the_others(self):
        _storage, photos = self.scanned({"/Pictures/a.jpg": jpeg(), "/Pictures/b.jpg": jpeg(color=(9, 1, 1)),
                                         "/Pictures/c.jpg": jpeg(color=(1, 9, 1))})
        a, b, c = photos
        self.other.odd_length.add("/Pictures/b.jpg")  # « ² » is a digit to str.isdigit
        real = type(self.env["bf.photo.storage"])._remote_chunks

        def chunks(storage, session, dav, path):
            if path == "/Pictures/c.jpg":
                raise ZeroDivisionError  # whatever a library may raise mid-transfer
            return real(storage, session, dav, path)
        photos.move_to("kept")
        with patch.object(type(self.env["bf.photo.storage"]), "_remote_chunks", chunks):
            self.copy()
        self.assertTrue(a.source_path, "copied, whatever the two others did")
        self.assertIn("does not give the photo's size", b.copy_error)
        self.assertIn("ZeroDivisionError", c.copy_error)
        self.assertTrue(b.copy_requested and c.copy_requested, "tried again later")

    def test_a_copy_root_the_service_account_does_not_see_waits_with_its_reason(self):
        # on an instance whose service account sees only some folders (bf_photos.nc_path_map)
        self.env["ir.config_parameter"].sudo().set_param("bf_photos.nc_path_map", "/Photos/Events=/Events")
        _storage, photos = self.scanned({"/Pictures/a.jpg": jpeg()})
        photos.move_to("kept")
        self.copy()
        self.assertIn("service account does not see /Photos/Imported/Jane's phone", photos.copy_error)
        self.assertTrue(photos.copy_requested)
        self.assertFalse(self.requests_to(self.household, "PUT"))

    def test_a_storage_deleted_stops_its_copies(self):
        storage, photos = self.scanned({"/Pictures/a.jpg": jpeg()})
        photos.move_to("kept")
        storage.unlink()
        self.copy()
        self.assertFalse(photos.copy_requested)
        self.assertIn("storage is gone", photos.copy_error)

    def test_bounded_per_run_and_folders_made_once(self):
        _storage, photos = self.scanned({f"/Pictures/Day/{n}.jpg": jpeg(color=(n, n, n)) for n in range(3)})
        photos.move_to("kept")
        with patch.object(copy_mod, "COPY_PER_RUN", 2):
            self.env["bf.photo.contribution"]._cron_copy_kept(limit=copy_mod.COPY_PER_RUN)
        self.env.invalidate_all()
        self.assertEqual(len(photos.filtered("source_path")), 2)
        made = [e["path"] for e in self.requests_to(self.household, "MKCOL")]
        self.assertEqual(len(made), len(set(made)), "each folder asked for once per run")
        self.copy()
        self.assertEqual(len(photos.filtered("source_path")), 3)

    def test_without_the_service_account_the_copy_waits(self):
        _storage, photos = self.scanned({"/Pictures/a.jpg": jpeg()})
        self.env["ir.config_parameter"].sudo().set_param("bf_photos.nc_app_password", "")
        photos.move_to("kept")
        self.copy()
        self.assertIn("service account", photos.copy_error)
        self.assertTrue(photos.copy_requested)

    def test_the_copy_is_what_the_viewer_and_pages_read(self):
        a = jpeg()
        _storage, photos = self.scanned({"/Pictures/a.jpg": a})
        photos.move_to("kept")
        self.copy()
        self.assertEqual(photos.sudo()._download_paths(), ["/Photos/Imported/Jane's phone/a.jpg"])
        # without a retouch service, the copy is the original a batch sends
        photos.move_to("prepared")
        self.assertEqual(photos.state, "prepared")


@tagged("post_install", "-at_install")
class TestAnotherPersonsStorage(RemoteCase):
    """A storage reads with its owner's password: never for another person, never outside its folder."""

    def setUp(self):
        super().setUp()
        self.other.put("/Pictures/a.jpg", jpeg())
        self.other.put("/Private/bank/secret.jpg", jpeg(color=(66, 66, 66)))
        self.janes = self.webdav()
        self.janes._scan()
        self.Sams = self.env["bf.photo.contribution"].with_user(self.sam)

    def test_a_photo_cannot_be_tied_to_a_storage_by_hand(self):
        for vals in ({"storage_id": self.janes.id}, {"remote_path": "/Private/bank/secret.jpg"},
                     {"copy_requested": fields.Datetime.now()}):
            with self.assertRaises(AccessError, msg=vals):
                self.Sams.create({"filename": "x.jpg", "platform": "pexels", "state": "to_consider", **vals})
        mine = self.Sams.create({"filename": "x.jpg", "platform": "pexels", "state": "to_consider",
                                 "source_fileid": "123"})  # the ingestion's own file id: allowed
        for vals in ({"storage_id": self.janes.id}, {"remote_path": "/Private/bank/secret.jpg"},
                     {"copy_error": False}):
            with self.assertRaises(AccessError, msg=vals):
                mine.write(vals)
        janes_photo = self.Contribution.search([("storage_id", "=", self.janes.id)])
        with self.assertRaises(AccessError):
            janes_photo.write({"remote_path": "/Private/bank/secret.jpg"})
        with self.assertRaises(AccessError):
            janes_photo.write({"source_fileid": "/Private/bank/secret.jpg"})

    def test_the_server_script_ties_photos_to_its_own_storage(self):
        """As the Events script does over XML-RPC, as a user who is not the superuser."""
        Storage = self.env["bf.photo.storage"]
        sams = Storage.with_user(self.sam).register_script_storage("/Pictures/Events", "Events")
        alexs = Storage.with_user(self.alex).register_script_storage("/Pictures/Events", "Events")
        vals = {"filename": "PXL_20261201_101010101.jpg", "platform": "pexels", "state": "to_consider",
                "source_path": "/Pictures/Events/2026/x/PXL_20261201_101010101.jpg", "source_fileid": "99999991"}
        made = self.Sams.create([{**vals, "storage_id": sams["id"]}])
        self.assertEqual(made.storage_id.id, sams["id"])
        for storage_id in (alexs["id"], self.janes.id):  # another person's script, a WebDAV storage
            with self.assertRaises(AccessError, msg=storage_id):
                self.Sams.create([{**vals, "filename": "other.jpg", "storage_id": storage_id}])
        mine = self.Contribution.create({**vals, "filename": "mine.jpg"})
        with self.assertRaises(AccessError):  # the script never writes it: no one does
            mine.write({"storage_id": alexs["id"]})

    def test_a_forged_photo_is_never_read(self):
        # as if written straight in the base: another person's photo, and one outside the folder
        forged = self.env["bf.photo.contribution"].sudo().create([
            {"filename": "x.jpg", "platform": "pexels", "state": "kept", "user_id": self.sam.id,
             "storage_id": self.janes.id, "remote_path": "/Pictures/a.jpg", "copy_requested": fields.Datetime.now()},
            {"filename": "y.jpg", "platform": "pexels", "state": "kept", "user_id": self.alex.id,
             "storage_id": self.janes.id, "remote_path": "/Private/bank/secret.jpg",
             "copy_requested": fields.Datetime.now()}])
        self.other.log.clear()
        self.env["bf.photo.contribution"]._cron_copy_kept()
        self.env.invalidate_all()
        self.assertFalse(self.requests_to(self.other, "GET"), "nothing read with the owner's password")
        self.assertFalse(self.requests_to(self.household, "PUT"))
        self.assertFalse(any(forged.mapped("source_path")))
        self.assertFalse(any(forged.mapped("copy_requested")), "no longer asked")
        self.assertTrue(all("not under its storage's folder" in e for e in forged.mapped("copy_error")))
        # and the destination itself is never made from a file outside the folder (no « basename »)
        from ..models.bf_photo_copy import CopyFailed
        with self.assertRaisesRegex(CopyFailed, "not under its storage's folder"):
            forged[1]._copy_destination(self.janes.sudo())

    def test_another_person_cannot_act_on_a_storage_or_a_photo(self):
        theirs = self.env["bf.photo.storage"].with_user(self.sam).browse(self.janes.id)
        for action in ("action_forget_secrets", "action_test_connection"):
            with self.assertRaises(AccessError, msg=action):
                getattr(theirs, action)()
        self.assertEqual(self.janes.sudo().remote_secret, "jane-app-password")
        photo = self.Contribution.search([("storage_id", "=", self.janes.id)])
        photo.move_to("kept")
        with self.assertRaises(AccessError):
            self.Sams.browse(photo.id).action_copy_now()


@tagged("post_install", "-at_install")
class TestFingerprints(TransactionCase):
    def test_fingerprints_as_pasted(self):
        fp = fake_servers.HOST_FINGERPRINT
        self.assertEqual(clean_fingerprint(f"256 {fp} host@example.test (ED25519)"), fp)
        self.assertEqual(clean_fingerprint(fp[7:]), fp)
        self.assertEqual(clean_fingerprint(fp + "="), fp)
        self.assertFalse(clean_fingerprint("MD5:aa:bb"))
        self.assertFalse(clean_fingerprint(""))


@tagged("post_install", "-at_install")
class TestSftpStorage(RemoteCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        if paramiko is None:
            return
        cls.sftp_files, cls.odd = {}, {}
        cls.port, cls.host_key, cls.attempts, cls.links, stop = fake_servers.make_sftp_server(
            paramiko, cls.sftp_files, "jane", "jane-ssh-password", public_key=fake_servers.CLIENT_PUBLIC,
            odd=cls.odd)
        cls.addClassCleanup(stop)

    def setUp(self):
        super().setUp()
        if paramiko is None:
            self.skipTest("paramiko is not installed here")
        self.sftp_files.clear()
        self.odd.clear()
        self.links.clear()
        self.attempts.clear()

    def sftp(self, **vals):
        return self.Storage.create({
            "name": "NAS", "kind": "sftp", "remote_host": "127.0.0.1", "remote_port": self.port,
            "remote_user": "jane", "remote_secret_input": "jane-ssh-password", "path": "/photos",
            "host_key": fake_servers.HOST_FINGERPRINT, **vals})

    def test_an_unknown_key_receives_nothing(self):
        self.sftp_files["/photos/a.jpg"] = jpeg()
        storage = self.sftp(host_key=False)
        with self.assertRaises(RemoteRefused) as caught:
            storage._scan()
        self.assertIn("not confirmed yet", str(caught.exception))
        self.assertIn(fake_servers.HOST_FINGERPRINT, str(caught.exception), "says which key to check")
        self.assertEqual(self.attempts, [], "neither the password nor a key was sent")

    def test_another_key_receives_nothing(self):
        storage = self.sftp(host_key="SHA256:" + "A" * 43)
        with self.assertRaisesRegex(RemoteRefused, "not the one confirmed"):
            storage._scan()
        self.assertEqual(self.attempts, [])

    def test_reads_photos_over_sftp(self):
        a = jpeg(when="2026:07:14 10:00:00")
        self.sftp_files.update({"/photos/2026/a.jpg": a, "/photos/2026/b.txt": b"x", "/elsewhere/c.jpg": jpeg()})
        self.links["/photos/loop"] = "/"
        storage = self.sftp()
        storage._scan()
        photos = self.Contribution.search([("storage_id", "=", storage.id)])
        self.assertEqual(photos.mapped("remote_path"), ["/photos/2026/a.jpg"])
        self.assertEqual(photos.content_sha1, sha1(a))
        self.assertEqual(str(photos.taken_on), "2026-07-14")
        self.assertTrue(photos.thumbnail)
        self.assertEqual(self.attempts, [("password", "jane", "jane-ssh-password")])

    def test_a_private_key(self):
        self.sftp_files["/photos/a.jpg"] = jpeg()
        storage = self.sftp(remote_secret_input=False, remote_key_input=fake_servers.CLIENT_KEY)
        storage.sudo().remote_secret = False
        storage._scan()
        self.assertEqual(self.Contribution.search_count([("storage_id", "=", storage.id)]), 1)
        self.assertEqual([a[0] for a in self.attempts], ["publickey"])

    def test_a_key_pasted_in_the_masked_field(self):
        """Typed in a one-line masked field, a key loses its line breaks (Chrome) or gets spaces."""
        from cryptography.hazmat.primitives import serialization as s
        from cryptography.hazmat.primitives.asymmetric import rsa
        pem = rsa.generate_private_key(public_exponent=65537, key_size=2048).private_bytes(
            s.Encoding.PEM, s.PrivateFormat.TraditionalOpenSSL, s.BestAvailableEncryption(b"phrase")).decode()
        self.assertIn("Proc-Type", pem)
        for key, phrase in ((fake_servers.CLIENT_KEY, None), (fake_servers.LOCKED_KEY, "phrase-of-test"),
                            (pem, "phrase")):
            for pasted in (key.replace("\n", ""), key.replace("\n", " ")):
                loaded = photo_remote.load_private_key(self.env, paramiko, pasted, phrase)
                self.assertTrue(loaded.get_base64())
        self.sftp_files["/photos/a.jpg"] = jpeg()
        storage = self.sftp(remote_secret_input=False, remote_key_input=fake_servers.CLIENT_KEY.replace("\n", ""))
        storage.sudo().remote_secret = False
        storage._scan()
        self.assertEqual([a[0] for a in self.attempts], ["publickey"])

    def test_a_lost_connection_stops_the_check(self):
        for n in range(4):
            self.sftp_files[f"/photos/{n}.jpg"] = jpeg(color=(60 * n, 0, 0))
        storage = self.sftp()
        reads = []

        def lost(storage, session, dav, path):
            reads.append(path)
            session.bf_transport.close()
            raise EOFError
        with patch.object(type(self.env["bf.photo.storage"]), "_remote_chunks", lost):
            storage._scan()
        self.assertEqual(len(reads), 1, "not the 3 others, blind")
        self.assertIn("connection to the server was lost", storage.last_error)
        self.assertFalse(self.Contribution.search_count([("storage_id", "=", storage.id)]))
        storage._scan()
        self.assertEqual(self.Contribution.search_count([("storage_id", "=", storage.id)]), 4)

    def test_a_folder_is_read_within_the_bound(self):
        for n in range(5):
            self.sftp_files[f"/photos/{n}.jpg"] = jpeg(color=(n, 0, 0))
        storage = self.sftp()
        with patch.object(photo_remote, "MAX_ENTRIES", 2):
            with self.assertRaisesRegex(RemoteRefused, "choose a narrower one"):
                storage._scan()

    def test_a_name_that_is_not_utf8_is_left_out(self):
        self.sftp_files["/photos/ok.jpg"] = jpeg()
        self.odd["/photos"] = [b"caf\xe9.jpg"]
        storage = self.sftp()
        storage._scan()
        self.assertEqual(self.Contribution.search([("storage_id", "=", storage.id)]).mapped("remote_path"),
                         ["/photos/ok.jpg"])

    def test_a_failed_listing_closes_its_connection(self):
        seen = []

        def walk(env, client, root):
            seen.append(client)
            raise ZeroDivisionError
        storage = self.sftp()
        with patch.object(photo_remote, "sftp_walk", walk):
            with self.assertRaisesRegex(UserError, "ZeroDivisionError"):
                storage.action_test_connection()
        self.assertFalse(seen[0].bf_transport.is_active(), "the SSH transport is closed too")

    def test_a_protected_key_without_its_passphrase(self):
        storage = self.sftp(remote_secret_input=False, remote_key_input=fake_servers.LOCKED_KEY)
        storage.sudo().remote_secret = False
        with self.assertRaisesRegex(RemoteRefused, "passphrase"):
            storage._scan()

    def test_a_connection_lost_while_reading_is_a_transfer_error(self):
        class Lost:
            def open(self, path, mode):
                raise paramiko.SSHException("gone")
        with self.assertRaises(OSError):
            list(photo_remote.sftp_chunks(Lost(), "/photos/a.jpg"))

    def test_a_refused_password(self):
        storage = self.sftp(remote_secret_input="not-the-password")
        with self.assertRaises(RemoteRefused) as caught:
            storage._scan()
        self.assertIn("refused the user name", str(caught.exception))
        self.assertNotIn("not-the-password", str(caught.exception))

    def test_a_kept_photo_is_copied(self):
        a = jpeg()
        self.sftp_files["/photos/Day/a.jpg"] = a
        storage = self.sftp()
        storage._scan()
        photo = self.Contribution.search([("storage_id", "=", storage.id)])
        photo.move_to("kept")
        self.env["bf.photo.contribution"]._cron_copy_kept()
        self.env.invalidate_all()
        self.assertEqual(photo.source_path, "/Photos/Imported/NAS/Day/a.jpg")
        self.assertEqual(self.household.files["/Photos/Imported/NAS/Day/a.jpg"], a)
        self.assertEqual(self.sftp_files["/photos/Day/a.jpg"], a)


@tagged("post_install", "-at_install")
class TestWithoutParamiko(RemoteCase):

    def test_sftp_is_refused_with_a_reason(self):
        def missing(env):
            raise RemoteRefused("SFTP needs the Python package paramiko on the server")
        with patch.object(photo_remote, "paramiko_module", missing):
            with self.assertRaisesRegex(ValidationError, "paramiko"):
                self.Storage.create({"name": "NAS", "kind": "sftp", "remote_host": "127.0.0.1", "remote_port": 22,
                                     "remote_user": "jane", "path": "/photos"})
            storage = self.Storage.new({"kind": "sftp"})
            self.assertFalse(storage.sftp_available)
        # a WebDAV storage does not need it
        self.webdav()

    def test_the_photos_stay_put_until_kept(self):
        """A remote photo without a copy cannot be made ready (no file in the library)."""
        self.other.put("/Pictures/a.jpg", jpeg())
        storage = self.webdav()
        storage._scan()
        photo = self.Contribution.search([("storage_id", "=", storage.id)])
        photo.move_to("kept")
        with self.assertRaisesRegex(Exception, "no file in the library"):
            photo.move_to("prepared")
        self.assertTrue(fields.Datetime.now() >= photo.copy_requested)
