"""The meeting's recording on the meeting page.

Nextcloud is never called: `requests.request` of models/recording.py is
replaced by `_FakeNextcloud`, which answers as a real Nextcloud measured,
and `_bf_recording_endpoint` by a fixed, unreachable address.
"""

from unittest.mock import patch

from odoo import fields
from odoo.exceptions import AccessError, UserError, ValidationError
from odoo.tests import HttpCase, TransactionCase, new_test_user, tagged

from ..models import recording as recording_module
from .test_acces import _Fixture

BASE = "https://nc.essai.invalid"
PATH = "/Recordings/Recorded Meetings/2026/2026-12-15 18-56-51 - Essai essai.webm"
TOKEN = "Ab12Cd34Ef56Gh7"
URL = f"{BASE}/public.php/dav/files/{TOKEN}/"


class _Answer:

    def __init__(self, status, data=None):
        self.status_code = status
        self._data = data

    def json(self):
        if self._data is None:
            raise ValueError("no json")
        return {"ocs": {"meta": {"statuscode": 200}, "data": self._data}}


class _FakeNextcloud:
    """Records every call; answers like a real Nextcloud."""

    def __init__(self, post=200, hide="1", delete=200, get=200, token=TOKEN,
                 expiration=None, get_token=None):
        self.calls = []
        self.post, self.hide, self.delete, self.get = post, hide, delete, get
        self.token, self.expiration, self.get_token = token, expiration, get_token
        self.next_id = 41

    def __call__(self, method, url, **kw):
        self.calls.append((method, url.split("/shares", 1)[1], dict(kw.get("data") or {})))
        if method == "POST":
            if self.post != 200:
                return _Answer(self.post, [])
            self.next_id += 1
            return _Answer(200, {"id": self.next_id, "token": self.token, "hide_download": 0,
                                 "expiration": self.expiration})
        if method == "GET":
            return _Answer(self.get, {"id": self.next_id,
                                      "token": self.get_token or self.token})
        if method == "PUT":
            return _Answer(200, {"id": self.next_id, "hide_download": self.hide})
        if method == "DELETE":
            return _Answer(self.delete, [])
        raise AssertionError(method)

    def methods(self):
        return [c[0] for c in self.calls]


class _RecordingFixture(_Fixture):

    def _nextcloud(self, **kw):
        fake = _FakeNextcloud(**kw)
        self.startPatcher(patch.object(recording_module.requests, "request", fake))
        self.startPatcher(patch.object(
            type(self.env["meeting.record"]), "_bf_recording_endpoint",
            lambda rec, user: (BASE, None, True)))
        # A test's rollback must never reach a real Nextcloud: run nothing.
        self.addCleanup(self.env.cr.postrollback.clear)
        self.addCleanup(self.env.cr.postcommit.clear)
        return fake

    def _report(self, event=None, sent=True, **vals):
        event = event or self.event
        record = self.env["meeting.record"].create({
            "name": "CR essai-4", "room_name": "Essai", "date": event.start,
            "project_id": self.project.id, "calendar_event_id": event.id,
            "summary": "RESUME-essai-4", **vals})
        if sent:
            record.write({"report_state": "sent", "report_sent_date": fields.Datetime.now(),
                          "report_recipient_ids": [(6, 0, [self.guest.id])]})
        return record


