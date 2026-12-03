"""Le Cc et le Cci au composeur du poste, et le crochet du cœur."""
from odoo.tests import tagged

from odoo.addons.bf_email_management.tests.common import MobileApiCase
from odoo.addons.bf_email_management.tests.test_inbox_drafts_and_reroute import (
    InboxExtrasCase,
)
from odoo.addons.bf_email_management.tests.test_recipient_groups import (
    RecipientGroupCase,
)


@tagged("post_install", "-at_install")
class TestPontBranche(MobileApiCase):
    """Le pont remplit les crochets que le cœur lui laisse."""

    def test_le_composeur_connait_le_cc_et_le_cci(self):
        Composer = self.env["mail.compose.message"]
        self.assertEqual(Composer._bf_champs_destinataires(), {
            "to": "partner_ids", "cc": "partner_cc_ids", "bcc": "partner_bcc_ids"})
        self.assertEqual(
            Composer._bf_contexte_copies(cc_ids=[self.partner.id]),
            {"default_partner_cc_ids": [(6, 0, [self.partner.id])],
             "default_partner_bcc_ids": [(6, 0, [])]})

    def test_la_citation_passe_par_mail_quoted_reply(self):
        recu = self.env["bf.email"].with_user(self.owner).browse(self.inbound.id)
        for action in (recu.action_reply, recu.action_forward):
            with self.subTest(action=action.__name__):
                ctx = action()["context"]
                self.assertTrue(ctx.get("is_quoted_reply"))
                self.assertTrue(ctx.get("quote_body"))
                self.assertNotIn("default_body", ctx)

    def test_repondre_a_tous_garde_la_copie_conforme(self):
        recu = self.env["bf.email"].with_user(self.owner).create(dict(
            self._vals(subject="Fil à plusieurs", sender="Client <client@acme.test>",
                       direction="in", status="new", root=False,
                       body="Bonjour à tous.", uid="902"),
            email_to="owner@test.invalid",
            email_cc="Collègue <collegue@acme.test>",
        ))
        ctx = recu.with_user(self.owner).action_reply_all()["context"]
        cc = self.env["res.partner"].browse(ctx["default_partner_cc_ids"][0][2])
        a = self.env["res.partner"].browse(ctx["default_partner_ids"][0][2])
        self.assertIn("collegue@acme.test", cc.mapped("email"))
        self.assertNotIn("collegue@acme.test", a.mapped("email"))
        self.assertEqual(ctx["default_partner_bcc_ids"], [(6, 0, [])])


@tagged("post_install", "-at_install")
class TestCopieSurvitAuReciblage(InboxExtrasCase):
    """Repris de ``TestComposeRetargetKeepsRecipients`` du cœur."""

    def _composer_from_the_inbox(self, **extra):
        action = self.env["bf.email"].with_user(self.owner).inbox_compose()
        shell_id = action["context"]["bf_email_compose_shell_id"]
        values = {
            "model": "bf.email",
            "res_ids": repr([shell_id]),
            "composition_mode": "comment",
            "subject": "Toujours disponible ?",
            "body": "<p>Bonjour</p>",
            "partner_ids": [(6, 0, [self.partner.id])],
            "target_reference": "res.partner,%s" % self.folder_b.id,
        }
        values.update(extra)
        return self.env["mail.compose.message"].with_user(self.owner).with_context(
            bf_email_compose_shell_id=shell_id,
        ).create(values)

    def test_a_cc_survives_the_retarget(self):
        composer = self._composer_from_the_inbox(
            partner_cc_ids=[(6, 0, [self.folder_a.id])])
        composer._bf_retarget_to_chatter()
        self.assertIn(self.folder_a, composer.partner_cc_ids,
                      "le Cc saisi a été effacé par le recalcul")


@tagged("post_install", "-at_install")
class TestGroupeEnCopie(RecipientGroupCase):

    def test_c_le_groupe_va_dans_le_champ_quil_declare(self):
        self.groupe.recipient_field = "bcc"
        composeur = self._composeur(self.alice)
        composeur.bf_recipient_group_ids = [(6, 0, self.groupe.ids)]
        composeur._onchange_bf_recipient_groups()
        self.assertEqual(composeur.partner_bcc_ids, self.membres)
        self.assertFalse(composeur.partner_ids)
