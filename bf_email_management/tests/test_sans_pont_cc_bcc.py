"""Le cœur sans le pont ``bf_email_management_cc_bcc``.

Le Cc et le Cci viennent de ``mail_composer_cc_bcc`` (AGPL-3), que ce module
(BUSL) n'étend plus. Le pont les rebranche, et il s'installe sur toutes nos
bases : ces essais remettent donc le CŒUR seul en scène, en rendant aux
crochets leur version du cœur le temps de l'essai.

🔴 La promesse mesurée ici : sans le pont, une copie demandée est refusée,
jamais perdue en silence. Un courriel qui part à moins de gens que ce qui a été
demandé s'écrit exactement comme un envoi réussi.
"""
import json
from contextlib import ExitStack
from datetime import timedelta
from unittest.mock import patch

from odoo import fields
from odoo.exceptions import UserError
from odoo.tests import tagged

from odoo.addons.bf_email_management.models.bf_email import BfEmail
from odoo.addons.bf_email_management.models.mail_compose_message import (
    MailComposeMessage,
)

from .common import MobileApiCase
from .test_recipient_groups import RecipientGroupCase


def coeur_seul(env, oca=False):
    """Rendre aux crochets du pont leur version du cœur, le temps d'un bloc.

    ``oca`` : le module OCA du Cc est-il chargé ? Faux par défaut, la base neuve
    sans lui ; vrai pour l'état « pont absent, OCA présent », où tout est bloqué.
    """
    pile = ExitStack()
    pile.enter_context(patch.object(
        type(env["mail.compose.message"]), "_bf_oca_cc_charge",
        lambda self: oca))
    pile.enter_context(patch.object(
        type(env["mail.compose.message"]), "_bf_champs_destinataires",
        MailComposeMessage._bf_champs_destinataires))
    pile.enter_context(patch.object(
        type(env["bf.email"]), "_bf_contexte_citation",
        BfEmail._bf_contexte_citation))
    pile.enter_context(patch.object(
        type(env["bf.email"]), "_bf_citation_du_chatter",
        BfEmail._bf_citation_du_chatter))
    return pile


