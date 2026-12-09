"""Courriel rédigé : sans habillage pour l'externe.

Ce qu'une personne écrit dans le chatter
part chez un client comme un courriel ordinaire, le corps et la signature.
L'habillage de la société reste aux avis automatiques et à l'équipe.

Les essais passent par le vrai chemin d'envoi (``message_post`` puis les
``mail.mail`` créés), avec ``msg_vals`` (envoi immédiat) ET sans (envoi
différé quand ``mail_post_defer`` est installé), parce que la
règle lit l'un ou l'autre.
"""

from markupsafe import Markup

from odoo.tests import TransactionCase, tagged


@tagged("post_install", "-at_install")
class TestCourrielRedige(TransactionCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        Users = cls.env["res.users"].with_context(no_reset_password=True)
        groupes = [cls.env.ref("base.group_user").id,
                   cls.env.ref("base.group_partner_manager").id]
        cls.auteur = Users.create({
            "name": "Rédactrice Essai",
            "login": "redige.auteur@test.invalid",
            "email": "redactrice@societe-a.test",
            "groups_id": [(6, 0, groupes)],
        })
        # Même parade que test_send_as : la création re-rend la signature.
        cls.auteur.sudo().write({"signature": "<p>-- <br/>Signature Rédactrice</p>"})
        cls.collegue = Users.create({
            "name": "Collègue Essai",
            "login": "redige.collegue@test.invalid",
            "email": "collegue@societe-a.test",
            "notification_type": "email",
            "groups_id": [(6, 0, groupes)],
        })
        cls.client = cls.env["res.partner"].create({
            "name": "Client Essai", "email": "client@ailleurs.test"})
        cls.fiche = cls.env["res.partner"].create({
            "name": "Fiche porteuse", "email": "porteuse@ailleurs.test"})
        cls.env["ir.config_parameter"].sudo().set_param(
            "bf_email.courriel_redige_sans_habillage", "1")

    # ------------------------------------------------------------------
    def _poster(self, corps="<p>Bonjour, voici le suivi.</p>", **kw):
        valeurs = {
            # Markup : un `str` est échappé par message_post (Odoo 18), et la
            # citation n'existerait plus que comme texte.
            "body": Markup(corps),
            "partner_ids": [self.client.id, self.collegue.partner_id.id],
            "message_type": "comment",
            "subtype_xmlid": "mail.mt_comment",
        }
        valeurs.update(kw)
        # mail_defer_seconds=0 : notification immédiate, donc AVEC msg_vals.
        # ⚠️ mail_notify_force_send=False : sinon le cœur envoie tout de suite,
        # et en essai le mail.mail envoyé se supprime (auto_delete) avant d'être
        # lu — les essais ne trouvaient rien.
        fiche = self.fiche.with_user(self.auteur).with_context(
            mail_defer_seconds=0, mail_notify_force_send=False)
        return fiche.message_post(**valeurs)

    def _courriel(self, message, partenaire):
        mails = self.env["mail.mail"].sudo().search(
            [("mail_message_id", "=", message.id)])
        mail = mails.filtered(lambda m: partenaire in m.recipient_ids)
        self.assertEqual(len(mail), 1, "un courriel par destinataire attendu")
        return mail.body_html or ""

    def _est_nu(self, corps):
        """La marque du gabarit rédigé, pas l'absence d'une table : une vraie
        signature (carte de bf_multi_company_email) en porte une."""
        return 'data-bf-redige="1"' in corps

    # ------------------------------------------------------------------
    def test_le_client_recoit_le_corps_et_la_signature_sans_habillage(self):
        message = self._poster()
        corps = self._courriel(message, self.client)
        self.assertIn("voici le suivi", corps)
        self.assertEqual(corps.count("Signature Rédactrice"), 1)
        self.assertTrue(self._est_nu(corps), corps[:400])
        self.assertNotIn("<table", corps, "aucune coquille autour du corps")

    def test_le_collegue_interne_garde_l_habillage(self):
        message = self._poster()
        corps = self._courriel(message, self.collegue.partner_id)
        self.assertIn("voici le suivi", corps)
        self.assertFalse(self._est_nu(corps))

    def test_une_mise_en_page_imposee_garde_l_habillage(self):
        message = self._poster(email_layout_xmlid="mail.mail_notification_light")
        self.assertFalse(self._est_nu(self._courriel(message, self.client)))

    def test_une_note_qui_mentionne_le_client_garde_l_habillage(self):
        message = self._poster(subtype_xmlid="mail.mt_note")
        corps = self._courriel(message, self.client)
        self.assertIn("voici le suivi", corps)
        self.assertFalse(self._est_nu(corps))

    def test_un_courriel_de_type_email_part_nu(self):
        """Le chemin le plus fréquent en production : message_type « email »."""
        message = self._poster(message_type="email")
        self.assertTrue(self._est_nu(self._courriel(message, self.client)))

    def test_un_avis_automatique_en_discussions_garde_l_habillage(self):
        message = self._poster(message_type="auto_comment")
        self.assertFalse(self._est_nu(self._courriel(message, self.client)))

    def test_un_suivi_de_valeurs_garde_l_habillage(self):
        fiche = self.fiche.with_user(self.auteur)
        message = self._poster()
        valeurs = fiche._notify_by_email_prepare_rendering_context(message, msg_vals=False)
        valeurs["tracking_values"] = [("Étape", "Avant", "Après")]
        self.assertFalse(fiche._bf_courriel_redige(
            message, {"recipients": [self.client.id]}, False, valeurs))
        self.assertTrue(fiche._bf_courriel_redige(
            message, {"recipients": [self.client.id]}, False, {}))

    def test_un_collegue_dans_le_meme_courriel_ne_l_habille_pas(self):
        """Composeur Cc/Cci : un seul courriel pour tous ; le client le lit."""
        fiche = self.fiche.with_user(self.auteur)
        message = self._poster()
        groupe = {"recipients": [self.client.id, self.collegue.partner_id.id]}
        self.assertTrue(fiche._bf_courriel_redige(message, groupe, False, {}))
        self.assertFalse(fiche._bf_courriel_redige(
            message, {"recipients": [self.collegue.partner_id.id]}, False, {}))

    def test_l_interrupteur_rend_l_habillage(self):
        self.env["ir.config_parameter"].sudo().set_param(
            "bf_email.courriel_redige_sans_habillage", "0")
        message = self._poster()
        self.assertFalse(self._est_nu(self._courriel(message, self.client)))

    def test_la_signature_passe_au_dessus_de_la_citation(self):
        message = self._poster(
            corps="<p>Ma réponse</p><blockquote>Le message d'origine</blockquote>")
        corps = self._courriel(message, self.client)
        self.assertTrue(self._est_nu(corps))
        self.assertEqual(corps.count("Signature Rédactrice"), 1)
        self.assertLess(corps.index("Signature Rédactrice"), corps.index("<blockquote"))
        self.assertNotIn("&lt;div", corps)

    def test_l_envoi_differe_sans_msg_vals_suit_la_meme_regle(self):
        """Le chemin de la production : mail_post_defer, puis la file."""
        if not self.env["ir.module.module"].sudo().search_count([
                ("name", "=", "mail_post_defer"), ("state", "=", "installed")]):
            self.skipTest("mail_post_defer (OCA) n'est pas installé : rien n'est différé")
        fiche = self.fiche.with_user(self.auteur)
        message = fiche.message_post(
            body=Markup("<p>Envoi différé.</p>"),
            partner_ids=[self.client.id, self.collegue.partner_id.id],
            message_type="comment", subtype_xmlid="mail.mt_comment")
        planifies = self.env["mail.message.schedule"].sudo().search(
            [("mail_message_id", "=", message.id)])
        self.assertTrue(planifies, "mail_post_defer aurait dû différer l'envoi")
        planifies._send_notifications()
        self.assertTrue(self._est_nu(self._courriel(message, self.client)))
        self.assertFalse(self._est_nu(self._courriel(message, self.collegue.partner_id)))
