"""The guard Gen's tools ask before writing on Nextcloud."""

import base64
import json
import time
from unittest.mock import patch

from odoo.exceptions import AccessError, UserError
from odoo.service.model import get_public_method
from odoo.tests import tagged

from ..models import bf_document_protection_gen as gen
from .common import BROKEN_PDF, locked_pdf, notes, opens_with, plain_pdf, signed_pdf
from .test_nextcloud_deposits import NextcloudDepositCase


def b64(data):
    return base64.b64encode(data).decode()


@tagged("post_install", "-at_install")
class TestGenDeposits(NextcloudDepositCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.protected.nc_documents_folder = "/Clients/Alpha"
        cls.open_project.nc_documents_folder = "/Clients/Ouvert"
        # A Gen operator reads projects and knowledge matrices (the matrix exports).
        groups = [
            cls.env.ref("base.group_user").id,
            cls.env.ref("project.group_project_user").id,
            cls.env.ref("project_knowledge_matrix.group_knowledge_user").id,
        ]
        cls.user = cls.env["res.users"].create(
            {
                "name": "Gen operator",
                "login": "gen-op-essai",
                "email": "gen-op@example.com",
                "groups_id": [(6, 0, groups)],
            }
        )
        cls.stranger = cls.env["res.users"].create(
            {
                "name": "Gen stranger",
                "login": "gen-stranger-essai",
                "email": "gen-st@example.com",
                "groups_id": [(6, 0, groups[:2])],
            }
        )
        cls.portal = cls.env["res.users"].create(
            {
                "name": "Gen portal",
                "login": "gen-portal-essai",
                "email": "gen-po@example.com",
                "groups_id": [(6, 0, [cls.env.ref("base.group_portal").id])],
            }
        )
        # A protected mandate only its followers read.
        cls.private = cls.env["project.project"].create(
            {
                "name": "Mandate Private",
                "bf_doc_protected": True,
                "privacy_visibility": "followers",
                "nc_documents_folder": "/Clients/Prive",
            }
        )
        cls.private.message_subscribe(partner_ids=cls.user.partner_id.ids)
        # A matrix is read by its project's followers (project_knowledge_matrix's rule).
        cls.protected.message_subscribe(partner_ids=cls.user.partner_id.ids)
        cls.task = cls.env["project.task"].create(
            {"name": "Tâche Alpha", "project_id": cls.protected.id}
        )
        cls.private_task = cls.env["project.task"].create(
            {"name": "Tâche privée", "project_id": cls.private.id}
        )

    def _guard(self, path, data=b"", user=None, **kwargs):
        env = self.env(user=user or self.user)
        content = kwargs.pop("content_b64", b64(data))
        return env["bf.document.protection"].bf_nc_guard_deposit(
            path, content, **kwargs
        )

    def _note(self, token, user=None):
        return self.env(user=user or self.user)[
            "bf.document.protection"
        ].bf_nc_note_deposit(token)

    def _locked(self, reply):
        self.assertEqual(reply["action"], "protected", reply)
        return base64.b64decode(reply["content"])

    # -- deposits as they are --------------------------------------------------

    def test_no_protected_mandate_deposits_as_it_is(self):
        for path in ("/Clients/Ouvert/x.pdf", "/Ailleurs/x.pdf", "/x.html"):
            with self.subTest(path=path):
                self.assertEqual(self._guard(path, plain_pdf()), {"action": "deposit"})

    def test_an_open_record_outside_any_mandate_folder_deposits_as_it_is(self):
        open_task = self.env["project.task"].create(
            {"name": "Ouverte", "project_id": self.open_project.id}
        )
        reply = self._guard(
            "/Ailleurs/x.pdf",
            plain_pdf(),
            res_model="project.task",
            res_id=open_task.id,
        )
        self.assertEqual(reply, {"action": "deposit"})

    # -- a protected mandate's PDF ---------------------------------------------

    def test_a_pdf_in_a_protected_mandates_folder_comes_back_locked(self):
        sent = self._locked(self._guard("/Clients/Alpha/Sous/Plan.pdf", plain_pdf()))
        self.assertTrue(opens_with(sent, self._password()))
        self.assertFalse(opens_with(sent, "wrong-password-1"))

    def test_a_pdf_of_a_protected_record_is_locked_wherever_it_goes(self):
        sent = self._locked(
            self._guard(
                "/Ailleurs/CR.pdf",
                plain_pdf(),
                res_model="project.task",
                res_id=self.task.id,
            )
        )
        self.assertTrue(opens_with(sent, self._password()))

    def test_a_matrix_of_a_protected_mandate(self):
        matrix = self.env["project.knowledge.matrix"].create(
            {"name": "Matrice Alpha", "project_id": self.protected.id}
        )
        sent = self._locked(
            self._guard(
                "/Documents/Alpha/Politique.pdf",
                plain_pdf(),
                res_model="project.knowledge.matrix",
                res_id=matrix.id,
            )
        )
        self.assertTrue(opens_with(sent, self._password()))
        # Someone who cannot read matrices learns nothing of this one.
        refused = self._guard(
            "/Documents/Alpha/Politique.pdf",
            plain_pdf(),
            user=self.stranger,
            res_model="project.knowledge.matrix",
            res_id=matrix.id,
        )
        self.assertEqual(refused["action"], "refuse")

    def _document_of(self, matrix, project):
        n = self.env["project.document"].search_count([])
        doc_type = self.env["project.document.type"].create(
            {"name": f"Policy essai {n}", "code": f"POL-ESSAI-{n}"}
        )
        return self.env["project.document"].create(
            {
                "name": "Politique",
                "code": f"PP-ESSAI-{n}",
                "type_id": doc_type.id,
                "project_id": project.id if project else False,
                "matrix_id": matrix.id,
            }
        )

    def test_a_matrix_follows_the_protected_documents_that_point_to_it(self):
        # export_document_by_code sends the
        # matrix, whose own project may be open or empty.
        # A matrix is read by its project's followers.
        self.open_project.message_subscribe(partner_ids=self.user.partner_id.ids)
        for project in (False, self.open_project):
            with self.subTest(matrix_project=bool(project)):
                matrix = self.env["project.knowledge.matrix"].create(
                    {"name": "Matrice sans mandat", "project_id": project and project.id}
                )
                self._document_of(matrix, self.protected)
                sent = self._locked(
                    self._guard(
                        "/Documents/Politique.pdf",
                        plain_pdf(),
                        res_model="project.knowledge.matrix",
                        res_id=matrix.id,
                    )
                )
                self.assertTrue(opens_with(sent, self._password()))

    def test_a_matrix_of_two_protected_mandates_is_refused(self):
        matrix = self.env["project.knowledge.matrix"].create({"name": "Matrice partagée"})
        self._document_of(matrix, self.protected)
        self._document_of(matrix, self.private)
        reply = self._guard(
            "/Documents/Politique.pdf",
            plain_pdf(),
            res_model="project.knowledge.matrix",
            res_id=matrix.id,
        )
        self.assertEqual(reply["action"], "refuse")

    def test_without_a_password_another_mandates_folder_is_refused(self):
        # A type that does not encrypt
        # leaves the copy readable by whoever holds the folder.
        self.nc_type.write({"encrypt": False, "watermark": True})
        reply = self._guard(
            "/Clients/Prive/CR alpha.pdf",
            plain_pdf(),
            res_model="project.task",
            res_id=self.task.id,
        )
        self.assertEqual(reply["action"], "refuse")

    def test_a_pdf_under_a_text_name_is_locked_by_its_header(self):
        sent = self._locked(self._guard("/Clients/Alpha/notes.txt", plain_pdf()))
        self.assertTrue(opens_with(sent, self._password()))

    def test_the_password_never_leaves_odoo(self):
        password = self._password()
        replies = [
            self._guard("/Clients/Alpha/a.pdf", plain_pdf()),
            self._guard("/Clients/Alpha/a.md", b"# x"),
            self._guard("/Clients/Alpha/a.html", b"<p>x</p>"),
            self._guard("/Clients/Alpha/a.pdf", BROKEN_PDF),
        ]
        for reply in replies:
            with self.subTest(action=reply["action"]):
                self.assertNotIn(password, json.dumps(reply))
                if reply.get("content"):
                    self.assertNotIn(
                        password.encode(), base64.b64decode(reply["content"])
                    )

    # -- the Odoo deposit rules for the rest ---------------------------------------

    def test_html_and_json_of_a_protected_mandate_are_not_deposited(self):
        for name in ("a.html", "b.htm", "c.json", "D.HTML"):
            with self.subTest(name=name):
                reply = self._guard(f"/Clients/Alpha/{name}", b"<p>texte</p>")
                self.assertEqual(reply["action"], "refuse")
                self.assertIn(name, reply["message"])

    def test_other_files_as_they_are_then_a_note_once_deposited(self):
        reply = self._guard(
            "/Clients/Alpha/Compte rendu.md",
            b"# Texte",
            res_model="project.task",
            res_id=self.task.id,
        )
        self.assertEqual(reply["action"], "deposit")
        self.assertNotIn("content", reply)
        self.assertFalse(
            notes(self.task, "Compte rendu.md"), "no note before the deposit"
        )
        self.assertTrue(self._note(reply["note"]))
        self.assertEqual(len(notes(self.task, "Compte rendu.md")), 1)

    def test_a_file_of_the_folder_is_noted_on_the_mandate(self):
        reply = self._guard("/Clients/Alpha/tableau.csv", b"a;b")
        self._note(reply["note"])
        self.assertEqual(len(notes(self.protected, "tableau.csv")), 1)

    def test_a_signed_pdf_as_it_is_with_a_note(self):
        reply = self._guard("/Clients/Alpha/Entente.pdf", signed_pdf())
        self.assertEqual(reply["action"], "deposit")
        self.assertTrue(reply.get("note"))

    def test_a_pdf_someone_locked_as_it_is_without_a_note(self):
        self.assertEqual(
            self._guard("/Clients/Alpha/Verrou.pdf", locked_pdf()),
            {"action": "deposit"},
        )

    def test_an_unreadable_pdf_is_refused(self):
        reply = self._guard("/Clients/Alpha/Casse.pdf", BROKEN_PDF)
        self.assertEqual(reply["action"], "refuse")
        self.assertIn("Casse.pdf", reply["message"])

    def test_without_a_document_type_nothing_is_deposited(self):
        (self.nc_type | self.default_type).write({"active": False})
        self.assertEqual(
            self._guard("/Clients/Alpha/a.pdf", plain_pdf())["action"], "refuse"
        )

    def test_a_type_that_protects_nothing_deposits_as_it_is(self):
        self.nc_type.write(
            {
                "encrypt": False,
                "watermark": False,
                "allow_print": True,
                "allow_copy": True,
                "allow_modify": True,
            }
        )
        self.assertEqual(
            self._guard("/Clients/Alpha/a.pdf", plain_pdf()), {"action": "deposit"}
        )
        # Nothing to protect: no refusal, no note, whatever the file.
        for name in ("a.html", "c.json", "budget.xlsx"):
            with self.subTest(name=name):
                self.assertEqual(
                    self._guard(f"/Clients/Alpha/{name}", b"<p>texte</p>"),
                    {"action": "deposit"},
                )

    def test_the_reply_says_whether_a_password_locks_the_copy(self):
        # Never the password itself: only whether the copy needs one.
        reply = self._guard("/Clients/Alpha/a.pdf", plain_pdf())
        self.assertIs(reply["password"], True)
        self.assertNotIn(self.protected.bf_doc_password, json.dumps(reply))
        self.nc_type.write({"encrypt": False, "watermark": True})
        reply = self._guard("/Clients/Alpha/a.pdf", plain_pdf())
        self.assertEqual(reply["action"], "protected")
        self.assertIs(reply["password"], False)

    def test_a_mandates_record_in_another_protected_mandates_folder_is_refused(self):
        reply = self._guard(
            "/Clients/Prive/CR alpha.pdf",
            plain_pdf(),
            res_model="project.task",
            res_id=self.task.id,
        )
        self.assertEqual(reply["action"], "refuse")
        self.assertIn("another", reply["message"])
        # In its own mandate's folder, or a folder of no protected mandate: locked.
        for path in ("/Clients/Alpha/CR alpha.pdf", "/Clients/Ouvert/CR alpha.pdf"):
            with self.subTest(path=path):
                reply = self._guard(
                    path, plain_pdf(), res_model="project.task", res_id=self.task.id
                )
                self.assertTrue(
                    opens_with(self._locked(reply), self.protected.bf_doc_password)
                )

    def test_a_rendering_the_tool_made_is_not_deposited(self):
        # Gen's own Markdown and ODT of a protected
        # mandate's meeting are refused, as HTML and JSON.
        for name in ("CR.md", "CR.odt", "ODJ.docx"):
            with self.subTest(name=name):
                reply = self._guard(f"/Clients/Alpha/{name}", b"# Compte rendu", generated=True)
                self.assertEqual(reply["action"], "refuse")
        # The PDF of the same export still leaves locked.
        self._locked(self._guard("/Clients/Alpha/CR.pdf", plain_pdf(), generated=True))
        # A file the person has written (not flagged) leaves as it is, noted.
        reply = self._guard("/Clients/Alpha/notes.md", b"# Notes")
        self.assertEqual(reply["action"], "deposit")
        self.assertTrue(reply.get("note"))

    def test_html_under_a_disguised_name_is_not_deposited(self):
        for name in ("a.html.", "a.html  ", "b.xhtml", "c.mhtml", "d.MHT"):
            with self.subTest(name=name):
                reply = self._guard(f"/Clients/Alpha/{name}", b"<p>texte</p>")
                self.assertEqual(reply["action"], "refuse")

    def test_two_passwords_on_one_folder_are_refused(self):
        self.env["project.project"].create(
            {
                "name": "Mandate Beta",
                "bf_doc_protected": True,
                "nc_documents_folder": "/Clients/Alpha",
            }
        )
        self.assertEqual(
            self._guard("/Clients/Alpha/a.pdf", plain_pdf())["action"], "refuse"
        )

    # -- size and form ---------------------------------------------------------

    def test_too_large_for_a_protected_mandate_is_refused(self):
        self.assertEqual(
            self._guard("/Clients/Alpha/a.pdf", content_b64=False)["action"], "refuse"
        )
        self.assertEqual(
            self._guard("/Clients/Ouvert/a.pdf", content_b64=False),
            {"action": "deposit"},
        )
        with patch.object(gen, "MAX_DEPOSIT_BYTES", 100):
            self.assertEqual(
                self._guard("/Clients/Alpha/a.pdf", plain_pdf())["action"], "refuse"
            )

    def test_bad_base64_is_refused(self):
        self.assertEqual(
            self._guard("/Clients/Alpha/a.pdf", content_b64="%%%")["action"], "refuse"
        )

    def test_a_path_without_a_file_name_is_refused(self):
        for path in ("", "  ", "/Clients/Alpha/", None):
            with self.subTest(path=path):
                self.assertEqual(self._guard(path, plain_pdf())["action"], "refuse")

    # -- who may ask, about what -----------------------------------------------

    def test_portal_users_are_refused(self):
        with self.assertRaises(AccessError):
            self._guard("/Ailleurs/x.pdf", plain_pdf(), user=self.portal)
        with self.assertRaises(AccessError):
            self._note("x.y", user=self.portal)

    def test_both_methods_are_callable_by_rpc_and_the_helpers_are_not(self):
        model = self.env(user=self.user)["bf.document.protection"]
        self.assertTrue(get_public_method(model, "bf_nc_guard_deposit"))
        self.assertTrue(get_public_method(model, "bf_nc_note_deposit"))
        for private in (
            "_bf_nc_gen_note_token",
            "_bf_nc_gen_sign",
            "_bf_nc_gen_refusal",
        ):
            with self.assertRaises(AccessError):
                get_public_method(model, private)

    def test_a_record_one_cannot_read_says_nothing(self):
        unknown = self._guard(
            "/Ailleurs/x.pdf",
            plain_pdf(),
            user=self.stranger,
            res_model="project.task",
            res_id=self.private_task.id,
        )
        missing = self._guard(
            "/Ailleurs/x.pdf",
            plain_pdf(),
            user=self.stranger,
            res_model="project.task",
            res_id=self.private_task.id + 10**6,
        )
        self.assertEqual(unknown, missing)
        self.assertEqual(unknown["action"], "refuse")
        for res_model, res_id in (
            ("no.such.model", 1),
            ("project.task", True),
            ("project.task", "1"),
            (False, self.task.id),
        ):
            with self.subTest(res_model=res_model, res_id=res_id):
                self.assertEqual(
                    self._guard(
                        "/Ailleurs/x.pdf",
                        plain_pdf(),
                        res_model=res_model,
                        res_id=res_id,
                    ),
                    missing,
                )

    def test_a_protected_folder_one_cannot_read_is_refused_not_cleared(self):
        reply = self._guard("/Clients/Prive/x.pdf", plain_pdf(), user=self.stranger)
        self.assertEqual(reply["action"], "refuse")
        self.assertNotIn("Private", reply["message"])
        # Its follower gets the locked copy.
        sent = self._locked(self._guard("/Clients/Prive/x.pdf", plain_pdf()))
        self.assertTrue(
            opens_with(sent, self.private._bf_doc_password_for(self.nc_type))
        )

    def test_the_guard_writes_nothing(self):
        before = self.env["mail.message"].search_count([])
        attachments = self.env["ir.attachment"].search_count([])
        for path, data in (
            ("/Clients/Alpha/a.pdf", plain_pdf()),
            ("/Clients/Alpha/a.md", b"x"),
            ("/Clients/Alpha/a.html", b"x"),
        ):
            self._guard(path, data)
        self.assertEqual(self.env["mail.message"].search_count([]), before)
        self.assertEqual(self.env["ir.attachment"].search_count([]), attachments)

    # -- the note token --------------------------------------------------------

    def test_a_note_token_is_for_its_user_within_the_hour(self):
        token = self._guard("/Clients/Alpha/a.md", b"x")["note"]
        data, signature = token.split(".")
        forged_payload = json.loads(base64.urlsafe_b64decode(data))
        forged_payload["i"] = self.open_project.id
        forged = base64.urlsafe_b64encode(
            json.dumps(forged_payload, sort_keys=True).encode()
        ).decode()
        for bad in (
            f"{forged}.{signature}",
            f"{data}.{'0' * len(signature)}",
            "x",
            "a.b.c",
            42,
        ):
            with self.subTest(bad=str(bad)[:20]), self.assertRaises(UserError):
                self._note(bad)
        with self.assertRaises(UserError):
            self._note(token, user=self.stranger)
        with (
            patch.object(
                time, "time", return_value=time.time() + gen.NOTE_TOKEN_TTL + 5
            ),
            self.assertRaises(UserError),
        ):
            self._note(token)
        self.assertFalse(notes(self.open_project, "a.md"))
        self.assertFalse(notes(self.protected, "a.md"))
        self.assertTrue(self._note(token))
        self.assertEqual(len(notes(self.protected, "a.md")), 1)