@tagged("post_install", "-at_install")
class TestCoeurSansPont(MobileApiCase):

    def test_le_coeur_ne_connait_que_le_a(self):
        with coeur_seul(self.env):
            Composer = self.env["mail.compose.message"]
            self.assertEqual(Composer._bf_champs_destinataires(),
                             {"to": "partner_ids"})
            self.assertEqual(Composer._bf_contexte_copies(), {})

    def test_une_copie_demandee_a_l_ouverture_est_refusee(self):
        with coeur_seul(self.env):
            Composer = self.env["mail.compose.message"]
            for cle in ("cc_ids", "bcc_ids"):
                with self.subTest(cle=cle), self.assertRaises(UserError):
                    Composer._bf_contexte_copies(**{cle: [self.partner.id]})

    def test_le_telephone_refuse_un_cc_sans_rien_envoyer(self):
        avant = self.env["mail.message"].sudo().search_count([])
        with coeur_seul(self.env):
            for copie in ({"cc": ["copie@test.invalid"]},
                          {"bcc": ["cache@test.invalid"]}):
                with self.subTest(copie=copie), self.assertRaises(UserError):
                    self.as_owner().with_context(
                        mail_notify_force_send=False).mobile_compose(
                            to=["client@acme.test"], subject="Avec copie",
                            body="Bonjour.", **copie)
        self.env.flush_all()
        self.assertEqual(self.env["mail.message"].sudo().search_count([]), avant,
                         "rien ne doit partir quand la copie est refusée")

    def test_le_telephone_sans_copie_part_comme_avant(self):
        with coeur_seul(self.env):
            resultat = self.as_owner().with_context(
                mail_notify_force_send=False).mobile_compose(
                    to=["client@acme.test"], subject="Sans copie",
                    body="Bonjour.")
        self.assertTrue(resultat["ok"])

    def test_le_telephone_prepare_la_copie_dans_le_a_et_l_annonce(self):
        recu = self.env["bf.email"].with_user(self.owner).create(dict(
            self._vals(subject="Fil au téléphone", sender="Client <client@acme.test>",
                       direction="in", status="new", root=False,
                       body="Bonjour à tous.", uid="903"),
            email_to="owner@test.invalid",
            email_cc="Collègue <collegue@acme.test>",
        ))
        with coeur_seul(self.env):
            prep = recu.with_user(self.owner).mobile_reply_prepare("reply_all")
            config = self.as_owner().get_mobile_config()
        self.assertEqual(prep["cc"], [])
        self.assertIn("collegue@acme.test", [p["email"] for p in prep["to"]])
        self.assertIs(config["copies"], False)

    def test_un_programme_avec_copie_est_retenu_sans_pont(self):
        """🔴 Programmé avant la pose du pont, il garde son Cc dans ses
        paramètres. Sans le pont, la liste blanche du noyau le jetterait : il
        est retenu, à l'envoi immédiat comme au cron."""
        tache = self.env["project.task"].create({"name": "Tâche programmée"})
        programme = self.env["mail.scheduled.message"].sudo().create({
            "model": "project.task", "res_id": tache.id,
            "author_id": self.owner.partner_id.id,
            "subject": "Avec copie programmée", "body": "<p>Bonjour</p>",
            "scheduled_date": fields.Datetime.now() + timedelta(days=1),
            "notification_parameters": json.dumps(
                {"recipient_cc_ids": [self.partner.id]}),
        })
        with coeur_seul(self.env):
            self.assertTrue(programme._bf_copies_sans_pont())
            with self.assertRaises(UserError):
                programme._bf_garde_du_fil_cite(raise_exception=True)
            self.assertFalse(programme._bf_garde_du_fil_cite(raise_exception=False))
        if "cc" in self.env["mail.compose.message"]._bf_champs_destinataires():
            self.assertFalse(programme._bf_copies_sans_pont(),
                             "avec le pont, la copie part : rien à retenir")

    def test_le_module_oca_sans_pont_bloque_tout_envoi(self):
        """Pont désinstallé ou absent, module OCA présent : rien ne part."""
        tache = self.env["project.task"].create({"name": "Tâche sans pont"})
        composeur = self.env["mail.compose.message"].with_user(self.owner).create({
            "model": "project.task", "res_ids": repr([tache.id]),
            "composition_mode": "comment", "subject": "Sans pont",
            "body": "<p>Bonjour</p>",
            "partner_ids": [(6, 0, self.partner.ids)],
        })
        avant = self.env["mail.message"].sudo().search_count([])
        with coeur_seul(self.env, oca=True), self.assertRaises(UserError):
            composeur._action_send_mail()
        self.env.flush_all()
        self.assertEqual(self.env["mail.message"].sudo().search_count([]), avant)

    def test_repondre_a_tous_verse_la_copie_dans_le_a(self):
        """Au poste, la copie conforme passe dans le « À », que le composeur
        montre avant l'envoi : personne ne disparaît sans qu'on le voie."""
        recu = self.env["bf.email"].with_user(self.owner).create(dict(
            self._vals(subject="Fil à plusieurs", sender="Client <client@acme.test>",
                       direction="in", status="new", root=False,
                       body="Bonjour à tous.", uid="901"),
            email_to="owner@test.invalid",
            email_cc="Collègue <collegue@acme.test>",
        ))
        with coeur_seul(self.env):
            ctx = recu.with_user(self.owner).action_reply_all()["context"]
        self.assertNotIn("default_partner_cc_ids", ctx)
        a = self.env["res.partner"].browse(ctx["default_partner_ids"][0][2])
        self.assertIn("collegue@acme.test", a.mapped("email"))
        self.assertIn("client@acme.test", a.mapped("email"))

    def test_la_citation_va_dans_le_corps(self):
        """Sans ``mail_quoted_reply``, la citation est posée en corps par
        défaut. Un transfert, surtout, ne doit pas s'ouvrir vide."""
        recu = self.env["bf.email"].with_user(self.owner).browse(self.inbound.id)
        with coeur_seul(self.env):
            for action in (recu.action_reply, recu.action_forward):
                with self.subTest(action=action.__name__):
                    ctx = action()["context"]
                    self.assertNotIn("is_quoted_reply", ctx)
                    self.assertTrue(ctx.get("default_body"))


@tagged("post_install", "-at_install")
class TestGroupeSansPont(RecipientGroupCase):

    def test_un_groupe_en_cci_est_refuse_a_l_envoi(self):
        self.groupe.recipient_field = "bcc"
        composeur = self._composeur(self.alice)
        composeur.bf_recipient_group_ids = [(6, 0, self.groupe.ids)]
        with coeur_seul(self.env), self.assertRaises(UserError):
            composeur._bf_expand_recipient_groups()

    def test_un_groupe_en_a_se_deplie_comme_avant(self):
        composeur = self._composeur(self.alice)
        composeur.bf_recipient_group_ids = [(6, 0, self.groupe.ids)]
        with coeur_seul(self.env):
            composeur._bf_expand_recipient_groups()
        self.assertEqual(composeur.partner_ids, self.membres)
