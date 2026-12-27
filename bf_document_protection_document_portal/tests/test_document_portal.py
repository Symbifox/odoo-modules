from unittest.mock import patch

from odoo.tests import HttpCase, new_test_user, tagged

from odoo.addons.bf_document_protection_portal.tests.test_portal_files import (
    NOTE,
    _encrypted,
    _locked,
    _opens_with,
    _pdf,
    _signed,
)


@tagged("post_install", "-at_install")
class DocumentPortalCase(HttpCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.client_company = cls.env["res.partner"].create(
            {
                "name": "Client inc.",
                "is_company": True,
                "email": "client-inc@example.com",
            }
        )
        cls.portal_user = new_test_user(
            cls.env,
            login="portal_doc_essai",
            password="portal_doc_essai_pass",
            groups="base.group_portal",
        )
        cls.portal_user.partner_id.parent_id = cls.client_company
        cls.internal_user = new_test_user(
            cls.env,
            login="internal_doc_essai",
            password="internal_doc_essai_pass",
            groups="base.group_user,project.group_project_user",
        )
        cls.protected = cls.env["project.project"].create(
            {"name": "Mandate Policies", "bf_doc_protected": True}
        )
        cls.other_protected = cls.env["project.project"].create(
            {"name": "Mandate Elsewhere", "bf_doc_protected": True}
        )
        cls.open_project = cls.env["project.project"].create({"name": "Mandate Open"})
        cls.doc_type = cls.env["project.document.type"].create(
            {"name": "Policy", "code": "POL-E"}
        )

    def _distribution(
        self,
        raw,
        name="policy.pdf",
        mimetype="application/pdf",
        project=None,
        document_project=None,
        partner=None,
    ):
        document = self.env["project.document"].create(
            {
                "name": "Privacy policy",
                "code": f"PP-E-{self.env['project.document'].search_count([])}",
                "type_id": self.doc_type.id,
                "project_id": document_project.id if document_project else False,
            }
        )
        # A released version, as the "Distribute" button requires: since
        # bf_document_portal 18.0.1.1.0 the body of a version still in
        # preparation (the live draft) is never served on the portal.
        version = self.env["project.document.version"].create(
            {
                "document_id": document.id,
                "version_number": "1.0",
                "state": "released",
                "release_date": "2026-01-15",
            }
        )
        version.attachment_id = self.env["ir.attachment"].create(
            {
                "name": name,
                "raw": raw,
                "mimetype": mimetype,
                "res_model": "project.document.version",
                "res_id": version.id,
            }
        )
        distribution = self.env["project.document.distribution"].create(
            {
                "version_id": version.id,
                "partner_id": (partner or self.client_company).id,
                "project_id": project.id if project else False,
            }
        )
        distribution._portal_ensure_token()
        return distribution

    def _get(self, distribution, token=True):
        url = f"/my/documents/{distribution.id}/document"
        if token:
            url += f"?access_token={distribution.access_token}"
        return self.url_open(url, allow_redirects=False)

    def _notes(self, record):
        # Written by the request, on its own cursor: not in this cache yet.
        self.env.invalidate_all()
        return record.message_ids.filtered(
            lambda m: any(n in (m.body or "") for n in NOTE)
        )

    def test_pdf_of_a_protected_mandate_leaves_locked(self):
        pdf = _pdf("Policy")
        distribution = self._distribution(pdf, project=self.protected)
        response = self._get(distribution)
        self.assertEqual(response.status_code, 200)
        self.assertTrue(_opens_with(response.content, self.protected.bf_doc_password))
        self.assertFalse(_opens_with(response.content, ""))
        self.assertEqual(distribution.version_id.attachment_id.raw, pdf)

    def test_mandate_of_the_document_when_the_distribution_has_none(self):
        distribution = self._distribution(_pdf(), document_project=self.protected)
        content = self._get(distribution).content
        self.assertTrue(_opens_with(content, self.protected.bf_doc_password))

    def test_portal_user_gets_it_locked(self):
        distribution = self._distribution(_pdf(), project=self.protected)
        self.authenticate("portal_doc_essai", "portal_doc_essai_pass")
        # The portal reaches a distribution through its token (no access
        # rule gives it to portal users).
        response = self._get(distribution)
        self.assertEqual(response.status_code, 200)
        self.assertTrue(_opens_with(response.content, self.protected.bf_doc_password))

    def test_open_mandate_and_no_mandate_are_untouched(self):
        pdf = _pdf()
        self.assertEqual(
            self._get(self._distribution(pdf, project=self.open_project)).content, pdf
        )
        self.assertEqual(self._get(self._distribution(pdf)).content, pdf)

    def test_two_mandates_serve_nothing(self):
        distribution = self._distribution(
            _pdf(), project=self.protected, document_project=self.other_protected
        )
        response = self._get(distribution)
        self.assertNotEqual(response.status_code, 200)
        self.assertFalse(response.content.startswith(b"%PDF"))
        distribution = self._distribution(
            _pdf(), project=self.protected, document_project=self.open_project
        )
        self.assertFalse(self._get(distribution).content.startswith(b"%PDF"))

    def test_not_a_pdf_leaves_as_it_is_with_one_note(self):
        distribution = self._distribution(
            b"PK\x03\x04 docx",
            "policy.docx",
            "application/msword",
            project=self.protected,
        )
        self.assertEqual(self._get(distribution).content, b"PK\x03\x04 docx")
        self._get(distribution)
        notes = self._notes(distribution)
        self.assertEqual(len(notes), 1)
        self.assertIn("policy.docx", notes.body)

    def test_signed_pdf_leaves_as_it_is_with_a_note(self):
        signed = _signed()
        distribution = self._distribution(signed, project=self.protected)
        self.assertEqual(self._get(distribution).content, signed)
        self.assertEqual(len(self._notes(distribution)), 1)

    def test_pdf_already_locked_leaves_as_it_is(self):
        locked = _locked()
        distribution = self._distribution(locked, project=self.protected)
        self.assertEqual(self._get(distribution).content, locked)

    def test_internal_user_gets_the_document_as_stored(self):
        pdf = _pdf()
        distribution = self._distribution(pdf, project=self.protected)
        self.authenticate("internal_doc_essai", "internal_doc_essai_pass")
        self.assertFalse(_encrypted(self._get(distribution).content))

    def _page(self, distribution):
        url = f"/my/documents/{distribution.id}?access_token={distribution.access_token}"
        return self.url_open(url, allow_redirects=False)

    def test_the_body_of_a_protected_mandate_is_not_on_the_page(self):
        # The body
        # written in Odoo is not read in clear next to the locked PDF.
        Document = type(self.env["project.document"])
        witness = "CLAUSE-TEMOIN"

        def sections(document, *args, **kwargs):
            return [{"title": "Clause", "html": f"<p>{witness}</p>"}]

        cases = (
            ("protected", self.protected, None, False),
            ("open", self.open_project, None, True),
            ("internal", self.protected, ("internal_doc_essai", "internal_doc_essai_pass"), True),
        )
        with patch.object(Document, "_report_sections", sections):
            for label, project, login, shown in cases:
                with self.subTest(case=label):
                    distribution = self._distribution(_pdf(), project=project)
                    distribution.document_id.body_source = "internal"
                    if login:
                        self.authenticate(*login)
                    response = self._page(distribution)
                    self.assertEqual(response.status_code, 200)
                    self.assertEqual(witness in response.text, shown)
                    self.assertEqual("bfd-locked" in response.text, not shown)
                    self.assertIn("/document", response.text)

    def test_no_token_no_document(self):
        distribution = self._distribution(_pdf(), project=self.protected)
        response = self._get(distribution, token=False)
        self.assertIn(response.status_code, (302, 303))