@tagged("post_install", "-at_install")
class TestRecordingShare(_RecordingFixture, TransactionCase):
    """The Nextcloud link follows the box."""

    def setUp(self):
        super().setUp()
        self._base()
        self.record = self._report()

    def test_ticking_creates_a_read_only_link_download_hidden(self):
        nc = self._nextcloud()
        self.record.write({"bf_recording_path": PATH, "bf_recording_on": True})
        self.assertEqual(nc.methods(), ["POST", "PUT"])
        self.assertEqual(nc.calls[0][2], {"path": PATH, "shareType": 3, "permissions": 1})
        self.assertEqual(nc.calls[1][2], {"hideDownload": "true"})
        shared = self.record.sudo()
        self.assertEqual(shared.bf_recording_url, URL)
        self.assertEqual(shared.bf_recording_owner_id, self.env.user)
        self.assertTrue(self.record.bf_recording_live)
        self.assertEqual(self.record._bf_recording_for_page(), {"url": URL, "kind": "video"})

    def test_unticking_removes_the_link_after_the_save(self):
        nc = self._nextcloud()
        self.record.write({"bf_recording_path": PATH, "bf_recording_on": True})
        self.record.bf_recording_on = False
        self.assertEqual(nc.methods(), ["POST", "PUT", "GET"], "nothing removed before commit")
        self.assertFalse(self.record.sudo().bf_recording_url)
        self.assertIsNone(self.record._bf_recording_for_page())
        self.env.cr.postcommit.run()
        self.assertEqual(nc.calls[-1][:2], ("DELETE", "/42"))

    def test_download_not_hidden_keeps_no_link(self):
        nc = self._nextcloud(hide="0")
        with self.assertRaises(UserError):
            self.record.write({"bf_recording_path": PATH, "bf_recording_on": True})
        self.assertEqual(nc.methods(), ["POST", "PUT", "DELETE"])
        self.assertFalse(self.record.sudo().bf_recording_url)

    def test_file_not_found_is_said(self):
        self._nextcloud(post=404)
        with self.assertRaises(UserError) as caught:
            self.record.write({"bf_recording_path": PATH, "bf_recording_on": True})
        self.assertIn(PATH, str(caught.exception))  # the person sees which file

    def test_a_rolled_back_tick_removes_the_link(self):
        nc = self._nextcloud()
        self.record.write({"bf_recording_path": PATH, "bf_recording_on": True})
        self.env.cr.postrollback.run()
        self.assertEqual(nc.calls[-1][:2], ("DELETE", "/42"))

    def test_changing_the_file_replaces_the_link(self):
        nc = self._nextcloud()
        self.record.write({"bf_recording_path": PATH, "bf_recording_on": True})
        self.record.bf_recording_path = "/Recordings/autre-essai.mp4"
        self.assertEqual(nc.methods(), ["POST", "PUT", "GET", "POST", "PUT"])
        self.assertEqual(nc.calls[3][2]["path"], "/Recordings/autre-essai.mp4")
        self.assertEqual(self.record.sudo().bf_recording_share_id, 43)
        self.env.cr.postcommit.run()
        self.assertEqual(nc.calls[-1][:2], ("DELETE", "/42"))

    def test_a_failed_new_link_leaves_the_old_one_alone(self):
        nc = self._nextcloud()
        self.record.write({"bf_recording_path": PATH, "bf_recording_on": True})
        Record = type(self.env["meeting.record"])
        with patch.object(Record, "_bf_recording_publish",
                          side_effect=UserError("pas de connexion")):
            with self.assertRaises(UserError):
                self.record.bf_recording_path = "/Recordings/autre-essai.mp4"
        self.assertNotIn("DELETE", nc.methods())
        self.assertFalse(len(self.env.cr.postcommit._funcs))

    def test_a_link_nextcloud_does_not_show_is_not_forgotten(self):
        for kw in ({"get": 404}, {"get": 500}, {"get_token": "Zz98Yy76Xx54"}):
            nc = self._nextcloud(**kw)
            record = self._report(sent=False)
            record.write({"bf_recording_path": PATH, "bf_recording_on": True})
            with self.assertRaises(UserError, msg=kw):
                record.bf_recording_on = False
            self.assertNotIn("DELETE", nc.methods(), kw)
            self.assertEqual(record.sudo().bf_recording_url, URL, kw)

    def test_deleting_the_report_removes_the_link(self):
        nc = self._nextcloud()
        self.record.write({"bf_recording_path": PATH, "bf_recording_on": True})
        self.record.unlink()
        self.assertNotIn("DELETE", nc.methods())
        self.env.cr.postcommit.run()
        self.assertEqual(nc.calls[-1][:2], ("DELETE", "/42"))

    def test_deleting_a_report_already_gone_does_not_raise(self):
        self._nextcloud()
        ghost = self._report(sent=False)
        ghost.unlink()
        self.assertIs(ghost.unlink(), True)

    def test_no_right_to_delete_touches_nothing(self):
        nc = self._nextcloud()
        self.record.write({"bf_recording_path": PATH, "bf_recording_on": True})
        portal = new_test_user(self.env, login="portail-suppr-essai", groups="base.group_portal")
        with self.assertRaises(AccessError):
            self.record.with_user(portal).unlink()
        self.assertEqual(nc.methods(), ["POST", "PUT"])

    def test_link_checks_on_creation(self):
        for kw in ({"token": "a/b"}, {"expiration": "2027-01-21 00:00:00"}):
            nc = self._nextcloud(**kw)
            with self.assertRaises(UserError, msg=kw):
                self._report(sent=False).write(
                    {"bf_recording_path": PATH, "bf_recording_on": True})
            self.assertEqual(nc.methods(), ["POST", "DELETE"], kw)

    def test_never_through_an_import(self):
        nc = self._nextcloud()
        with self.assertRaises(UserError):
            self.record.with_context(import_file=True).write(
                {"bf_recording_path": PATH, "bf_recording_on": True})
        self.assertEqual(nc.methods(), [])

    def test_paths_and_files(self):
        self._nextcloud()
        for bad in ("/a/../b.mp4", "/Recordings/notes.txt", "/a\\b.mp4", "/a/\x01.mp4"):
            with self.assertRaises(ValidationError, msg=bad):
                self._report(sent=False).write(
                    {"bf_recording_path": bad, "bf_recording_on": True})
        empty = self._report(sent=False)
        with self.assertRaises(UserError) as caught:
            empty.bf_recording_on = True
        self.assertNotIsInstance(caught.exception, ValidationError)
        self.assertFalse(empty.sudo().bf_recording_url)

    def test_the_source_file_is_never_guessed(self):
        """The processor's path lives in another account's Nextcloud: the
        ticking person's file at the same path would be published."""
        nc = self._nextcloud()
        self.record.source_nc_path = "Recordings/Recorded Meetings/2026/source-essai.mp4"
        with self.assertRaises(UserError):
            self.record.bf_recording_on = True
        self.assertEqual(nc.methods(), [])

    # -- finding the file (« pre-fill the path ») ---------------------------

    def _search(self, hits):
        """Nextcloud's SEARCH, as the configuration of the person asking."""
        if "bf.nc.browser" not in self.env:
            # The search lives in bf_nextcloud_browser: without it, nothing is looked for.
            self.skipTest("bf_nextcloud_browser is not installed")
        calls = []
        Config = type(self.env["nextcloud.document.config"])

        def search(config, scope, where, limit=100):
            calls.append((scope, where))
            return hits
        self.startPatcher(patch.object(Config, "_webdav_search", search))
        self.startPatcher(patch.object(
            Config, "_dav_search_target",
            lambda config: (BASE + "/remote.php/dav/", "/files/jdoe@essai.invalid")))
        self.startPatcher(patch.object(
            type(self.env["meeting.record"]), "_bf_recording_config",
            lambda rec, user: self.env["nextcloud.document.config"].sudo().new({})))
        return calls

    @staticmethod
    def _hit(path, name=None):
        href = "/remote.php/dav/files/jdoe@essai.invalid" + path.replace(" ", "%20")
        return {"href": href, "is_dir": False, "name": name or path.rsplit("/", 1)[1]}

    def test_find_fills_the_path_from_the_report_s_file_name(self):
        name = PATH.rsplit("/", 1)[1]
        self.record.write({"processing_filename": name})
        calls = self._search([self._hit(PATH)])
        self.record.action_bf_recording_find()
        self.assertEqual(self.record.bf_recording_path, PATH)
        self.assertFalse(self.record.bf_recording_on, "finding never ticks the box")
        self.assertIn("<d:eq>", calls[0][1])
        self.assertIn(name, calls[0][1])

    def test_find_keeps_only_the_exact_name_and_a_playable_file(self):
        name = PATH.rsplit("/", 1)[1]
        self.record.write({"processing_filename": name})
        self._search([
            # Another name that merely contains it.
            self._hit("/Ailleurs/" + name + ".txt", name=name + ".txt"),
            # The exact name, but under another account's files.
            {"href": "/remote.php/dav/files/autre/" + name, "is_dir": False, "name": name}])
        with self.assertRaises(UserError) as caught:
            self.record.action_bf_recording_find()
        self.assertIn(name, str(caught.exception))
        self.assertFalse(self.record.bf_recording_path)

    def test_two_files_of_that_name_are_never_a_guess(self):
        name = PATH.rsplit("/", 1)[1]
        self.record.write({"processing_filename": name})
        other = "/Perso/" + name
        self._search([self._hit(other), self._hit(PATH)])
        nc = self._nextcloud()
        with self.assertRaises(UserError) as caught:
            self.record.action_bf_recording_find()
        self.assertIn(other, str(caught.exception))
        self.assertIn(PATH, str(caught.exception))
        self.assertFalse(self.record.bf_recording_path)
        with self.assertRaises(UserError):
            self.record.bf_recording_on = True
        self.assertFalse(self.record.bf_recording_path)
        self.assertEqual(nc.methods(), [], "nothing is shared on a guess")

    def test_find_without_a_file_name_asks_nothing(self):
        calls = self._search([self._hit(PATH)])
        self.record.write({"processing_filename": "notes.txt", "source_filename": False})
        with self.assertRaises(UserError):
            self.record.action_bf_recording_find()
        self.assertEqual(calls, [])

    def test_ticking_without_a_path_finds_it_then_publishes(self):
        name = PATH.rsplit("/", 1)[1]
        self.record.write({"processing_filename": name})
        self._search([self._hit(PATH)])
        nc = self._nextcloud()
        self.record.bf_recording_on = True
        self.assertEqual(self.record.bf_recording_path, PATH)
        self.assertEqual(nc.calls[0][2]["path"], PATH)

    def test_audio_plays_as_audio(self):
        self._nextcloud()
        self.record.write({"bf_recording_path": "/Recordings/appel-essai.m4a",
                           "bf_recording_on": True})
        self.assertEqual(self.record._bf_recording_for_page()["kind"], "audio")

    def test_the_link_is_made_with_the_person_s_own_connection(self):
        """The real endpoint: never the configuration's account."""
        portal = new_test_user(self.env, login="portail-essai", groups="base.group_portal")
        Record = self.env["meeting.record"]
        with self.assertRaises(UserError):
            Record._bf_recording_endpoint(portal)
        colleague = new_test_user(self.env, login="sans-nc-essai", groups="base.group_user")
        with self.assertRaises(UserError):  # no Nextcloud connection
            Record._bf_recording_endpoint(colleague)

    def test_forget_is_for_administrators(self):
        self._nextcloud()
        self.record.write({"bf_recording_path": PATH, "bf_recording_on": True})
        user = new_test_user(self.env, login="oubli-essai", groups="base.group_user")
        # The refusal itself, not an AccessError (a UserError too) on the way.
        with self.assertRaises(UserError) as caught:
            self.record.with_user(user).action_bf_recording_forget()
        self.assertIs(type(caught.exception), UserError)
        self.assertTrue(self.record.sudo().bf_recording_url)
        self.record.action_bf_recording_forget()
        self.assertFalse(self.record.bf_recording_on)
        self.assertFalse(self.record.sudo().bf_recording_url)


