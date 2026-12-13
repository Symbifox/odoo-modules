import base64
import hashlib
import io
import itertools
import json
import zipfile
from contextlib import ExitStack
from unittest.mock import patch

from odoo.tests import TransactionCase, tagged

from odoo.addons.bf_document_export_nextcloud.tests.test_nextcloud_target import (
    FakeNextcloud,
)
from odoo.addons.bf_document_protection_nextcloud.tests.common import (
    BROKEN_PDF,
    is_encrypted,
    notes,
    opens_with,
    plain_pdf,
)

ROOT = "/Copie publiée/Politiques et procédures"


@tagged("post_install", "-at_install")
class TestProtectedExportDeposit(TransactionCase):
    """The copy of the registry on Nextcloud carries a protected mandate's
    documents locked, and is written again when the protection changes."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.config = cls.env["nextcloud.document.config"].create({
            "name": "Nextcloud de dépôt",
            "nextcloud_base_url": "https://nextcloud.example.com",
            "webdav_path": "/remote.php/dav/files/",
            "nextcloud_user": "depot",
        })
        cls.Config = type(cls.config)
        cls.nc_type = cls.env.ref("bf_document_protection_nextcloud.document_type_nextcloud_deposit")
        cls.default_type = cls.env.ref("bf_document_protection.document_type_default")
        cls.doc_type = cls.env["project.document.type"].create(
            {"name": "Procédure protégée", "code": "T_PROT_PROC", "is_internal": True})
        cls.template = cls.env.ref("bf_document_export.template_pyramid").copy({
            "code": "T_PROT_DEPOT", "name": "Dépôt protégé", "lang": "en_US",
            "nc_config_id": cls.config.id, "nc_target_path": "/Copie publiée",
            "nc_source_folders": "/Sources", "user_id": cls.env.ref("base.user_admin").id,
            "archives_mode": "superseded",
        })
        cls.template.folder_ids.filtered(lambda f: f.name == "02 - Procédures").type_codes = "T_PROT_PROC"
        cls.mandate = cls.env["project.project"].create({"name": "Mandat protégé"})
        cls.other = cls.env["project.project"].create({"name": "Mandat ouvert"})
        cls.secret = cls._document("PRO-971", "Plan confidentiel", cls.mandate)
        cls.public = cls._document("PRO-972", "Plan ouvert", cls.other)
        cls.template.excluded_type_ids = cls.env["project.document.type"].search(
            [("id", "!=", cls.doc_type.id)])

    @classmethod
    def _document(cls, code, name, project, versions=("1.0",)):
        document = cls.env["project.document"].create({
            "name": name, "code": code, "type_id": cls.doc_type.id, "body_source": "internal",
            "project_id": project.id,
        })
        cls.env["project.document.section"].create({
            "document_id": document.id, "code": "OBJECTIF", "name": "Objectif",
            "content": f"<p>Corps de {code}.</p>",
        })
        for index, number in enumerate(versions):
            if index:
                document.section_ids[:1].content = f"<p>Corps de {code}, {number}.</p>"
            cls.env["project.document.version"].create({
                "document_id": document.id, "version_number": number, "change_type": "major",
                "effective_date": "2026-10-01",
            }).action_release()
        document.state = "active"
        return document

    def _protect(self, on=True):
        self.mandate.bf_doc_protected = on

    def _export(self, nc, template=None):
        template = template or self.template
        run = self.env["bf.document.export.run"].create({
            "template_id": template.id, "user_id": template.user_id.id, "trigger": "manual",
        })
        Report = type(self.env["ir.actions.report"])
        counter = itertools.count()

        def render(report_self, report_ref, res_ids=None, data=None):
            # A real PDF, different at every render (a PDF stamps its creation time).
            return plain_pdf(f"{report_ref} {res_ids} {next(counter)}"), "pdf"

        with ExitStack() as stack:
            stack.enter_context(patch.object(Report, "_render_qweb_pdf", render))
            stack.enter_context(patch.object(self.Config, "_get_auth", return_value=("depot", "x")))
            stack.enter_context(patch.object(self.Config, "_webdav_mkcol", side_effect=nc.mkcol))
            stack.enter_context(patch.object(self.Config, "_webdav_propfind", side_effect=nc.propfind))
            stack.enter_context(patch.object(self.Config, "_bf_webdav_put", side_effect=nc.put))
            stack.enter_context(patch.object(self.Config, "_webdav_get", side_effect=nc.get))
            stack.enter_context(patch.object(self.Config, "_bf_webdav_move", side_effect=nc.move))
            run._execute()
        self.assertEqual(run.state, "done", run.log)
        return run

    def _remote(self, nc, code, archive=False):
        return next(p for p in nc.files if f"/{code} - " in p and ("/99 - " in p) == archive)

    def _password(self):
        return self.mandate._bf_doc_password_for(self.nc_type)

    def test_a_protected_mandates_pdf_lands_locked_the_others_in_clear(self):
        self._protect()
        nc = FakeNextcloud()
        run = self._export(nc)
        self.assertEqual(run.delivery_state, "done", run.delivery_log)
        locked = nc.files[self._remote(nc, "PRO-971")][0]
        self.assertTrue(opens_with(locked, self._password()))
        self.assertFalse(opens_with(locked, "wrong-password-1"))
        self.assertFalse(is_encrypted(nc.files[self._remote(nc, "PRO-972")][0]))
        self.assertIn("PRO-971", run.delivery_log)
        # The ZIP kept in Odoo is the export as built: in clear.
        archive = zipfile.ZipFile(io.BytesIO(run.attachment_id.raw))
        kept = next(n for n in archive.namelist() if "/PRO-971 - " in n and n.endswith(".pdf"))
        self.assertFalse(is_encrypted(archive.read(kept)))

    def test_turning_protection_on_writes_a_locked_copy(self):
        # Finding M3: the fingerprint ignored the protection, the clear copy stayed.
        nc = FakeNextcloud()
        self._export(nc)
        path = self._remote(nc, "PRO-971")
        self.assertFalse(is_encrypted(nc.files[path][0]))
        self._protect()
        nc.puts.clear()
        self._export(nc)
        self.assertIn(path, nc.puts)
        self.assertTrue(opens_with(nc.files[path][0], self._password()))
        self.assertNotIn(self._remote(nc, "PRO-972"), nc.puts, "an open mandate is not written again")

    def test_an_unchanged_protected_document_is_not_written_again(self):
        self._protect()
        nc = FakeNextcloud()
        self._export(nc)
        path = self._remote(nc, "PRO-971")
        nc.puts.clear()
        run = self._export(nc)
        self.assertNotIn(path, nc.puts, "new locked bytes, same document: not written again")
        self.assertEqual(run.delivery_state, "done", run.delivery_log)
        manifest = json.loads(nc.files[f"{ROOT}/manifest.json"][0])
        entry = next(d for d in manifest["documents"] if d["code"] == "PRO-971")
        self.assertEqual(entry["sha256"], hashlib.sha256(nc.files[path][0]).hexdigest())

    def test_a_renewed_password_writes_the_document_again(self):
        self._protect()
        nc = FakeNextcloud()
        self._export(nc)
        old = self._password()
        path = self._remote(nc, "PRO-971")
        self.mandate.action_bf_doc_renew_password()
        nc.puts.clear()
        self._export(nc)
        self.assertIn(path, nc.puts)
        self.assertTrue(opens_with(nc.files[path][0], self._password()))
        self.assertFalse(opens_with(nc.files[path][0], old))

    def test_turning_protection_off_writes_it_in_clear_again(self):
        self._protect()
        nc = FakeNextcloud()
        self._export(nc)
        path = self._remote(nc, "PRO-971")
        self._protect(False)
        nc.puts.clear()
        self._export(nc)
        self.assertIn(path, nc.puts)
        self.assertFalse(is_encrypted(nc.files[path][0]))

    def test_archived_versions_are_locked_too(self):
        self._protect()
        revised = self._document("PRO-973", "Plan révisé", self.mandate, versions=("1.0", "2.0"))
        nc = FakeNextcloud()
        self._export(nc)
        archived = self._remote(nc, "PRO-973", archive=True)
        self.assertTrue(opens_with(nc.files[archived][0], self._password()))
        self.assertTrue(revised.exists())

    def test_an_external_pdf_is_locked_and_kept_stable(self):
        self._protect()
        document = self.env["project.document"].create({
            "name": "Contrat", "code": "PRO-974", "type_id": self.doc_type.id,
            "body_source": "external", "project_id": self.mandate.id,
        })
        attachment = self.env["ir.attachment"].create({
            "name": "Contrat.pdf", "raw": plain_pdf("Contrat"), "res_model": "project.document",
            "res_id": document.id,
        })
        self.env["project.document.version"].create({
            "document_id": document.id, "version_number": "1.0", "change_type": "major",
            "effective_date": "2026-10-01", "attachment_id": attachment.id,
        }).action_release()
        document.state = "active"
        nc = FakeNextcloud()
        self._export(nc)
        path = self._remote(nc, "PRO-974")
        self.assertTrue(opens_with(nc.files[path][0], self._password()))
        nc.puts.clear()
        self._export(nc)
        self.assertNotIn(path, nc.puts, "a raw file of the same content is not written again")

    def test_the_documents_text_is_not_deposited(self):
        # Sections in HTML and the record in JSON carry the
        # whole text of the document, next to its locked PDF.
        self._protect()
        template = self.template.copy({
            "code": "T_PROT_SECTIONS", "include_sections": True, "include_record": True,
            "nc_target_path": "/Copie sections", "user_id": self.template.user_id.id,
        })
        nc = FakeNextcloud()
        run = self._export(nc, template)
        mine = [p for p in nc.files if "PRO-971" in p]
        self.assertTrue(mine)
        self.assertFalse([p for p in mine if p.endswith((".html", ".json"))], mine)
        self.assertFalse([d for d, _e in nc.files.values() if b"Corps de PRO-971" in d])
        self.assertTrue([p for p in nc.files if "PRO-972" in p and p.endswith(".html")],
                        "an open mandate's text is deposited as before")
        # In the language of the export's user: English or French.
        self.assertRegex(run.delivery_log, r"2 (files|fichiers) .*(not deposited|non déposés)")
        self.assertFalse(notes(self.secret, "Nextcloud"))

    def test_a_word_body_lands_as_it_is_with_one_note(self):
        self._protect()
        document = self.env["project.document"].create({
            "name": "Entente", "code": "PRO-975", "type_id": self.doc_type.id,
            "body_source": "external", "project_id": self.mandate.id,
        })
        attachment = self.env["ir.attachment"].create({
            "name": "Entente.docx", "raw": b"PK\x03\x04 entente", "res_model": "project.document",
            "res_id": document.id,
        })
        self.env["project.document.version"].create({
            "document_id": document.id, "version_number": "1.0", "change_type": "major",
            "effective_date": "2026-10-01", "attachment_id": attachment.id,
        }).action_release()
        document.state = "active"
        nc = FakeNextcloud()
        self._export(nc)
        path = self._remote(nc, "PRO-975")
        self.assertEqual(nc.files[path][0], b"PK\x03\x04 entente")
        self.assertEqual(len(notes(document, "Nextcloud")), 1)
        self._export(nc)
        self.assertEqual(len(notes(document, "Nextcloud")), 1, "unchanged: no second note")

    def test_without_the_nextcloud_type_the_default_type_protects(self):
        self._protect()
        self.nc_type.active = False
        nc = FakeNextcloud()
        self._export(nc)
        locked = nc.files[self._remote(nc, "PRO-971")][0]
        self.assertTrue(opens_with(locked, self.mandate._bf_doc_password_for(self.default_type)))

    def test_restrictions_without_password_are_not_called_locked(self):
        self._protect()
        self.nc_type.write({"encrypt": False, "allow_copy": False})
        run = self._export(FakeNextcloud())
        self.assertNotIn("PRO-971", run.delivery_log)

    def test_a_selection_is_not_protected_for_nothing(self):
        self._protect()
        Run = type(self.env["bf.document.export.run"])
        calls = []
        original = Run._bf_nc_protect_archive

        def spy(run, content, manifest):
            calls.append(run.id)
            return original(run, content, manifest)

        with patch.object(Run, "_bf_nc_protect_archive", spy):
            run = self.env["bf.document.export.run"].create({
                "template_id": self.template.id, "user_id": self.template.user_id.id,
                "trigger": "manual", "document_ids": [(6, 0, self.secret.ids)],
            })
            run._execute()
        self.assertEqual(run.state, "done", run.log)
        self.assertEqual(calls, [], "a selection is not deposited: nothing to protect")

    def test_an_unreadable_pdf_withholds_the_document_and_keeps_its_copy(self):
        self._protect()
        nc = FakeNextcloud()
        self._export(nc)
        path = self._remote(nc, "PRO-971")
        before = nc.files[path][0]
        Protection = type(self.env["bf.document.protection"])
        original = Protection._bf_nc_protect_file

        def broken(protection, name, content, mimetype, plan):
            return original(protection, name, BROKEN_PDF if "PRO-971" in name else content, mimetype, plan)

        self.secret.section_ids[:1].content = "<p>Révisé.</p>"
        self.env["project.document.version"].create({
            "document_id": self.secret.id, "version_number": "1.1", "change_type": "minor",
            "effective_date": "2026-10-02",
        }).action_release()
        nc.puts.clear()
        with patch.object(Protection, "_bf_nc_protect_file", broken):
            run = self._export(nc)
        self.assertFalse([p for p in nc.puts if "PRO-971" in p])
        self.assertEqual(nc.files[path][0], before, "what Nextcloud holds is kept")
        self.assertFalse([m for m in nc.moves if "PRO-971" in m[0]], "not moved to the archives")
        self.assertEqual(run.delivery_state, "partial")
        self.assertIn("PRO-971", run.delivery_log)

    def test_without_a_document_type_the_document_is_withheld(self):
        self._protect()
        (self.nc_type | self.default_type).active = False
        nc = FakeNextcloud()
        run = self._export(nc)
        self.assertFalse([p for p in nc.files if "PRO-971" in p])
        self.assertTrue([p for p in nc.files if "PRO-972" in p], "the others are deposited")
        self.assertEqual(run.delivery_state, "partial")

    def test_a_document_of_two_protected_mandates_is_withheld(self):
        self._protect()
        other = self.env["project.project"].create({"name": "Autre mandat", "bf_doc_protected": True})
        matrix = self.env["project.knowledge.matrix"].create({"name": "Matrice", "project_id": other.id})
        self.secret.matrix_id = matrix
        nc = FakeNextcloud()
        run = self._export(nc)
        self.assertFalse([p for p in nc.files if "PRO-971" in p])
        self.assertEqual(run.delivery_state, "partial")

    def test_a_failing_report_keeps_the_deposits_file_states(self):
        # Rolled back, the states would never again
        # recognise the locked copies on Nextcloud.
        self._protect()
        Run = type(self.env["bf.document.export.run"])
        nc = FakeNextcloud()
        with patch.object(Run, "_bf_nc_after_deposit", side_effect=RuntimeError("note")):
            self._export(nc)
        path = self._remote(nc, "PRO-971")
        states = self.env["bf.document.export.nc.file"].search(
            [("template_id", "=", self.template.id), ("path", "like", "PRO-971")])
        self.assertTrue(states)
        self.assertEqual(set(states.mapped("state")), {"present"})
        nc.puts.clear()
        self._export(nc)
        self.assertNotIn(path, nc.puts, "recognised: not written again")

    def test_an_export_that_names_no_owner_deposits_nothing_of_a_protected_mandate(self):
        self._protect()
        Template = type(self.template)
        original = Template._build_archive

        def old_export(template, documents, run=None):
            content, manifest = original(template, documents, run=run)
            manifest.pop("owners")
            return content, manifest

        nc = FakeNextcloud()
        with patch.object(Template, "_build_archive", old_export):
            run = self._export(nc)
        self.assertEqual(run.delivery_state, "failed")
        self.assertFalse(nc.puts)

    def test_without_a_protected_mandate_the_archive_goes_as_it_is(self):
        Run = type(self.env["bf.document.export.run"])
        seen = []
        original = Run._bf_nc_protect_archive

        def spy(run, content, manifest):
            result = original(run, content, manifest)
            seen.append((content, result[0], result[2]))
            return result

        nc = FakeNextcloud()
        with patch.object(Run, "_bf_nc_protect_archive", spy):
            self._export(nc)
        self.assertEqual(len(seen), 1)
        self.assertIs(seen[0][1], seen[0][0], "the same bytes, untouched")
        self.assertIsNone(seen[0][2])

    def test_a_template_without_nextcloud_is_not_touched(self):
        self._protect()
        template = self.template.copy({"code": "T_PROT_ZIP", "nc_config_id": False,
                                       "user_id": self.template.user_id.id})
        run = self._export(FakeNextcloud(), template)
        archive = zipfile.ZipFile(io.BytesIO(base64.b64decode(run.attachment_id.datas)))
        kept = next(n for n in archive.namelist() if "/PRO-971 - " in n and n.endswith(".pdf"))
        self.assertFalse(is_encrypted(archive.read(kept)))
        self.assertEqual(run.delivery_state, "none")
