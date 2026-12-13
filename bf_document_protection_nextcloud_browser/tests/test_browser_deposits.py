"""What the Nextcloud panel sends from a protected mandate. No network:
`requests` is patched, as in bf_nextcloud_browser's own tests."""

import base64
from unittest.mock import MagicMock, patch
from urllib.parse import quote

from cryptography.fernet import Fernet

from odoo.exceptions import AccessError, UserError
from odoo.tests import TransactionCase, tagged

from odoo.addons.bf_document_protection_nextcloud.tests.common import (
    BROKEN_PDF,
    is_encrypted,
    notes,
    opens_with,
    plain_pdf,
    signed_pdf,
)
from odoo.addons.bf_document_protection_nextcloud_browser.models import (
    bf_nc_browser as bridge,
)

KEY = Fernet.generate_key()
BASE = "https://nc.example.test"
PREFIX = "/Équipe/"
FOLDER = "/Équipe/(Clients)/016 - OVI"
OTHER = "/Équipe/(Clients)/017 - Libre"
DAV = "/remote.php/dav/files/alice@corp"


def _response(status, text=""):
    resp = MagicMock()
    resp.status_code = status
    resp.text = text
    resp.headers = {}
    resp.json.return_value = {}
    return resp


def _listing(folder):
    href = quote(DAV + folder + "/")
    return (
        '<?xml version="1.0"?><d:multistatus xmlns:d="DAV:" xmlns:oc="http://owncloud.org/ns">'
        "<d:response><d:href>%s</d:href><d:propstat><d:prop>"
        "<d:resourcetype><d:collection/></d:resourcetype><oc:fileid>500</oc:fileid><oc:size>1</oc:size>"
        "<d:getlastmodified>Mon, 14 Sep 2026 12:00:00 GMT</d:getlastmodified>"
        "</d:prop><d:status>HTTP/1.1 200 OK</d:status></d:propstat></d:response>"
        "</d:multistatus>" % href
    )