@tagged("post_install", "-at_install")
class TestRecordingOnThePage(_RecordingFixture, HttpCase):
    """Who sees the player."""

    def setUp(self):
        super().setUp()
        self._base()
        self.event.bf_sensitive = False
        self.record = self._report()
        self._nextcloud()
        self.record.write({"bf_recording_path": PATH, "bf_recording_on": True})

    def _url(self, suffix=""):
        return "/rencontre/" + self.event.sudo().bf_landing_token + suffix

    def _prove(self):
        from .test_acces import CODE, CSRF, RANDBELOW
        csrf = CSRF.search(self.url_open(self._url()).text).group(1)
        with patch(RANDBELOW, return_value=CODE):
            self.url_open(self._url("/identifier"),
                          data={"email": "invitee-essai@essai.test", "csrf_token": csrf})
        csrf = CSRF.search(self.url_open(self._url()).text).group(1)
        self.url_open(self._url("/code"), data={
            "email": "invitee-essai@essai.test", "code": str(CODE), "csrf_token": csrf},
            allow_redirects=False)

    def test_a_stranger_is_told_it_exists_never_given_it(self):
        text = self.url_open(self._url()).text
        self.assertNotIn(TOKEN, text)
        self.assertNotIn("<video", text)
        self.assertIn("enregistrement de cette rencontre est offert", text)

    def test_a_proven_guest_watches_without_download(self):
        self._prove()
        text = self.url_open(self._url()).text
        self.assertIn(f'src="{URL}"', text)
        self.assertIn('controlslist="nodownload noremoteplayback"', text)
        self.assertNotIn("download=", text.split('id="enregistrement"')[1].split("</section>")[0])

    def test_a_locked_page_says_nothing_of_it(self):
        self.event.bf_sensitive = True
        text = self.url_open(self._url()).text
        self.assertNotIn(TOKEN, text)
        self.assertNotIn("id=\"enregistrement\"", text)
        self._prove()
        self.assertIn(f'src="{URL}"', self.url_open(self._url()).text)

    def test_not_on_a_report_the_page_does_not_show(self):
        other = self._report(sent=False)
        self.record.bf_recording_on = False
        other.write({"bf_recording_path": PATH, "bf_recording_on": True})
        self._prove()
        self.assertNotIn(TOKEN, self.url_open(self._url()).text)

    def test_unticked_is_gone_from_the_page(self):
        self._prove()
        self.record.bf_recording_on = False
        self.assertNotIn(TOKEN, self.url_open(self._url()).text)


@tagged("post_install", "-at_install")
class TestFrenchLabels(TransactionCase):
    """The labels read in French: the catalog carries them."""

    def test_labels_read_in_french(self):
        if not self.env["res.lang"]._lang_get("fr_CA"):
            self.skipTest("fr_CA is not installed on this database")
        Fields = self.env["ir.model.fields"].with_context(lang="fr_CA")
        for model, name, label in (
                ("calendar.event", "bf_sensitive", "Sensible"),
                ("calendar.event", "bf_landing_page_url", "Page du rendez-vous"),
                ("meeting.record", "bf_recording_on",
                 "Montrer l'enregistrement aux personnes invitées")):
            self.assertEqual(Fields._get(model, name).field_description, label)
