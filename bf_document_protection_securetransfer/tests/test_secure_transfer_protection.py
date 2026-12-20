"""Le transfert sécurisé d'un mandat protégé.

Rien ne sort : S3, le serveur de courriel et les SMS sont remplacés."""
from contextlib import contextmanager
from unittest.mock import patch

from odoo.exceptions import AccessError, UserError, ValidationError
from odoo.tests import TransactionCase, new_test_user, tagged

from odoo.addons.bf_document_protection.tests.test_mail_attachments import (
    _plain_pdf,
    _signed_pdf,
)
from odoo.addons.bf_document_protection.tests.test_protection import _opens_with
from odoo.addons.bf_securetransfer.models import zk

S3_MOD = "odoo.addons.bf_securetransfer.models.s3"
SMS_MOD = "odoo.addons.bf_securetransfer.models.sms"
MAIL_SEND = "odoo.addons.mail.models.mail_mail.MailMail.send"


class _Case(TransactionCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.env["res.lang"]._activate_lang("fr_CA")
        cls.env["ir.module.module"]._load_module_terms(
            ["bf_document_protection_securetransfer"], ["fr_CA"], overwrite=True
        )
        icp = cls.env["ir.config_parameter"].sudo()
        icp.set_param("bf_securetransfer.quota_daily_transfers_per_sender", "500")
        icp.set_param("bf_securetransfer.quota_daily_transfers_per_ip", "500")
        cls.st_type = cls.env.ref(
            "bf_document_protection_securetransfer.document_type_secure_transfer"
        )
        cls.default_type = cls.env.ref("bf_document_protection.document_type_default")
        cls.brand = cls.env.ref("bf_securetransfer.brand_default")
        # Une adresse de marque : sans aucune adresse, un envoi du backend dont la
        # réponse reviendrait à l'expéditeur est refusé (bf_securetransfer 18.0.1.30.1).
        cls.brand.sudo().write({"watermark_downloads": False,
                                "email_from": "marque-essais@example.com"})
        cls.client = cls.env["res.partner"].create(
            {"name": "Client Alpha", "email": "client-alpha@example.com", "lang": "fr_CA"}
        )
        cls.manager = new_test_user(
            cls.env,
            login="st-mgr-essai",
            email="st-mgr-essai@example.com",
            groups="base.group_user,project.group_project_manager,"
            "bf_securetransfer.group_securetransfer_user",
        )
        cls.agent = new_test_user(
            cls.env,
            login="st-agent-essai",
            email="st-agent-essai@example.com",
            groups="base.group_user,project.group_project_user,"
            "bf_securetransfer.group_securetransfer_user",
        )
        cls.mandate = cls.env["project.project"].create(
            {"name": "Mandat Alpha", "partner_id": cls.client.id}
        )
        cls.mandate.bf_doc_protected = True
        cls.other = cls.env["project.project"].create(
            {"name": "Mandat Bêta", "bf_doc_protected": True}
        )
        cls.open_project = cls.env["project.project"].create({"name": "Mandat ouvert"})
        cls.task = cls.env["project.task"].create(
            {"name": "Rapport", "project_id": cls.mandate.id}
        )

    def setUp(self):
        super().setUp()
        self.env.cr.postcommit.data.pop("bf_securetransfer.zk", None)
        # Le faux S3 vit le temps de l'essai, pas d'un seul `with` : un
        # brouillon gardé puis envoyé doit retrouver ses octets (sinon l'envoi
        # est refusé pour « fichier mal téléversé », pas pour la raison testée).
        self.stored = {}

    @contextmanager
    def _offline(self):

        def _put(env, key, data):
            self.stored[key] = data
            return "etag"

        def _head(env, key):
            return {"size": len(self.stored.get(key, b"")), "etag": "etag"}

        with patch(MAIL_SEND, lambda self, *a, **k: True), patch(
            S3_MOD + ".put_bytes", side_effect=_put
        ), patch(S3_MOD + ".head_object", side_effect=_head), patch(
            S3_MOD + ".delete_keys", return_value=[]
        ), patch(SMS_MOD + ".send", return_value=False):
            yield

    def _attachment(self, name, raw, record=None):
        # Sans fiche, c'est un téléversement : la copie naît sur la fenêtre,
        # PAR l'usager qui envoie, comme le widget la crée (le socle refuse
        # depuis 18.0.1.29.0 une copie qui n'est pas la sienne).
        env = self.env if record else self.env(user=self.manager)
        return env["ir.attachment"].create(
            {
                "name": name,
                "raw": raw,
                "res_model": record._name if record else "secure.transfer.send.wizard",
                "res_id": record.id if record else 0,
            }
        )

    def _wizard(self, user=None, source=None, **vals):
        env = self.env(user=user) if user else self.env
        Wizard = env["secure.transfer.send.wizard"]
        if source:
            Wizard = Wizard.with_context(
                active_model=source._name, active_id=source.id, active_ids=source.ids
            )
        defaults = Wizard.default_get(list(Wizard._fields))
        defaults.update({"brand_id": self.brand.id, "otp_channel": "email"})
        defaults.update(vals)
        return Wizard.create(defaults)

    def _send(self, wizard, keep_draft=False):
        with self._offline():
            res = wizard.action_save_draft() if keep_draft else wizard.action_send()
        return self.env["secure.transfer"].browse(res["res_id"]).sudo()

    def _bytes(self, st_file):
        return self.stored[st_file.s3_key]


@tagged("post_install", "-at_install")
class TestTransferProtection(_Case):
    def test_one_type_for_secure_transfers_and_its_fallback(self):
        Type = self.env["bf.document.protection.type"]
        self.assertEqual(Type._for_secure_transfers(), self.st_type)
        with self.assertRaises(ValidationError):
            Type.create({"name": "Second", "secure_transfers": True})
        self.st_type.active = False
        self.assertEqual(Type._for_secure_transfers(), self.default_type)

    def test_the_task_fills_in_its_mandate_and_client(self):
        wizard = self._wizard(user=self.manager, source=self.task)
        self.assertEqual(wizard.bf_doc_project_id, self.mandate)
        self.assertEqual(wizard.partner_ids, self.client)
        self.assertTrue(wizard.bf_doc_protected)

    def test_pdfs_leave_encrypted_with_the_mandate_password(self):
        pdf, signed = _plain_pdf("Rapport"), _signed_pdf()
        wizard = self._wizard(
            user=self.manager,
            source=self.task,
            attachment_ids=[
                (6, 0, (
                    self._attachment("rapport.pdf", pdf)
                    | self._attachment("signe.pdf", signed)
                    | self._attachment("notes.txt", b"texte")
                ).ids)
            ],
        )
        transfer = self._send(wizard)
        self.assertEqual(transfer.state, "active")
        self.assertEqual(transfer.bf_doc_project_id, self.mandate)
        files = {f.filename: f for f in transfer.file_ids}
        password = self.mandate.sudo().bf_doc_password
        protected = self._bytes(files["rapport.pdf"])
        self.assertNotEqual(protected, pdf)
        self.assertTrue(_opens_with(protected, password))
        self.assertFalse(_opens_with(protected, ""))
        self.assertFalse(_opens_with(protected, "pas-le-bon-mdp"))
        self.assertEqual(files["rapport.pdf"].bf_doc_state, "protected")
        self.assertEqual(files["rapport.pdf"].bf_doc_type_id, self.st_type)
        self.assertEqual(self._bytes(files["signe.pdf"]), signed)
        self.assertEqual(files["signe.pdf"].bf_doc_state, "signed")
        self.assertEqual(self._bytes(files["notes.txt"]), b"texte")
        self.assertEqual(files["notes.txt"].bf_doc_state, "not_pdf")

    def test_a_password_of_the_type_wins_over_the_mandate_one(self):
        self.env["bf.document.password"].create(
            {"project_id": self.mandate.id, "type_id": self.st_type.id,
             "password": "mot-de-passe-du-type"}
        )
        wizard = self._wizard(
            user=self.manager, source=self.task,
            attachment_ids=[(6, 0, self._attachment("a.pdf", _plain_pdf()).ids)],
        )
        transfer = self._send(wizard)
        self.assertTrue(_opens_with(self._bytes(transfer.file_ids), "mot-de-passe-du-type"))

    def test_an_open_mandate_leaves_the_files_as_they_are(self):
        pdf = _plain_pdf()
        wizard = self._wizard(
            user=self.manager, source=self.open_project,
            extra_emails="ouvert@example.com",
            attachment_ids=[(6, 0, self._attachment("a.pdf", pdf).ids)],
        )
        transfer = self._send(wizard)
        self.assertEqual(self._bytes(transfer.file_ids), pdf)
        self.assertFalse(transfer.file_ids.bf_doc_state)

    def test_a_pdf_under_another_name_is_refused(self):
        """Le nom ne fait pas sortir un PDF en clair."""
        wizard = self._wizard(
            user=self.manager, source=self.task,
            attachment_ids=[(6, 0, self._attachment("contrat.txt", _plain_pdf()).ids)],
        )
        before = self.env["secure.transfer"].sudo().search_count([])
        with self.assertRaises(UserError), self._offline():
            wizard.action_send()
        self.assertEqual(self.env["secure.transfer"].sudo().search_count([]), before)

    def test_an_unreadable_pdf_is_refused(self):
        wizard = self._wizard(
            user=self.manager, source=self.task,
            attachment_ids=[(6, 0, self._attachment("casse.pdf", b"%PDF-1.4 garbage").ids)],
        )
        before = self.env["secure.transfer"].sudo().search_count([])
        with self.assertRaises(UserError), self._offline():
            wizard.action_send()
        self.assertEqual(self.env["secure.transfer"].sudo().search_count([]), before)

    def test_no_type_left_refuses_rather_than_send_in_clear(self):
        self.st_type.active = False
        self.default_type.active = False
        wizard = self._wizard(
            user=self.manager, source=self.task,
            attachment_ids=[(6, 0, self._attachment("a.pdf", _plain_pdf()).ids)],
        )
        with self.assertRaises(UserError), self._offline():
            wizard.action_send()

    def test_emptying_the_mandate_of_a_protected_send_is_refused(self):
        wizard = self._wizard(
            user=self.manager, source=self.task,
            attachment_ids=[(6, 0, self._attachment("a.pdf", _plain_pdf()).ids)],
        )
        wizard.bf_doc_project_id = False
        with self.assertRaises(UserError), self._offline():
            wizard.action_send()

    def test_switching_a_protected_send_to_another_mandate_is_refused(self):
        """Un PDF téléversé dans l'assistant n'a
        pas de mandat ; changer le Mandat pour un projet ouvert l'aurait fait
        partir en clair. Un autre mandat protégé non plus : autre mot de passe."""
        for target in (self.open_project, self.other):
            wizard = self._wizard(
                user=self.manager, source=self.task,
                attachment_ids=[(6, 0, self._attachment("a.pdf", _plain_pdf()).ids)],
            )
            wizard.bf_doc_project_id = target
            before = self.env["secure.transfer"].sudo().search_count([])
            with self.assertRaises(UserError), self._offline():
                wizard.action_send()
            self.assertEqual(self.env["secure.transfer"].sudo().search_count([]), before)

    def test_files_of_another_mandate_are_refused(self):
        foreign = self._attachment("beta.pdf", _plain_pdf(), record=self.other)
        wizard = self._wizard(
            user=self.manager, source=self.task, attachment_ids=[(6, 0, foreign.ids)],
        )
        with self.assertRaises(UserError), self._offline():
            wizard.action_send()

    def test_files_of_the_task_leave_protected_and_stay_on_it(self):
        """Les pièces cochées de la tâche (bf_securetransfer 18.0.1.29.0)
        partent comme un fichier téléversé : chiffrées au mot de passe du
        mandat. Et l'original reste sur la tâche, en clair, à sa place."""
        pdf = _plain_pdf("Pièce de la tâche")
        piece = self._attachment("piece.pdf", pdf, record=self.task)
        wizard = self._wizard(
            user=self.manager, source=self.task,
            origin_attachment_ids=[(6, 0, piece.ids)],
        )
        origin = ("project.task", self.task.id)
        self.assertEqual((wizard.origin_model, wizard.origin_res_id), origin)
        self.assertNotIn("Rapport", wizard.subject or "", "l'objet voyage en clair")
        transfer = self._send(wizard)
        stored = transfer.file_ids
        self.assertEqual(stored.bf_doc_state, "protected")
        password = self.mandate.sudo().bf_doc_password
        self.assertTrue(_opens_with(self._bytes(stored), password))
        self.assertTrue(piece.exists())
        self.assertEqual(piece.raw, pdf)
        self.assertEqual((transfer.origin_model, transfer.origin_res_id), origin)
        notes = self.task.sudo().message_ids.filtered(
            lambda m: transfer.name in (m.body or ""))
        self.assertEqual(len(notes), 1)

    def test_a_ticked_file_under_another_protected_mandate_is_refused(self):
        """Une pièce d'une tâche d'un mandat ouvert, envoyée sous un autre
        mandat, protégé : la règle des fichiers d'un autre mandat vaut aussi
        pour les pièces cochées."""
        task = self.env["project.task"].create(
            {"name": "Ouverte", "project_id": self.open_project.id})
        piece = self._attachment("ouverte.pdf", _plain_pdf(), record=task)
        wizard = self._wizard(
            user=self.manager, source=task,
            origin_attachment_ids=[(6, 0, piece.ids)],
            bf_doc_project_id=self.other.id,
            extra_emails="destinataire-mandat@example.com",
        )
        # On vise la phrase de la règle : refusé pour une autre raison (pas de
        # destinataire, par exemple), l'essai passerait sans rien mesurer.
        with self.assertRaises(UserError) as refus, self._offline():
            wizard.action_send()
        # L'usager de l'essai lit l'anglais (new_test_user, en_US).
        self.assertIn("do not all belong to the mandate", str(refus.exception))

    def test_a_renewed_password_stops_a_kept_draft(self):
        wizard = self._wizard(
            user=self.manager, source=self.task,
            attachment_ids=[(6, 0, self._attachment("a.pdf", _plain_pdf()).ids)],
        )
        draft = self._send(wizard, keep_draft=True)
        self.assertEqual(draft.state, "draft")
        self.mandate.action_bf_doc_renew_password()
        with self.assertRaisesRegex(UserError, "current password"), self._offline():
            draft.with_user(self.manager).with_context(lang="en_US").action_send_now()
        self.assertEqual(draft.state, "draft")

    def test_a_file_the_bridge_never_saw_stops_the_send(self):
        wizard = self._wizard(
            user=self.manager, source=self.task,
            attachment_ids=[(6, 0, self._attachment("a.pdf", _plain_pdf()).ids)],
        )
        draft = self._send(wizard, keep_draft=True)
        draft.file_ids.write({"bf_doc_state": False})
        with self.assertRaises(UserError), self._offline():
            draft.with_user(self.manager).action_send_now()

    def test_the_brand_watermark_leaves_protected_files_alone(self):
        wizard = self._wizard(
            user=self.manager, source=self.task,
            attachment_ids=[(6, 0, self._attachment("a.pdf", _plain_pdf()).ids)],
        )
        transfer = self._send(wizard)
        transfer.brand_id.watermark_downloads = True
        with patch(S3_MOD + ".client") as client:
            self.assertIsNone(transfer._stamped_download_bytes(transfer.file_ids))
        self.assertFalse(client.called)

    def test_the_buttons_open_the_wizard_from_the_record(self):
        action = self.task.with_user(self.manager).action_bf_secure_send()
        self.assertEqual(action["res_model"], "secure.transfer.send.wizard")
        self.assertEqual(action["context"]["active_model"], "project.task")
        outsider = new_test_user(self.env, login="no-st-essai", groups="base.group_user")
        with self.assertRaises(UserError):
            self.task.with_user(outsider).action_bf_secure_send()


@tagged("post_install", "-at_install")
class TestPasswordDelivery(_Case):
    def _pending(self, project):
        return self.env["secure.transfer"].sudo().search(
            [("bf_doc_project_id", "=", project.id), ("bf_doc_password_delivery", "=", True),
             ("state", "=", "draft")]
        )

    def test_protecting_prepares_one_delivery_and_sends_nothing(self):
        pending = self._pending(self.mandate)
        self.assertEqual(len(pending), 1)
        self.assertTrue(pending.draft_kept)
        self.assertEqual(pending.recipient_emails, "client-alpha@example.com")
        self.assertTrue(pending.force_recipient_otp)
        self.assertTrue(pending.read_once)
        self.assertFalse(pending.message)
        self.assertFalse(pending.message_ciphertext)
        self.assertFalse(
            self.env["mail.mail"].sudo().search(
                [("model", "=", "secure.transfer"), ("res_id", "=", pending.id)]
            )
        )
        # Renouveler ne prépare pas une seconde remise : la première
        # portera le mot de passe du moment où elle part.
        self.mandate.action_bf_doc_renew_password()
        self.env["bf.document.password"].create(
            {"project_id": self.mandate.id, "type_id": self.st_type.id}
        )
        self.assertEqual(self._pending(self.mandate), pending)
        self.assertNotIn(self.mandate.sudo().bf_doc_password, str(pending.read()))

    def test_a_client_without_email_gets_a_note_not_a_draft(self):
        project = self.env["project.project"].create(
            {"name": "Sans courriel", "partner_id": self.env["res.partner"].create(
                {"name": "Sans adresse"}).id}
        )
        project.bf_doc_protected = True
        self.assertFalse(self._pending(project))
        self.assertIn("no email address", " ".join(project.message_ids.mapped("body")))

    def test_unprotecting_cancels_the_pending_delivery(self):
        pending = self._pending(self.mandate)
        self.mandate.bf_doc_protected = False
        self.assertEqual(pending.state, "cancelled")
        self.mandate.bf_doc_protected = True
        self.assertEqual(len(self._pending(self.mandate)), 1)

    def test_one_click_sends_the_current_password_encrypted_once(self):
        self.mandate.action_bf_doc_renew_password()
        password = self.mandate.sudo().bf_doc_password
        by_type = self.env["bf.document.password"].create(
            {"project_id": self.mandate.id, "type_id": self.st_type.id}
        ).password
        pending = self._pending(self.mandate)
        with self._offline():
            self.mandate.with_user(self.manager).action_bf_doc_send_password_delivery()
        pending.invalidate_recordset()
        self.assertEqual(pending.state, "active")
        self.assertTrue(pending.message_zk)
        self.assertEqual(pending.zk_delivery, "email")
        self.assertEqual(pending.sender_email, "st-mgr-essai@example.com")
        self.assertEqual(pending.operator_id, self.manager)
        self.assertTrue(pending.read_once)
        self.assertTrue(pending.force_recipient_otp)
        self.assertEqual(pending.recipient_emails, "client-alpha@example.com")
        keys = self.env.cr.postcommit.data.get("bf_securetransfer.zk")
        self.assertEqual(len(keys), 1)
        text = zk.open_ciphertext(pending.message_ciphertext, list(keys.values())[0])
        self.assertIn(password, text)
        self.assertIn(by_type, text)
        self.assertIn(self.st_type.with_context(lang="fr_CA").name, text)
        self.assertIn("Mandat Alpha", text)
        self.assertIn("une seule fois", text, "not in the recipient's language")
        stored = [str(pending.read()[0])]
        stored += [str(m.body or "") for m in self.mandate.message_ids]
        stored += [str(m.body or "") for m in pending.message_ids]
        stored += [str(m.body_html or "") for m in self.env["mail.mail"].sudo().search(
            [("model", "=", "secure.transfer"), ("res_id", "=", pending.id)])]
        stored += pending.access_log_ids.mapped(lambda log: str(log.note or ""))
        self.assertNotIn(password, "\n".join(stored))
        self.assertNotIn(by_type, "\n".join(stored))
        self.assertNotIn(list(keys.values())[0], "\n".join(stored))
        # Une fois partie, une remise ne repart pas.
        with self.assertRaises(UserError), self._offline():
            pending.with_user(self.manager)._bf_doc_send_password_delivery()

    def test_a_changed_client_address_stops_the_delivery(self):
        """La remise ne part qu'à l'adresse montrée
        sur la remise préparée."""
        pending = self._pending(self.mandate)
        self.assertEqual(
            self.mandate.with_user(self.manager).bf_doc_password_delivery_to,
            "client-alpha@example.com")
        self.client.email = "autre-adresse@example.com"
        with self.assertRaises(UserError), self._offline():
            self.mandate.with_user(self.manager).action_bf_doc_send_password_delivery()
        pending.invalidate_recordset()
        self.assertEqual(pending.state, "draft")
        self.assertFalse(pending.message_ciphertext)

    def test_the_delivery_takes_the_brand_of_the_mandate_company(self):
        """En multi-société, le client d'une
        société reçoit le courriel à l'identité de SA société."""
        company_b = self.env["res.company"].create({"name": "Société B essai"})
        brand_b = self.brand.copy({
            "name": "Marque B essai", "company_id": company_b.id,
            "is_default": False, "slug": False, "domain": False,
        })
        client_b = self.env["res.partner"].create(
            {"name": "Client B", "email": "client-b@example.com", "lang": "fr_CA"})
        mandate_b = self.env["project.project"].create({
            "name": "Mandat B", "partner_id": client_b.id, "company_id": company_b.id})
        mandate_b.bf_doc_protected = True
        pending = self._pending(mandate_b)
        self.assertEqual(len(pending), 1)
        self.assertEqual(pending.brand_id, brand_b)
        # Et la société A garde la marque par défaut de l'instance.
        self.assertEqual(self._pending(self.mandate).brand_id, self.brand)

    def test_only_a_project_manager_sends_it(self):
        pending = self._pending(self.mandate)
        with self.assertRaises(AccessError), self._offline():
            pending.with_user(self.agent).action_send_now()
        self.assertEqual(pending.state, "draft")

    def test_the_code_goes_by_sms_when_it_can(self):
        self.client.mobile = "514 555 0101"
        pending = self._pending(self.mandate)
        with self._offline(), patch(SMS_MOD + ".configured", return_value=True):
            pending.with_user(self.manager).action_send_now()
        self.assertEqual(pending.recipient_otp_channel, "sms")
        self.assertIn("5145550101", pending.recipient_sms_map)
