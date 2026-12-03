"""Le Cc et le Cci du composeur mobile et des envois programmés.

Extraits de ``bf_email_management`` 18.0.11.77.5 (``test_mobile_compositeur``)
avec le code qu'ils mesurent. La scène est celle du cœur
(``CompositeurMobileCase``) : mêmes identités, même tâche suivie.
"""
import json
from datetime import timedelta

from odoo import fields
from odoo.exceptions import UserError
from odoo.tests import tagged

from odoo.addons.bf_email_management.tests.common import MobileApiCase
from odoo.addons.bf_email_management.tests.test_mobile_compositeur import (
    CompositeurMobileCase,
)
from odoo.addons.mail.tests.common import MockEmail


@tagged("post_install", "-at_install")
class TestCopiesCompositeurMobile(CompositeurMobileCase):

    def test_programmer_fige_les_copies(self):
        _courriel, resultat, _quand = self._programmer_sur_la_tache(
            "205", copies=True)
        programme = self.env["mail.scheduled.message"].sudo().browse(
            resultat["scheduled_id"])
        params = json.loads(programme.notification_parameters)
        self.assertEqual(
            set(params.get("recipient_cc_ids") or []),
            set(self._partenaire("collegue.cc@acme.test").ids))
        self.assertEqual(
            set(params.get("recipient_bcc_ids") or []),
            set(self._partenaire("discret@acme.test").ids))

    # ============================================================== Cci
    def test_le_cci_recoit_sans_paraitre_et_les_abonnes_restent_hors_du_coup(self):
        courriel = self._tache_courriel("203")
        avant = self._dernier_id()
        # ⚠️ Ni `mail.mail.email_to` ni `email_cc` ne portent jamais le Cci,
        # même quand il fuit : la fuite ne se lit qu'à la sortie SMTP, voir
        # `TestCciNeFuitPas`. Ici : le Cci est destinataire, les abonnés non.
        self._silencieux(courriel.with_user(self.owner)).mobile_reply(
            mode="reply", body="Merci, c'est noté.",
            to=["fournisseur@acme.test"], cc=["collegue.cc@acme.test"],
            bcc=["discret@acme.test"])
        envoi = self._messages_depuis(avant, "project.task", self.tache.id)
        self.assertEqual(len(envoi), 1)
        discret = self._partenaire("discret@acme.test")
        self.assertTrue(discret)
        self.assertIn(discret, envoi.recipient_bcc_ids)
        self.assertEqual(self._notifies(envoi, discret), 1,
                         "le Cci doit recevoir le courriel")
        for abonne in (self.portal.partner_id, self.suiveur):
            with self.subTest(abonne=abonne.name):
                self.assertEqual(self._notifies(envoi, abonne), 0)

    def test_un_cci_deja_destinataire_n_est_pas_double(self):
        record = self._silencieux(self.as_owner().browse(self.inbound.id))
        model, res_id = record._composer_target()
        avant = self._dernier_id()
        record.mobile_reply(mode="forward", body="Une fois.",
                            to=["double@test.invalid"],
                            bcc=["double@test.invalid"])
        envoi = self._messages_depuis(avant, model, res_id)
        self.assertFalse(envoi.recipient_bcc_ids)

    def test_le_cron_poste_le_programme_aux_seuls_destinataires_avec_copies(self):
        """🔴 Le cœur de l'affaire : le programmé part par le cron, sans aucun
        contexte du composeur, et doit pourtant partir comme l'envoi immédiat
        — Cc et Cci compris, abonnés exclus, depuis l'adresse choisie."""
        _courriel, resultat, _quand = self._programmer_sur_la_tache(
            "206", copies=True)
        programme = self.env["mail.scheduled.message"].sudo().browse(
            resultat["scheduled_id"])
        self._echu(programme)
        avant = self._dernier_id()
        # Le cron force l'envoi (`mail_notify_force_send=True`) : les courriels
        # partent et s'effacent dans la foulée. On les lit donc à la passerelle
        # SMTP, là où l'en-tête Cc et le destinataire caché existent vraiment.
        with self.mock_mail_gateway():
            self.env["mail.scheduled.message"].sudo()._post_messages_cron()
        self.assertFalse(programme.exists(), "le programmé doit être consommé")
        envoi = self._messages_depuis(avant, "project.task", self.tache.id)
        self.assertEqual(len(envoi), 1)
        self.assertIn("boite2@test.invalid", envoi.email_from)
        fournisseur = self._partenaire("fournisseur@acme.test")
        collegue = self._partenaire("collegue.cc@acme.test")
        discret = self._partenaire("discret@acme.test")
        self.assertEqual(envoi.recipient_cc_ids, collegue)
        self.assertEqual(envoi.recipient_bcc_ids, discret)
        for destinataire in (fournisseur, collegue, discret):
            with self.subTest(destinataire=destinataire.email):
                self.assertEqual(self._notifies(envoi, destinataire), 1)
        for abonne in (self.portal.partner_id, self.suiveur):
            with self.subTest(abonne=abonne.name):
                self.assertEqual(self._notifies(envoi, abonne), 0)
        sortis = [m for m in self._mails if m["subject"] == envoi.subject]
        self.assertTrue(sortis, "aucun courriel n'est sorti par SMTP")

        def adresses(champ):
            """Un champ d'en-tête de tous les envois, liste ou chaîne."""
            morceaux = []
            for m in sortis:
                valeur = m.get(champ) or []
                morceaux.append(valeur if isinstance(valeur, str) else " ".join(valeur))
            return " ".join(morceaux)

        self.assertIn("collegue.cc@acme.test", adresses("email_cc"),
                      "l'en-tête Cc doit porter la copie conforme")
        self.assertNotIn("discret@acme.test", adresses("email_to"))
        self.assertNotIn("discret@acme.test", adresses("email_cc"))
        caches = [m for m in sortis
                  if "discret@acme.test" in ((m.get("headers") or {}).get("X-Odoo-Bcc") or "")]
        self.assertEqual(len(caches), 1, "le Cci reçoit un envoi à part, sans paraître")
        for m in sortis:
            with self.subTest(de=m["email_from"]):
                self.assertIn("boite2@test.invalid", m["email_from"])
        self.assertNotIn("client.portail@acme.test", adresses("email_to"))
        self.assertNotIn("suiveur@externe.test", adresses("email_to"))

    def test_le_cc_d_un_programme_du_poste_part_aussi(self):
        """Le même défaut touchait le poste : un envoi programmé avec copie
        conforme partait sans elle. Contrôle : sans le correctif, la
        copie reçoit zéro notification."""
        collegue = self.env["res.partner"].create({
            "name": "Copie du poste", "email": "copie.poste@acme.test"})
        destinataire = self.env["res.partner"].create({
            "name": "Destinataire du poste", "email": "dest.poste@acme.test"})
        self.env["mail.compose.message"].with_user(self.owner).with_context(
            default_partner_cc_ids=[(6, 0, collegue.ids)],
        ).create({
            "model": "project.task",
            "res_ids": repr([self.tache.id]),
            "composition_mode": "comment",
            "subject": "Programmé au poste",
            "body": "<p>Avec copie.</p>",
            "partner_ids": [(6, 0, destinataire.ids)],
            "partner_cc_ids": [(6, 0, collegue.ids)],
        }).action_schedule_message(
            scheduled_date=fields.Datetime.now() + timedelta(hours=3))
        programme = self.env["mail.scheduled.message"].sudo().search(
            [("subject", "=", "Programmé au poste")])
        self.assertEqual(len(programme), 1)
        self._echu(programme)
        avant = self._dernier_id()
        self.env["mail.scheduled.message"].sudo().with_context(
            mail_notify_force_send=False, mail_defer_seconds=0,
        )._post_messages_cron()
        envoi = self._messages_depuis(avant, "project.task", self.tache.id)
        self.assertEqual(len(envoi), 1)
        self.assertEqual(self._notifies(envoi, collegue), 1)

    # =================================================== relecture adverse
    def test_l_avis_d_echec_d_un_programme_ne_va_qu_a_son_auteur(self):
        """🔴 L'avis « A scheduled message could not be sent » part depuis
        l'environnement du programmé : il héritait du Cc et du Cci."""
        from unittest.mock import patch
        _c, resultat, _q = self._programmer_sur_la_tache(
            "210", copies=True)
        programme = self.env["mail.scheduled.message"].sudo().browse(resultat["scheduled_id"])
        self._echu(programme)
        avant = self._dernier_id()
        Task = type(self.env["project.task"])
        with patch.object(Task, "message_post", autospec=True,
                          side_effect=UserError("fiche devenue inaccessible")):
            self.env["mail.scheduled.message"].sudo()._post_messages_cron()
        self.env.flush_all()
        avis = self.env["mail.message"].sudo().search([("id", ">", avant)])
        self.assertTrue(avis, "le noyau doit prévenir l'auteur")
        notifies = self.env["mail.notification"].sudo().search(
            [("mail_message_id", "in", avis.ids)]).res_partner_id
        for copie in ("collegue.cc@acme.test", "discret@acme.test", "fournisseur@acme.test"):
            with self.subTest(copie=copie):
                self.assertNotIn(self._partenaire(copie), notifies)
        self.assertFalse(avis.recipient_cc_ids | avis.recipient_bcc_ids)

    def test_envoyer_maintenant_un_programme_garde_la_copie_conforme(self):
        """« Envoyer maintenant » sans envoi forcé : `mail_post_defer` reportait
        la notification, le cron la rejouait sans le contexte, et la copie
        conforme disparaissait. Pas de `mail_defer_seconds` ici, exprès."""
        _c, resultat, _q = self._programmer_sur_la_tache(
            "211", copies=True)
        programme = self.env["mail.scheduled.message"].sudo().browse(resultat["scheduled_id"])
        avant = self._dernier_id()
        programme.with_user(self.owner).post_message()
        envoi = self._messages_depuis(avant, "project.task", self.tache.id)
        self.assertEqual(len(envoi), 1)
        self.assertEqual(self._notifies(envoi, self._partenaire("collegue.cc@acme.test")), 1)
        self.assertEqual(self._notifies(envoi, self._partenaire("discret@acme.test")), 1)


