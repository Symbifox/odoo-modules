import base64
from unittest.mock import MagicMock, patch

from odoo.exceptions import UserError, ValidationError
from odoo.tests import Form, TransactionCase, tagged

from ..models.nc_tools import guarding_puts, put_guard
from .common import (
    BROKEN_PDF,
    is_encrypted,
    locked_pdf,
    notes,
    opens_with,
    owner_restricted_pdf,
    plain_pdf,
    signed_pdf,
)


def _response(status=201):
    resp = MagicMock()
    resp.status_code = status
    resp.text = ""
    resp.headers = {}
    return resp


@tagged("post_install", "-at_install")
class NextcloudDepositCase(TransactionCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.Type = cls.env["bf.document.protection.type"]
        cls.default_type = cls.env.ref("bf_document_protection.document_type_default")
        cls.nc_type = cls.env.ref("bf_document_protection_nextcloud.document_type_nextcloud_deposit")
        cls.protected = cls.env["project.project"].create(
            {"name": "Mandate Alpha", "bf_doc_protected": True}
        )
        cls.open_project = cls.env["project.project"].create({"name": "Mandate Open"})
        cls.config = cls.env["nextcloud.document.config"].create({
            "name": "Essai",
            "nextcloud_base_url": "https://nextcloud.example.com",
            "webdav_path": "/remote.php/dav/files/",
            "nextcloud_user": "depot",
        })
        cls.Config = type(cls.config)
        doc_type = cls.env["project.document.type"].create(
            {"name": "Nextcloud test type", "code": "T_NC_PROT", "is_internal": True}
        )
        cls.doc = cls.env["project.document"].create({
            "name": "Plan", "code": "NC-PROT-1", "type_id": doc_type.id,
            "project_id": cls.protected.id,
        })
        cls.open_doc = cls.env["project.document"].create({
            "name": "Plan ouvert", "code": "NC-OPEN-1", "type_id": doc_type.id,
            "project_id": cls.open_project.id,
        })

    def setUp(self):
        super().setUp()
        self.puts = []

        def put(url, data=None, **kwargs):
            self.puts.append((url, data))
            return _response(201)

        for target, kwargs in (
            ("requests.put", {"side_effect": put}),
            ("requests.request", {"return_value": _response(201)}),
        ):
            patcher = patch(target, **kwargs)
            patcher.start()
            self.addCleanup(patcher.stop)
        patcher = patch.object(self.Config, "_get_auth", return_value=("depot", "x"))
        patcher.start()
        self.addCleanup(patcher.stop)
        patcher = patch.object(self.Config, "_webdav_propfind", return_value=[])
        patcher.start()
        self.addCleanup(patcher.stop)

    def _upload(self, document, name, data):
        wizard = self.env["document.nc.upload.wizard"].create({
            "document_id": document.id,
            "nc_config_id": self.config.id,
            "nc_file_path": f"/Docs/{name}",
            "file_data": base64.b64encode(data),
            "file_name": name,
            "version_number": "1.0",
        })
        return wizard.action_upload()

    def _password(self):
        return self.protected._bf_doc_password_for(self.nc_type)


class TestUploadWizard(NextcloudDepositCase):
    def test_a_pdf_of_a_protected_mandate_lands_locked(self):
        clear = plain_pdf("Version 1")
        self._upload(self.doc, "Plan.pdf", clear)
        self.assertEqual(len(self.puts), 1)
        sent = self.puts[0][1]
        self.assertTrue(opens_with(sent, self._password()))
        self.assertFalse(opens_with(sent, "wrong-password-1"))
        version = self.doc.version_ids[-1:]
        self.assertEqual(version.attachment_id.raw, clear, "the copy kept in Odoo stays in clear")

    def test_a_pdf_of_an_open_mandate_lands_as_it_is(self):
        clear = plain_pdf("Open")
        self._upload(self.open_doc, "Plan.pdf", clear)
        self.assertEqual(self.puts[0][1], clear)

    def test_a_file_that_is_not_a_pdf_lands_as_it_is_with_a_note(self):
        data = b"PK\x03\x04 not really a docx"
        wizard = self.env["document.nc.upload.wizard"].create({
            "document_id": self.doc.id, "nc_config_id": self.config.id,
            "nc_file_path": "/Docs/Plan final.docx", "file_data": base64.b64encode(data),
            "file_name": "brouillon.docx", "version_number": "1.0",
        })
        wizard.action_upload()
        self.assertEqual(self.puts[0][1], data)
        self.assertEqual(len(notes(self.doc, "Plan final.docx")), 1, "named as on Nextcloud")

    def test_a_signed_pdf_lands_as_it_is_with_a_note(self):
        data = signed_pdf()
        self._upload(self.doc, "Entente.pdf", data)
        self.assertEqual(self.puts[0][1], data)
        self.assertEqual(len(notes(self.doc, "Entente.pdf")), 1)

    def test_a_pdf_someone_locked_lands_as_it_is_without_a_note(self):
        data = locked_pdf()
        self._upload(self.doc, "Verrou.pdf", data)
        self.assertEqual(self.puts[0][1], data)
        self.assertFalse(notes(self.doc, "Verrou.pdf"))

    def test_an_unreadable_pdf_is_not_uploaded(self):
        with self.assertRaises(UserError):
            self._upload(self.doc, "Casse.pdf", BROKEN_PDF)
        self.assertFalse(self.puts)

    def test_without_a_document_type_nothing_is_uploaded(self):
        (self.nc_type | self.default_type).active = False
        with self.assertRaises(UserError):
            self._upload(self.doc, "Plan.pdf", plain_pdf())
        self.assertFalse(self.puts)

    def test_the_type_password_wins(self):
        self.env["bf.document.password"].create({
            "project_id": self.protected.id, "type_id": self.nc_type.id,
            "password": "deposit-only-pass",
        })
        self._upload(self.doc, "Plan.pdf", plain_pdf())
        self.assertTrue(opens_with(self.puts[0][1], "deposit-only-pass"))
        self.assertFalse(opens_with(self.puts[0][1], self.protected.bf_doc_password))

    def test_the_guard_does_not_outlive_the_upload(self):
        with self.assertRaises(UserError):
            self._upload(self.doc, "Casse.pdf", BROKEN_PDF)
        self.assertIsNone(put_guard())
        clear = plain_pdf()
        self.config._webdav_put("/Docs/x.pdf", clear, "application/pdf")
        self.assertEqual(self.puts[-1][1], clear)

    def test_a_guard_that_raises_sends_nothing(self):
        def guard(path, content, content_type):
            raise UserError("no")

        with guarding_puts(guard), self.assertRaises(UserError):
            self.config._webdav_put("/Docs/x.pdf", b"x", "application/pdf")
        self.assertFalse(self.puts)


    def test_a_pdf_is_judged_by_its_name_on_nextcloud(self):
        # A local name says « html », Nextcloud gets « Plan.pdf ».
        wizard = self.env["document.nc.upload.wizard"].create({
            "document_id": self.doc.id, "nc_config_id": self.config.id,
            "nc_file_path": "/Docs/Plan.pdf", "file_data": base64.b64encode(plain_pdf()),
            "file_name": "facture.html", "version_number": "1.0",
        })
        wizard.action_upload()
        self.assertTrue(opens_with(self.puts[0][1], self._password()))

    def test_a_pdf_under_another_name_is_still_locked(self):
        self._upload(self.doc, "Plan.html", plain_pdf())
        self.assertTrue(opens_with(self.puts[0][1], self._password()))
        self.assertFalse(notes(self.doc, "Plan.html"))

    def test_text_quoting_a_pdf_header_stays_text(self):
        data = b"Notes: a PDF starts with %PDF-1.7, nothing more."
        self._upload(self.doc, "Notes.txt", data)
        self.assertEqual(self.puts[0][1], data)
        self.assertEqual(len(notes(self.doc, "Notes.txt")), 1)

    def test_the_guard_protects_only_the_wizards_file(self):
        def nested(path):
            self.config._webdav_put("/Ailleurs/x.pdf", plain_pdf(), "application/pdf")

        with patch.object(self.Config, "_webdav_mkcol", side_effect=nested):
            self._upload(self.doc, "Plan.pdf", plain_pdf())
        self.assertEqual([url.rsplit("/", 1)[1] for url, _data in self.puts], ["Plan.pdf"])


    def test_a_signed_pdf_behind_an_owner_password_keeps_its_signature(self):
        # Re-encrypting would break the signature.
        data = signed_pdf(owner_restricted_pdf(), "owner-x")
        self._upload(self.doc, "Certifié.pdf", data)
        self.assertEqual(self.puts[0][1], data)
        self.assertEqual(len(notes(self.doc, "Certifié.pdf")), 1)

    def test_a_restricted_pdf_without_signature_is_locked(self):
        self._upload(self.doc, "Restreint.pdf", owner_restricted_pdf())
        self.assertTrue(opens_with(self.puts[0][1], self._password()))

    def test_an_open_document_written_in_a_mandates_folder_is_locked(self):
        # The path is typed in the wizard.
        self.protected.nc_documents_folder = "/Mandats/Alpha"
        wizard = self.env["document.nc.upload.wizard"].create({
            "document_id": self.open_doc.id, "nc_config_id": self.config.id,
            "nc_file_path": "/Mandats/Alpha/Plan.pdf", "file_data": base64.b64encode(plain_pdf()),
            "file_name": "Plan.pdf", "version_number": "1.0",
        })
        wizard.action_upload()
        self.assertTrue(opens_with(self.puts[0][1], self._password()))


class TestFolderMandate(NextcloudDepositCase):
    """Which protected mandate a Nextcloud path belongs to."""

    def _mandate(self, path):
        return self.env["bf.document.protection"]._bf_nc_folder_mandate(path)

    def test_the_mandates_folder_and_below(self):
        self.protected.nc_documents_folder = "/Clients/Alpha"
        self.assertEqual(self._mandate("/Clients/Alpha/x.pdf"), self.protected)
        self.assertEqual(self._mandate("/Clients/Alpha/a/b/x.pdf"), self.protected)
        self.assertFalse(self._mandate("/Clients/Alpha-bis/x.pdf"))
        self.assertFalse(self._mandate("/Clients/x.pdf"))

    def test_a_folder_typed_without_its_slash(self):
        self.protected.nc_documents_folder = "Clients/Alpha"
        self.assertEqual(self._mandate("/Clients/Alpha/x.pdf"), self.protected)

    def test_an_open_project_with_its_own_subfolder_stays_open(self):
        self.protected.nc_documents_folder = "/Clients/Alpha"
        self.open_project.nc_documents_folder = "/Clients/Alpha/Ouvert"
        self.assertFalse(self._mandate("/Clients/Alpha/Ouvert/x.pdf"))
        self.assertEqual(self._mandate("/Clients/Alpha/Autre/x.pdf"), self.protected)

    def test_a_shared_folder_takes_the_protected_mandate(self):
        self.protected.nc_documents_folder = "/Clients/Alpha"
        self.open_project.nc_documents_folder = "/Clients/Alpha"
        self.assertEqual(self._mandate("/Clients/Alpha/x.pdf"), self.protected)

    def test_an_archived_protected_mandate_still_guards_its_folder(self):
        # Archiving does not lift the guard.
        self.protected.nc_documents_folder = "/Clients/Alpha"
        self.protected.active = False
        self.assertEqual(self._mandate("/Clients/Alpha/x.pdf"), self.protected)
        # An active project with its own subfolder still deposits in clear.
        self.open_project.nc_documents_folder = "/Clients/Alpha/Ouvert"
        self.assertFalse(self._mandate("/Clients/Alpha/Ouvert/x.pdf"))

    def test_an_active_protected_mandate_takes_the_folder_from_an_archived_one(self):
        self.protected.nc_documents_folder = "/Clients/Alpha"
        self.protected.active = False
        newer = self.env["project.project"].create(
            {"name": "Mandate Gamma", "bf_doc_protected": True, "nc_documents_folder": "/Clients/Alpha"}
        )
        self.assertEqual(self._mandate("/Clients/Alpha/x.pdf"), newer)

    def test_an_archived_open_project_does_not_count(self):
        self.protected.nc_documents_folder = "/Clients/Alpha"
        self.open_project.nc_documents_folder = "/Clients/Alpha/Ouvert"
        self.open_project.active = False
        self.assertEqual(self._mandate("/Clients/Alpha/Ouvert/x.pdf"), self.protected)

    def test_two_passwords_on_one_folder_send_nothing(self):
        self.protected.nc_documents_folder = "/Clients/Alpha"
        self.env["project.project"].create({
            "name": "Mandate Beta", "bf_doc_protected": True, "nc_documents_folder": "/Clients/Alpha",
        })
        with self.assertRaises(UserError):
            self._mandate("/Clients/Alpha/x.pdf")


class TestNextcloudType(NextcloudDepositCase):
    def test_one_type_for_nextcloud_deposits(self):
        with self.assertRaises(ValidationError):
            self.Type.create({"name": "Second", "nextcloud_deposits": True})

    def test_falls_back_on_the_default_type(self):
        self.assertEqual(self.Type._for_nextcloud_deposits(), self.nc_type)
        self.nc_type.active = False
        self.assertEqual(self.Type._for_nextcloud_deposits(), self.default_type)
        # An archived type is never used, whatever the context says.
        self.assertEqual(
            self.Type.with_context(active_test=False)._for_nextcloud_deposits(),
            self.default_type,
        )

    def test_the_shipped_type_locks_without_watermark_nor_restriction(self):
        self.assertTrue(self.nc_type.encrypt)
        self.assertFalse(self.nc_type.watermark)
        self.assertTrue(self.nc_type.allow_print and self.nc_type.allow_copy and self.nc_type.allow_modify)

    def test_the_type_views_show_the_flag(self):
        with Form(self.Type) as form:
            form.name = "Dépôt d'essai"
            form.nextcloud_deposits = False
        arch = self.Type.get_views([(False, "list")])["views"]["list"]["arch"]
        self.assertIn('name="nextcloud_deposits"', arch)

    def test_the_seal_needs_the_database_secret(self):
        Protection = self.env["bf.document.protection"]
        plan = Protection._bf_nc_plan(self.doc)
        self.env["ir.config_parameter"].sudo().set_param("database.secret", "")
        with self.assertRaises(UserError):
            Protection._bf_nc_seal(plan)

    def test_records_carrying_the_mandate_are_protected(self):
        # A version of the document, a project update,
        # a document whose matrix belongs to the mandate.
        Protection = self.env["bf.document.protection"]
        version = self.env["project.document.version"].create({
            "document_id": self.doc.id, "version_number": "9.0", "change_type": "major",
        })
        self.assertEqual(Protection._bf_nc_protected_record(version), version)
        update = self.env["project.update"].create(
            {"name": "Point", "project_id": self.protected.id, "status": "on_track"})
        self.assertEqual(Protection._bf_nc_protected_record(update), update)
        matrix = self.env["project.knowledge.matrix"].create(
            {"name": "Matrice protégée", "project_id": self.protected.id})
        loose = self.env["project.document"].create({
            "name": "Sans projet", "code": "NC-LOOSE-1", "type_id": self.doc.type_id.id,
            "matrix_id": matrix.id,
        })
        self.assertEqual(Protection._bf_nc_protected_record(loose), loose)
        self.assertEqual(Protection._bf_nc_plan(loose)[2], self._password())
        # The version of a matrix-only document, a
        # document filed under an open project whose matrix is the mandate's.
        loose_version = self.env["project.document.version"].create({
            "document_id": loose.id, "version_number": "1.0", "change_type": "major",
        })
        self.assertEqual(Protection._bf_nc_protected_record(loose_version), loose_version)
        filed = self.env["project.document"].create({
            "name": "Classé ailleurs", "code": "NC-FILED-1", "type_id": self.doc.type_id.id,
            "project_id": self.open_project.id, "matrix_id": matrix.id,
        })
        self.assertEqual(Protection._bf_nc_plan(filed)[2], self._password())
        other = self.env["project.project"].create({"name": "Mandate Gamma", "bf_doc_protected": True})
        filed.project_id = other
        with self.assertRaises(UserError):
            Protection._bf_nc_protected_record(filed)

    def test_the_seal_follows_the_protection(self):
        Protection = self.env["bf.document.protection"]
        plan = Protection._bf_nc_plan(self.doc)
        seal = Protection._bf_nc_seal(plan)
        self.assertEqual(seal, Protection._bf_nc_seal(Protection._bf_nc_plan(self.doc)))
        self.protected.action_bf_doc_renew_password()
        renewed = Protection._bf_nc_seal(Protection._bf_nc_plan(self.doc))
        self.assertNotEqual(seal, renewed)
        self.nc_type.allow_copy = False
        self.assertNotEqual(renewed, Protection._bf_nc_seal(Protection._bf_nc_plan(self.doc)))
        self.assertEqual(Protection._bf_nc_seal(None), "")

    def test_only_mandate_records_are_protected(self):
        Protection = self.env["bf.document.protection"]
        task = self.env["project.task"].create({"name": "T", "project_id": self.protected.id})
        self.assertEqual(Protection._bf_nc_protected_record(task), task)
        self.assertEqual(Protection._bf_nc_protected_record(self.doc), self.doc)
        self.assertIsNone(Protection._bf_nc_protected_record(self.open_doc))
        self.assertIsNone(Protection._bf_nc_protected_record(self.env.user.partner_id))
        self.assertIsNone(Protection._bf_nc_protected_record(self.env["project.task"]))

    def test_a_pdf_is_encrypted_only_once(self):
        Protection = self.env["bf.document.protection"]
        plan = Protection._bf_nc_plan(self.doc)
        state, out = Protection._bf_nc_protect_file("a.pdf", plain_pdf(), "", plan)
        self.assertEqual(state, "protected")
        self.assertTrue(is_encrypted(out))
        again, same = Protection._bf_nc_protect_file("a.pdf", out, "", plan)
        self.assertEqual((again, same), ("encrypted", out))
