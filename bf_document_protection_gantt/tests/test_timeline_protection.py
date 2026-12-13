import base64
from datetime import date, datetime

from odoo.exceptions import UserError, ValidationError
from odoo.tests import HttpCase, TransactionCase, new_test_user, tagged

from .common import content, is_encrypted, opens_with, perms, plain_pdf

WRONG = "wrong-password-1"


class TimelineMixin:
    @classmethod
    def _setup_timelines(cls):
        cls.env.user.groups_id |= cls.env.ref("bf_gantt.group_bf_gantt_manager")
        cls.timeline_type = cls.env.ref(
            "bf_document_protection_gantt.document_type_timeline"
        )
        cls.default_type = cls.env.ref("bf_document_protection.document_type_default")
        cls.protected = cls.env["project.project"].create(
            {"name": "Mandate Alpha", "bf_doc_protected": True}
        )
        cls.open_project = cls.env["project.project"].create({"name": "Mandate Open"})
        for project in (cls.protected, cls.open_project):
            cls.env["project.task"].create(
                {
                    "name": f"Task of {project.name}",
                    "project_id": project.id,
                    "planned_date_begin": datetime(2026, 9, 7, 9, 0),  # noqa: DTZ001
                    "date_deadline": datetime(2026, 9, 25, 17, 0),  # noqa: DTZ001
                }
            )
        cls.plan = cls._plan("Plan Alpha", cls.protected)
        cls.open_plan = cls._plan("Plan Open", cls.open_project)
        cls.loose_plan = cls._plan("Plan Loose", None)

    @classmethod
    def _plan(cls, name, project):
        return cls.env["bf.gantt.plan"].create(
            {
                "name": name,
                "project_id": project.id if project else False,
                "item_ids": [
                    (
                        0,
                        0,
                        {
                            "name": f"Line of {name}",
                            "date_start": date(2026, 9, 7),
                            "date_end": date(2026, 9, 18),
                        },
                    )
                ],
            }
        )

    @property
    def password(self):
        return self.protected._bf_doc_password_for(self.timeline_type)