@tagged("post_install", "-at_install")
class TestCciNeFuitPas(MobileApiCase, MockEmail):
    """🔴 L'adresse en Cci ne se lit que dans la copie du destinataire caché.

    Lu à la sortie SMTP simulée (``self.emails``) : pour chaque copie, le
    destinataire de l'enveloppe et la source brute. C'est le seul endroit où
    la fuite existait — ni le chatter, ni ``mail.mail``, ni ``build_email``
    ne la montrent, l'en-tête y est posé après coup sur un dictionnaire commun.
    """

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        Partner = cls.env["res.partner"]
        cls.alice = Partner.create({"name": "Alice Dest", "email": "alice@dest.test"})
        cls.bruno = Partner.create({"name": "Bruno Dest", "email": "bruno@dest.test"})
        cls.carole = Partner.create({"name": "Carole Copie", "email": "carole@copie.test"})
        cls.denis = Partner.create({"name": "Denis Cache", "email": "denis@cache.test"})
        cls.fiche = Partner.create({"name": "Fiche d'accueil", "email": "fiche@acme.test"})

    def _copies(self, sujet):
        """(destinataire SMTP, message analysé) de chaque copie sortie."""
        import email as email_lib
        from email.header import decode_header, make_header
        copies = []
        for sortie in self.emails:
            message = email_lib.message_from_string(sortie["message"])
            objet = str(make_header(decode_header(message["Subject"] or "")))
            if sujet not in objet:
                continue
            destinataires = sortie["smtp_to_list"]
            self.assertEqual(len(destinataires), 1,
                             "une copie par destinataire : %s" % destinataires)
            copies.append((destinataires[0].lower(), message))
        return copies

    def _verifier(self, sujet):
        copies = self._copies(sujet)
        livres = sorted(d for d, _m in copies)
        self.assertEqual(livres, sorted([
            "alice@dest.test", "bruno@dest.test", "carole@copie.test",
            "denis@cache.test"]), "chaque destinataire reçoit exactement une copie")
        for destinataire, message in copies:
            with self.subTest(destinataire=destinataire):
                source = message.as_string()
                if destinataire == "denis@cache.test":
                    self.assertIn("denis@cache.test", message.get("X-Odoo-Bcc", ""))
                else:
                    self.assertNotIn("denis@cache.test", source,
                                     "l'adresse cachée ne doit figurer nulle part")
                    self.assertIsNone(message.get("X-Odoo-Bcc"))
                self.assertIn("alice@dest.test", message["To"])
                self.assertIn("carole@copie.test", message["Cc"])

    def test_le_composeur_du_poste_ne_montre_pas_le_cci(self):
        with self.mock_mail_gateway():
            self.env["mail.compose.message"].with_context(
                default_partner_cc_ids=[(6, 0, self.carole.ids)],
                default_partner_bcc_ids=[(6, 0, self.denis.ids)],
                mail_create_nosubscribe=True,
            ).create({
                "model": "res.partner",
                "res_ids": repr([self.fiche.id]),
                "composition_mode": "comment",
                "subject": "Cci du poste",
                "body": "<p>Corps.</p>",
                "partner_ids": [(6, 0, (self.alice | self.bruno).ids)],
                "partner_cc_ids": [(6, 0, self.carole.ids)],
                "partner_bcc_ids": [(6, 0, self.denis.ids)],
            })._action_send_mail()
        self._verifier("Cci du poste")

    def test_une_majuscule_dans_une_adresse_ne_decale_pas_les_copies(self):
        """🔴 Relecture adverse du 2026-09-16 : `Alice@Dest.test` en « À ».

        Le noyau ne garde, par copie, que les adresses d'en-tête présentes
        dans `send_validated_to`, en minuscules. En-têtes écrits avec
        l'adresse brute, la copie d'Alice était refusée avant de dépiler la
        file de l'OCA, et chaque copie suivante partait chez le destinataire
        de la précédente — celle du Cci chez Alice, adresse cachée comprise.
        """
        self.alice.email = "Alice@Dest.test"
        self.carole.email = "Carole@COPIE.test"
        with self.mock_mail_gateway():
            self.env["mail.compose.message"].with_context(
                default_partner_cc_ids=[(6, 0, self.carole.ids)],
                default_partner_bcc_ids=[(6, 0, self.denis.ids)],
                mail_create_nosubscribe=True,
            ).create({
                "model": "res.partner",
                "res_ids": repr([self.fiche.id]),
                "composition_mode": "comment",
                "subject": "Cci et majuscules",
                "body": "<p>Corps.</p>",
                "partner_ids": [(6, 0, (self.alice | self.bruno).ids)],
                "partner_cc_ids": [(6, 0, self.carole.ids)],
                "partner_bcc_ids": [(6, 0, self.denis.ids)],
            })._action_send_mail()
        self._verifier("Cci et majuscules")

    def test_le_telephone_ne_montre_pas_le_cci(self):
        with self.mock_mail_gateway():
            self.as_owner().browse(self.inbound.id).mobile_reply(
                mode="forward", body="Transfert avec copie cachée.",
                subject="Cci du téléphone",
                to=["alice@dest.test", "bruno@dest.test"],
                cc=["carole@copie.test"], bcc=["denis@cache.test"])
        self._verifier("Cci du téléphone")