@tagged("post_install", "-at_install")
class TestBrowserDeposits(TransactionCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        Config = cls.env["nextcloud.document.config"]
        cls._key_patch = patch.object(type(Config), "_get_encryption_key", return_value=KEY)
        cls._key_patch.start()
        cls.addClassCleanup(cls._key_patch.stop)
        cls.config = Config.create({
            "name": "Essai protection",
            "nextcloud_base_url": BASE,
            "webdav_path": "/remote.php/dav/files/",
            "nextcloud_user": "service",
            "nextcloud_app_password": "service-secret",
            "browser_root_prefix": PREFIX,
        })
        cls.env["ir.config_parameter"].sudo().set_param(
            "bf_document_nextcloud_sync.default_config_id", cls.config.id
        )
        group = cls.env.ref("bf_nextcloud_browser.group_nc_browser_user")
        base = [cls.env.ref("base.group_user").id, cls.env.ref("project.group_project_user").id]
        cls.alice = cls.env["res.users"].with_context(no_reset_password=True).create({
            "name": "Alice", "login": "alice@protection.invalid", "email": "alice@protection.invalid",
            "groups_id": [(6, 0, base + [group.id])],
        })
        cls.env["bf.nc.user.credential"].sudo().create({
            "user_id": cls.alice.id, "config_id": cls.config.id, "state": "connected",
            "nc_login": "alice@corp", "nc_user_id": "alice@corp", "nc_display_name": "Alice",
            "nc_server": BASE, "app_password_encrypted": cls.config._encrypt_value("pw"),
        })
        cls.nc_type = cls.env.ref("bf_document_protection_nextcloud.document_type_nextcloud_deposit")
        cls.mandate = cls.env["project.project"].create({
            "name": "Mandat protégé", "bf_doc_protected": True, "nc_documents_folder": FOLDER,
        })
        cls.open_project = cls.env["project.project"].create({
            "name": "Mandat ouvert", "nc_documents_folder": OTHER,
        })
        cls.task = cls.env["project.task"].create({"name": "Tâche", "project_id": cls.mandate.id})
        cls.open_task = cls.env["project.task"].create({"name": "Libre", "project_id": cls.open_project.id})
        cls.browser = cls.env["bf.nc.browser"].with_user(cls.alice)

    def setUp(self):
        super().setUp()
        self.puts = []

        def put(url, data=None, **kwargs):
            self.puts.append((url, data))
            return _response(201)

        def route(method, url, **kwargs):
            if method == "PROPFIND":
                folder = OTHER if quote(OTHER) in url else FOLDER
                return _response(207, _listing(folder))
            return _response(201)

        for target, kwargs in (("requests.put", {"side_effect": put}),
                               ("requests.request", {"side_effect": route})):
            patcher = patch(target, **kwargs)
            patcher.start()
            self.addCleanup(patcher.stop)

    def _password(self):
        return self.mandate._bf_doc_password_for(self.nc_type)

    def _upload(self, record, name, data):
        return self.browser.upload_file(record._name, record.id, "", name, base64.b64encode(data).decode())

    def _attach(self, record, name, data):
        att = self.env["ir.attachment"].create({
            "name": name, "raw": data, "res_model": record._name, "res_id": record.id,
        })
        record.message_post(body="pièce", attachment_ids=att.ids)
        return att

    def _copy(self, record, attachments, folder="(Clients)/016 - OVI"):
        return self.browser.root_file_attachments(
            record._name, record.id, attachments.ids, folder)

    # -- a file dropped in the folder of a project or a task ----------------

    def test_a_pdf_dropped_on_a_protected_task_lands_locked(self):
        self._upload(self.task, "Rapport.pdf", plain_pdf())
        self.assertEqual(len(self.puts), 1)
        self.assertTrue(opens_with(self.puts[0][1], self._password()))
        self.assertFalse(opens_with(self.puts[0][1], "wrong-password-1"))

    def test_a_pdf_dropped_on_a_protected_project_lands_locked(self):
        self._upload(self.mandate, "Rapport.pdf", plain_pdf())
        self.assertTrue(opens_with(self.puts[0][1], self._password()))

    def test_a_pdf_dropped_on_an_open_mandate_lands_as_it_is(self):
        clear = plain_pdf()
        self._upload(self.open_task, "Rapport.pdf", clear)
        self.assertEqual(self.puts[0][1], clear)

    def test_a_file_that_is_not_a_pdf_lands_as_it_is_with_a_note(self):
        self._upload(self.task, "Photo.png", b"\x89PNG not a pdf")
        self.assertEqual(self.puts[0][1], b"\x89PNG not a pdf")
        self.assertEqual(len(notes(self.task, "Photo.png")), 1)

    def test_a_signed_pdf_lands_as_it_is_with_a_note(self):
        data = signed_pdf()
        self._upload(self.task, "Entente.pdf", data)
        self.assertEqual(self.puts[0][1], data)
        self.assertEqual(len(notes(self.task, "Entente.pdf")), 1)

    def test_an_unreadable_pdf_is_refused(self):
        with self.assertRaises(UserError):
            self._upload(self.task, "Casse.pdf", BROKEN_PDF)
        self.assertFalse(self.puts)

    def test_a_pdf_named_otherwise_is_still_found_by_its_header(self):
        self._upload(self.task, "Rapport", plain_pdf())
        self.assertTrue(opens_with(self.puts[0][1], self._password()))

    def test_without_a_document_type_nothing_is_sent(self):
        (self.nc_type | self.env.ref("bf_document_protection.document_type_default")).active = False
        with self.assertRaises(UserError):
            self._upload(self.task, "Rapport.pdf", plain_pdf())
        self.assertFalse(self.puts)

    def test_a_record_one_cannot_read_reveals_nothing(self):
        # An unreadable PDF would answer « cannot be protected » if the
        # protection ran first: the record is checked before.
        self.mandate.privacy_visibility = "followers"
        self.mandate.message_unsubscribe(partner_ids=self.alice.partner_id.ids)
        with self.assertRaises(AccessError):
            self._upload(self.task, "Rapport.pdf", BROKEN_PDF)
        self.assertFalse(self.puts)

    def test_without_the_browser_group_nothing_is_worked_on(self):
        self.alice.groups_id -= self.env.ref("bf_nextcloud_browser.group_nc_browser_user")
        with self.assertRaises(AccessError):
            self._upload(self.task, "Rapport.pdf", BROKEN_PDF)
        with self.assertRaises(AccessError):
            self.browser.root_upload_file("(Clients)/016 - OVI", "Rapport.pdf",
                                          base64.b64encode(BROKEN_PDF).decode())
        self.assertFalse(self.puts)

    # -- the folder decides as well ---------------------------

    def test_a_pdf_dropped_from_the_panel_in_a_mandates_folder_lands_locked(self):
        self.browser.root_upload_file("(Clients)/016 - OVI", "Rapport.pdf",
                                      base64.b64encode(plain_pdf()).decode())
        self.assertTrue(opens_with(self.puts[0][1], self._password()))
        self.browser.root_upload_file("(Clients)/016 - OVI/Sous-dossier", "Notes.txt",
                                      base64.b64encode(b"notes").decode())
        self.assertEqual(self.puts[1][1], b"notes")
        self.assertEqual(len(notes(self.mandate, "Notes.txt")), 1)

    def test_a_pdf_dropped_from_the_panel_elsewhere_lands_as_it_is(self):
        clear = plain_pdf()
        self.browser.root_upload_file("(Clients)/017 - Libre", "Rapport.pdf",
                                      base64.b64encode(clear).decode())
        self.assertEqual(self.puts[0][1], clear)

    def test_an_open_project_sharing_the_mandates_folder_locks_too(self):
        shared = self.env["project.project"].create({"name": "Voisin", "nc_documents_folder": FOLDER})
        self._upload(shared, "Rapport.pdf", plain_pdf())
        self.assertTrue(opens_with(self.puts[0][1], self._password()))

    def test_an_open_project_with_its_own_subfolder_sends_in_clear(self):
        # The deepest project folder decides.
        inner = self.env["project.project"].create(
            {"name": "Ouvert dedans", "nc_documents_folder": FOLDER + "/Ouvert"})
        clear = plain_pdf()
        self._upload(inner, "Rapport.pdf", clear)
        self.assertEqual(self.puts[0][1], clear)

    def test_two_mandates_on_one_folder_with_two_passwords_send_nothing(self):
        self.env["project.project"].create({
            "name": "Autre mandat protégé", "bf_doc_protected": True, "nc_documents_folder": FOLDER,
        })
        with self.assertRaises(UserError):
            self.browser.root_upload_file("(Clients)/016 - OVI", "Rapport.pdf",
                                          base64.b64encode(plain_pdf()).decode())
        self.assertFalse(self.puts)

    def test_the_deepest_mandate_folder_decides(self):
        inner = self.env["project.project"].create({
            "name": "Sous-mandat", "bf_doc_protected": True,
            "nc_documents_folder": FOLDER + "/Sous-mandat",
        })
        self.browser.root_upload_file("(Clients)/016 - OVI/Sous-mandat", "Rapport.pdf",
                                      base64.b64encode(plain_pdf()).decode())
        self.assertTrue(opens_with(self.puts[0][1], inner._bf_doc_password_for(self.nc_type)))
        self.assertFalse(opens_with(self.puts[0][1], self._password()))

    # -- chatter attachments copied into a folder ---------------------------

    def test_chatter_pdfs_of_a_protected_task_are_copied_locked(self):
        clear = plain_pdf("Devis")
        pdf = self._attach(self.task, "Devis.pdf", clear)
        docx = self._attach(self.task, "Notes.docx", b"PK\x03\x04 docx")
        result = self._copy(self.task, pdf | docx)
        self.assertEqual(sorted(result["done"]), ["Devis.pdf", "Notes.docx"])
        sent = {url.rsplit("/", 1)[1]: data for url, data in self.puts}
        self.assertTrue(opens_with(sent["Devis.pdf"], self._password()))
        self.assertEqual(sent["Notes.docx"], b"PK\x03\x04 docx")
        self.assertEqual(pdf.raw, clear, "the attachment kept in Odoo stays in clear")
        note = notes(self.task, "Notes.docx").filtered(lambda m: "Devis.pdf" not in m.body)
        self.assertEqual(len(note), 1, "the note names the file left in clear, not the locked one")

    def test_a_chatter_pdf_that_cannot_be_protected_is_not_copied(self):
        broken = self._attach(self.task, "Casse.pdf", BROKEN_PDF)
        good = self._attach(self.task, "Bon.pdf", plain_pdf())
        result = self._copy(self.task, broken | good)
        self.assertEqual(result["done"], ["Bon.pdf"])
        self.assertEqual([f["name"] for f in result["failed"]], ["Casse.pdf"])
        self.assertEqual(len(self.puts), 1)
        self.assertTrue(is_encrypted(self.puts[0][1]))

    def test_a_crash_while_protecting_fails_the_piece_not_the_copy(self):
        Protection = type(self.env["bf.document.protection"])
        original = Protection._bf_nc_protect_file

        def crash(protection, name, content, mimetype, plan):
            if name == "Crash.pdf":
                raise ValueError("pyHanko gave up")
            return original(protection, name, content, mimetype, plan)

        crashed = self._attach(self.task, "Crash.pdf", plain_pdf())
        good = self._attach(self.task, "Bon.pdf", plain_pdf())
        with patch.object(Protection, "_bf_nc_protect_file", crash):
            result = self._copy(self.task, crashed | good)
        self.assertEqual(result["done"], ["Bon.pdf"])
        self.assertEqual([f["name"] for f in result["failed"]], ["Crash.pdf"])
        self.assertEqual(len(self.puts), 1)

    def test_chatter_pdfs_of_a_protected_task_are_locked_in_any_folder(self):
        att = self._attach(self.task, "Devis.pdf", plain_pdf())
        self._copy(self.task, att, "(Clients)/017 - Libre")
        self.assertTrue(opens_with(self.puts[0][1], self._password()))

    def test_a_folder_named_like_the_mandates_is_not_the_mandates(self):
        clear = plain_pdf()
        self.browser.root_upload_file("(Clients)/016 - OVI-bis", "Rapport.pdf",
                                      base64.b64encode(clear).decode())
        self.assertEqual(self.puts[0][1], clear)

    def test_chatter_pdfs_of_an_open_mandate_are_copied_as_they_are(self):
        clear = plain_pdf()
        att = self._attach(self.open_task, "Devis.pdf", clear)
        self._copy(self.open_task, att, "(Clients)/017 - Libre")
        self.assertEqual(self.puts[0][1], clear)

    def test_chatter_pdfs_of_another_record_are_copied_as_they_are(self):
        clear = plain_pdf()
        partner = self.env["res.partner"].create({"name": "Client", "email": "c@x.invalid"})
        att = self._attach(partner, "Devis.pdf", clear)
        self._copy(partner, att, "(Clients)/017 - Libre")
        self.assertEqual(self.puts[0][1], clear)

    def test_chatter_pdfs_copied_into_a_mandates_folder_are_locked(self):
        partner = self.env["res.partner"].create({"name": "Client", "email": "c@x.invalid"})
        att = self._attach(partner, "Devis.pdf", plain_pdf())
        self._copy(partner, att)
        self.assertTrue(opens_with(self.puts[0][1], self._password()))

    def test_the_copy_guard_does_not_outlive_the_copy(self):
        att = self._attach(self.task, "Devis.pdf", plain_pdf())
        self._copy(self.task, att)
        self.assertIsNone(bridge._COPY.get())
        clear = plain_pdf()
        open_att = self._attach(self.open_task, "Libre.pdf", clear)
        self._copy(self.open_task, open_att, "(Clients)/017 - Libre")
        self.assertEqual(self.puts[-1][1], clear)