@tagged("post_install", "-at_install")
class TestTimelines(TimelineMixin, TransactionCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls._setup_timelines()

    def _download(self, kind, record, format_="pdf"):
        out = self.env["bf.gantt.export"].telecharger(kind, record.id, format_)
        return base64.b64decode(out["content"])

    def test_the_timeline_of_a_protected_project_is_locked(self):
        pdf = self._download("project", self.protected)
        self.assertTrue(opens_with(pdf, self.password))
        self.assertFalse(opens_with(pdf, WRONG))
        text = content(pdf, self.password)
        self.assertIn("Confidential", text)
        self.assertIn("Mandate Alpha", text)
        flags = perms(pdf)
        self.assertTrue(flags & 4)
        self.assertTrue(flags & 16)
        self.assertFalse(flags & 8)

    def test_a_plan_referencing_a_protected_project_is_locked(self):
        self.assertTrue(opens_with(self._download("plan", self.plan), self.password))

    def test_open_timelines_stay_in_clear(self):
        for kind, record in (
            ("project", self.open_project),
            ("plan", self.open_plan),
            ("plan", self.loose_plan),
        ):
            pdf = self._download(kind, record)
            self.assertTrue(pdf.startswith(b"%PDF"))
            self.assertFalse(is_encrypted(pdf), record.display_name)

    def test_other_formats_are_not_pdfs_and_leave_as_before(self):
        signatures = {
            "png": b"\x89PNG",
            "svg": b"<?xml",
            "xlsx": b"PK",
            "mspdi": b"<?xml",
        }
        for format_, signature in signatures.items():
            raw = self._download("project", self.protected, format_)
            self.assertTrue(raw.startswith(signature), format_)

    def test_the_attachment_on_the_record_is_locked(self):
        for kind, record in (("project", self.protected), ("plan", self.plan)):
            out = self.env["bf.gantt.export"].joindre(kind, record.id, "pdf")
            raw = self.env["ir.attachment"].browse(out["attachment_id"]).raw
            self.assertTrue(opens_with(raw, self.password), kind)

    def test_a_project_user_gets_the_locked_timeline(self):
        user = new_test_user(
            self.env,
            login="protection_gantt_user",
            groups="base.group_user,project.group_project_user",
        )
        out = (
            self.env["bf.gantt.export"]
            .with_user(user)
            .telecharger("project", self.protected.id, "pdf")
        )
        self.assertTrue(opens_with(base64.b64decode(out["content"]), self.password))

    def test_the_timeline_type_decides_and_its_password_applies(self):
        self.env["bf.document.password"].create(
            {
                "project_id": self.protected.id,
                "type_id": self.timeline_type.id,
                "password": "timeline-only-pass",
            }
        )
        pdf = self._download("project", self.protected)
        self.assertTrue(opens_with(pdf, "timeline-only-pass"))
        self.assertFalse(opens_with(pdf, self.protected.sudo().bf_doc_password))

    def test_without_a_timeline_type_the_default_type_applies(self):
        self.env["bf.document.password"].create(
            {
                "project_id": self.protected.id,
                "type_id": self.default_type.id,
                "password": "default-only-pass",
            }
        )
        self.timeline_type.active = False
        out = (
            self.env["bf.gantt.export"]
            .with_context(active_test=False)
            .telecharger("project", self.protected.id, "pdf")
        )
        self.assertTrue(
            opens_with(base64.b64decode(out["content"]), "default-only-pass")
        )

    def test_no_type_left_refuses_and_attaches_nothing(self):
        (self.timeline_type | self.default_type).write({"active": False})
        before = self.env["ir.attachment"].search_count(
            [("res_model", "=", "project.project")]
        )
        with self.assertRaises(UserError):
            self._download("project", self.protected)
        with self.assertRaises(UserError):
            self.env["bf.gantt.export"].joindre("project", self.protected.id, "pdf")
        self.assertEqual(
            self.env["ir.attachment"].search_count(
                [("res_model", "=", "project.project")]
            ),
            before,
        )
        self.assertFalse(is_encrypted(self._download("project", self.open_project)))

    def test_a_type_that_protects_nothing_leaves_the_timeline_in_clear(self):
        self.timeline_type.write(
            {"encrypt": False, "watermark": False, "allow_modify": True}
        )
        self.assertFalse(is_encrypted(self._download("project", self.protected)))

    def test_only_one_active_type_protects_timelines(self):
        with self.assertRaises(ValidationError):
            self.env["bf.document.protection.type"].create(
                {"name": "Second", "timelines": True}
            )

    def test_a_payload_without_source_is_refused_when_a_mandate_is_protected(
        self,
    ):
        export = self.env["bf.gantt.export"]
        payload = self.env["bf.gantt.source"].get_echeancier(
            "project", self.open_project.id
        )
        for source in (
            None,
            {},
            {"model": "res.partner", "id": 1},
            {"model": "project.project", "id": True},
        ):
            forged = dict(payload)
            if source is None:
                forged.pop("source", None)
            else:
                forged["source"] = source
            with self.assertRaises(UserError, msg=repr(source)):
                export._rendre(forged, "pdf")
            # Not a PDF: unchanged.
            self.assertTrue(export._rendre(forged, "png")[0].startswith(b"\x89PNG"))
        # Every protected mandate archived: still one, still refused.
        protected = (
            self.env["project.project"].sudo().search([("bf_doc_protected", "=", True)])
        )
        protected.write({"active": False})
        forged = dict(payload)
        forged.pop("source", None)
        with self.assertRaises(UserError):
            export._rendre(forged, "pdf")
        protected.write({"active": True})
        # No protected mandate at all: nothing to tell apart, the PDF is drawn.
        self.env["project.project"].sudo().search(
            [("bf_doc_protected", "=", True)]
        ).write({"bf_doc_protected": False})
        forged = dict(payload)
        forged.pop("source", None)
        self.assertFalse(is_encrypted(export._rendre(forged, "pdf")[0]))

    def test_a_pdf_sent_from_a_plan_of_a_protected_mandate_is_locked(self):
        raw = plain_pdf()
        for plan, locked in (
            (self.plan, True),
            (self.open_plan, False),
            (self.loose_plan, False),
        ):
            attachment = self.env["ir.attachment"].create(
                {"name": "timeline.pdf", "datas": base64.b64encode(raw)}
            )
            mail = self.env["mail.mail"].create(
                {
                    "model": "bf.gantt.plan",
                    "res_id": plan.id,
                    "subject": "Timeline",
                    "body_html": "<p>Here.</p>",
                    "email_to": "client@example.com",
                    "attachment_ids": [(6, 0, attachment.ids)],
                }
            )
            sent = mail._prepare_outgoing_list()[0]["attachments"][0][1]
            if locked:
                mail_type = self.env[
                    "bf.document.protection.type"
                ]._for_mail_attachments()
                self.assertTrue(
                    opens_with(sent, self.protected._bf_doc_password_for(mail_type))
                )
            else:
                self.assertEqual(sent, raw, plan.name)


@tagged("post_install", "-at_install")
class TestTimelinePortal(TimelineMixin, HttpCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls._setup_timelines()

    def _file(self, kind, record, token):
        return self.url_open(
            f"/mon/echeancier/{kind}/{record.id}/pdf?access_token={token}"
        )

    def test_the_portal_pdf_of_a_protected_mandate_is_locked(self):
        self.protected.action_bf_gantt_publier()
        self.protected._bf_gantt_assurer_le_jeton()
        self.plan.action_bf_gantt_publier()
        self.env.flush_all()
        for kind, record, token in (
            ("project", self.protected, self.protected.bf_gantt_token),
            ("plan", self.plan, self.plan.access_token),
        ):
            response = self._file(kind, record, token)
            self.assertEqual(response.status_code, 200, kind)
            self.assertTrue(opens_with(response.content, self.password), kind)

    def test_no_type_left_the_portal_serves_no_pdf(self):
        self.protected.action_bf_gantt_publier()
        self.protected._bf_gantt_assurer_le_jeton()
        (self.timeline_type | self.default_type).write({"active": False})
        self.env.flush_all()
        response = self.url_open(
            f"/mon/echeancier/project/{self.protected.id}/pdf"
            f"?access_token={self.protected.bf_gantt_token}",
            allow_redirects=False,
        )
        self.assertIn(response.status_code, (301, 302, 303))
        self.assertFalse(response.content.startswith(b"%PDF"))

    def test_the_portal_pdf_of_an_open_mandate_is_in_clear(self):
        self.open_project.action_bf_gantt_publier()
        self.open_project._bf_gantt_assurer_le_jeton()
        self.env.flush_all()
        response = self._file(
            "project", self.open_project, self.open_project.bf_gantt_token
        )
        self.assertTrue(response.content.startswith(b"%PDF"))
        self.assertFalse(is_encrypted(response.content))
