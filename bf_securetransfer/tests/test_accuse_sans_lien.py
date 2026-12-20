"""L'expéditeur ne garde aucune copie complète du lien du destinataire.

Règle : l'accusé « Votre transfert est en ligne » ne porte plus le lien, avec ou
sans code destinataire, avec ou sans destinataire nommé. Le gabarit livré ne le porte plus ; un garde
masque le jeton avant l'envoi si un gabarit retouché le remet.

Rien ne part : les courriels restent en file et se lisent dans ``mail.mail``.
"""
import base64
import importlib.util
import json
import os
import shutil
import subprocess
from email import message_from_bytes
from email import policy as email_policy

from odoo.exceptions import UserError
from odoo.tests import TransactionCase, tagged

from odoo.addons.bf_securetransfer.models.secure_transfer import SHARE_TOKEN_MASK

EXPEDITEUR = "expediteur-accuse@example.test"
RACINE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def _migration(version="18.0.1.30.0"):
    chemin = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                          "migrations", version, "end-migrate.py")
    spec = importlib.util.spec_from_file_location(
        "_mig_bf_securetransfer_" + version.replace(".", "_"), chemin)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


# Forme stockée d'avant la 1.30.0 (balises vides fermées par l'éditeur, `<br>`).
AVANT = (
    '<t t-set="logo_src" t-value="False"/>\n'
    '                <t t-set="share" t-value="object._share_url()"></t>\n'
    '<t t-set="contenu">\n'
    '                        </table>\n'
    '                        <p style="margin:24px 0;">\n'
    '                            <a t-att-href="share" t-attf-style="background-color:#{bouton}; '
    'color:#ffffff;">\n'
    '                                Consulter le transfert</a>\n'
    '                        </p>\n'
    '                        <p style="color:#777; font-size:12px;">Lien de partage :<br>\n'
    '                            <a t-att-href="share" t-out="share" '
    'style="word-break:break-word;overflow-wrap:anywhere;"></a></p>\n'
    '                        <p>Échéance : <strong>x</strong></p>\n'
    '</t>'
)


@tagged("post_install", "-at_install")
class TestAccuseSansLien(TransactionCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.env["res.lang"]._activate_lang("fr_CA")
        cls.env["ir.module.module"]._load_module_terms(
            ["bf_securetransfer"], ["fr_CA"], overwrite=True)
        cls.env.user.lang = "fr_CA"
        cls.brand = cls.env.ref("bf_securetransfer.brand_default")
        icp = cls.env["ir.config_parameter"].sudo()
        icp.set_param("bf_securetransfer.quota_daily_transfers_per_ip", "500")
        icp.set_param("bf_securetransfer.quota_daily_transfers_per_sender", "500")
        icp.set_param("bf_securetransfer.require_recipient_otp", "0")
        icp.set_param("bf_securetransfer.require_sender_otp", "0")

    _n = 0

    def _transfert(self, destinataires=True, **vals):
        type(self)._n += 1
        valeurs = {
            "sender_name": "Expéditeur",
            "sender_email": EXPEDITEUR,
            "recipient_emails": ("dest-accuse-%d@example.test" % self._n)
            if destinataires else "",
            "message": "CONTENU",
            "retention_days": 7,
        }
        force = vals.pop("force_recipient_otp", False)
        valeurs.update(vals)
        transfer = self.env["secure.transfer"].api_create(
            self.brand, valeurs, "203.0.113.10", "essai/1.0", "fr_CA")
        if force:
            transfer.force_recipient_otp = True
        transfer.action_finalize()
        return transfer

    def _courriels(self, transfer):
        return self.env["mail.mail"].sudo().search([
            ("model", "=", "secure.transfer"), ("res_id", "=", transfer.id)])

    def _accuse(self, transfer):
        accuse = self._courriels(transfer).filtered(
            lambda m: (m.email_to or "").strip() == EXPEDITEUR)
        self.assertEqual(len(accuse), 1, "un seul accusé à l'expéditeur")
        return accuse

    def _sans_jeton(self, accuse, token):
        self.assertNotIn(token, accuse.body_html or "")
        self.assertNotIn(token, accuse.mail_message_id.body or "")
        self.assertNotIn("/s/%s" % token, accuse.body_html or "")

    # ------------------------------------------------------------- la règle
    def test_accuse_sans_lien_avec_destinataire(self):
        t = self._transfert()
        accuse = self._accuse(t)
        self._sans_jeton(accuse, t.sudo().token)
        self.assertIn("Transfert envoyé", accuse.body_html or "")
        self.assertIn(t.name, accuse.body_html or "")
        # Le courriel du destinataire garde son vrai lien tant qu'il est en file.
        lien = self._courriels(t) - accuse
        self.assertTrue(lien)
        self.assertIn(t.sudo().token, lien.body_html or "")

    def test_accuse_sans_lien_avec_code_destinataire(self):
        t = self._transfert(force_recipient_otp=True)
        self._sans_jeton(self._accuse(t), t.sudo().token)

    def test_accuse_sans_lien_sans_destinataire(self):
        """Même quand aucun destinataire n'a reçu de
        courriel, l'accusé ne porte pas le lien."""
        t = self._transfert(destinataires=False)
        self.assertEqual(len(self._courriels(t)), 1)
        self._sans_jeton(self._accuse(t), t.sudo().token)

    def test_gabarit_retouche_masque_quand_meme(self):
        """Un locataire remet le lien dans son accusé : le garde masque le
        jeton avant l'envoi, au lieu de le livrer à l'expéditeur."""
        gabarit = self.env.ref("bf_securetransfer.mail_template_transfer_receipt")
        retouche = ('<p>Votre lien : <a t-att-href="object._share_url()" '
                    't-out="object._share_url()"/></p>')
        for lang in ("en_US", "fr_CA"):
            gabarit.with_context(lang=lang).body_html = retouche
        t = self._transfert()
        accuse = self._accuse(t)
        self._sans_jeton(accuse, t.sudo().token)
        self.assertIn("/s/%s" % SHARE_TOKEN_MASK, accuse.body_html or "")

    def test_gabarit_livre_ne_calcule_plus_le_lien(self):
        gabarit = self.env.ref("bf_securetransfer.mail_template_transfer_receipt")
        self.env.cr.execute("SELECT body_html FROM mail_template WHERE id = %s",
                            [gabarit.id])
        for lang, corps in self.env.cr.fetchone()[0].items():
            with self.subTest(lang=lang):
                self.assertNotIn("_share_url", corps)
                self.assertNotIn('t-att-href="share"', corps)

    # ------------------------------------------------------- écran unique
    def test_sans_destinataire_le_lien_est_montre_une_fois(self):
        """L'accusé ne porte plus le lien : un envoi sans destinataire nommé
        montre le lien une fois à l'écran, et le journal le dit."""
        t = self._transfert(destinataires=False)
        self.assertTrue(t._link_shown_once())
        action = t._action_link_once()
        self.assertEqual(action["tag"], "bf_securetransfer.zk_link")
        self.assertTrue(action["params"]["plain"])
        self.assertIn("/s/%s" % t.sudo().token, action["params"]["url"])
        self.assertIn("link_shown", t.access_log_ids.mapped("action"))

    def test_avec_destinataire_pas_d_ecran(self):
        t = self._transfert()
        self.assertFalse(t._link_shown_once())

    def test_send_now_rend_l_ecran_sans_destinataire(self):
        """Le bouton « Envoyer » d'un brouillon gardé passe par le même écran."""
        t = self.env["secure.transfer"].api_create(
            self.brand, {"sender_name": "Expéditeur", "sender_email": EXPEDITEUR,
                         "recipient_emails": "", "message": "CONTENU",
                         "retention_days": 7},
            "203.0.113.10", "essai/1.0", "fr_CA")
        action = t.action_send_now()
        self.assertEqual(action.get("tag"), "bf_securetransfer.zk_link")
        self.assertTrue(action["params"]["plain"])

    def test_objet_retouche_masque_aussi(self):
        gabarit = self.env.ref("bf_securetransfer.mail_template_transfer_receipt")
        gabarit.subject = "{{ object._share_url() }}"
        t = self._transfert()
        accuse = self._courriels(t).filtered(
            lambda m: (m.email_to or "").strip() == EXPEDITEUR)
        self.assertNotIn(t.sudo().token, accuse.subject or "")

    # ----------------------------------------------------------- Reply-To
    def test_reply_to_des_liens_est_la_marque(self):
        t = self._transfert()
        lien = self._courriels(t).filtered(
            lambda m: (m.email_to or "").strip() != EXPEDITEUR)
        self.assertTrue(lien)
        for m in lien:
            self.assertNotIn(EXPEDITEUR, m.reply_to or "")

    # --------------------------------------- réponse qui cite le lien
    def test_reponse_qui_cite_le_lien_est_masquee_avant_notification(self):
        """La réponse d'un destinataire revient au fil du transfert (catchall
        de la marque) : ni le message stocké ni l'avis aux abonnés ne portent
        le lien."""
        t = self._transfert()
        expediteur = self.env["res.partner"].create(
            {"name": "Abonné", "email": "abonne-accuse@example.test"})
        t.message_subscribe(partner_ids=expediteur.ids)
        token = t.sudo().token
        avant = self.env["mail.mail"].sudo().search([]).ids
        message = t.message_post(
            body="Merci !<br>&gt; Télécharger : %s" % t._share_url(),
            subject="Re: lien %s" % token,
            message_type="email", subtype_xmlid="mail.mt_comment",
            author_id=self.env["res.partner"].create(
                {"name": "Dest", "email": "dest-reponse@example.test"}).id)
        self.assertNotIn(token, message.body or "")
        self.assertNotIn(token, message.subject or "")
        self.assertIn(SHARE_TOKEN_MASK, message.body or "")
        self.env["mail.message.schedule"].sudo().search(
            [("mail_message_id", "=", message.id)])._send_notifications()
        for m in self.env["mail.mail"].sudo().search([("id", "not in", avant)]):
            self.assertNotIn(token, m.body_html or "")
            self.assertNotIn(token, m.subject or "")


    # ------------------------------------- Reply-To sans adresse de marque
    def _sans_adresse(self, courriel_societe=False, domaine=False):
        """Marque sans adresse ; la société avec ou sans courriel, avec ou
        sans domaine d'alias."""
        self.brand.sudo().email_from = False
        societe = self.brand.company_id.sudo()
        societe.partner_id.email = courriel_societe
        if domaine:
            domaine = self.env["mail.alias.domain"].sudo().create({
                "name": "reponses-accuse.example.test",
                "catchall_alias": "catchall-accuse",
                "bounce_alias": "bounce-accuse",
                "default_from": "notifications-accuse",
            })
        societe.alias_domain_id = domaine
        return societe

    def _liens(self, transfer, expediteur=EXPEDITEUR):
        lien = self._courriels(transfer).filtered(
            lambda m: (m.email_to or "").strip() != expediteur)
        self.assertTrue(lien, "le courriel de lien est parti")
        return lien

    def test_reply_to_boite_de_la_societe_meme_si_c_est_l_expediteur(self):
        """Société d'une personne : son courriel est celui de l'expéditeur.
        C'est une boîte partagée, jamais traitée comme l'adresse personnelle
        de l'expéditeur : l'envoi part, la réponse va à la société."""
        societe = self._sans_adresse(courriel_societe=EXPEDITEUR, domaine=True)
        t = self._transfert()
        self.assertEqual(t._reply_to_brand(), societe.email_formatted)
        self.assertFalse(t._reply_would_reach_sender())
        for m in self._liens(t):
            self.assertEqual(m.reply_to, societe.email_formatted)

    def test_reply_to_boite_de_la_marque_meme_si_c_est_l_expediteur(self):
        """La marque porte l'adresse de l'expéditeur lui-même : c'est la boîte
        de la marque, le Reply-To la garde."""
        self._sans_adresse(domaine=True)
        self.brand.sudo().email_from = EXPEDITEUR
        t = self._transfert()
        self.assertEqual(t._reply_to_brand(), EXPEDITEUR)
        for m in self._liens(t):
            self.assertEqual(m.reply_to, EXPEDITEUR)

    def test_usager_qui_partage_le_courriel_de_la_societe_envoie(self):
        """L'usager a le courriel de la société, la marque n'a pas
        d'adresse, et il n'y a aucun domaine d'alias. Son envoi du backend
        part, avec la société en Reply-To."""
        commun = "boite-commune@example.test"
        societe = self._sans_adresse(courriel_societe=commun)
        self.assertFalse(societe.catchall_formatted)
        usager = self.env["res.users"].with_context(no_reset_password=True).create({
            "name": "Usager commun", "login": "st-usager-commun", "email": commun,
            "groups_id": [(6, 0, [
                self.env.ref("base.group_user").id,
                self.env.ref("bf_securetransfer.group_securetransfer_user").id])]})
        t = self.env["secure.transfer"].api_create(
            self.brand, {"sender_name": "Usager commun", "sender_email": commun,
                         "recipient_emails": "dest-commune@example.test",
                         "message": "CONTENU", "retention_days": 7},
            "203.0.113.10", "essai/1.0", "fr_CA")
        t.sudo().operator_id = usager
        t = t.with_user(usager).sudo()
        self.assertEqual(t._reply_to_brand(), societe.email_formatted)
        self.assertFalse(t._reply_would_reach_sender())
        t.action_finalize()
        self.assertEqual(t.state, "active")
        liens = self._liens(t, expediteur=commun)
        for m in liens:
            self.assertEqual(m.reply_to, societe.email_formatted)
            self.assertIn(commun, m.email_from or "")

    def test_sans_aucune_adresse_l_envoi_qui_reviendrait_a_l_expediteur_est_refuse(self):
        """Ni marque, ni société, ni domaine d'alias, et le From retombe sur
        l'usager qui est l'expéditeur (envoi du backend) : la réponse lui
        reviendrait avec le lien. L'envoi est refusé, rien ne part."""
        self._sans_adresse()
        self.env.user.partner_id.email = "operateur-accuse@example.test"
        t = self.env["secure.transfer"].api_create(
            self.brand, {"sender_name": "Opérateur",
                         "sender_email": "operateur-accuse@example.test",
                         "recipient_emails": "dest-refus@example.test",
                         "message": "CONTENU", "retention_days": 7},
            "203.0.113.10", "essai/1.0", "fr_CA")
        self.assertFalse(t._reply_to_brand())
        self.assertTrue(t._reply_would_reach_sender())
        with self.assertRaisesRegex(UserError, "adresse personnelle"):
            t.action_finalize()
        self.assertFalse(self._courriels(t))

    def test_sans_aucune_adresse_le_from_de_l_operateur_est_refuse(self):
        """Sans boîte partagée, le From retombe sur l'usager qui envoie. Même
        quand l'expéditeur nommé est quelqu'un d'autre, c'est une adresse
        personnelle : l'opérateur recevrait la réponse et le lien. Refusé."""
        self._sans_adresse()
        usager = self.env["res.users"].with_context(no_reset_password=True).create({
            "name": "Opérateur", "login": "st-operateur-pour-autrui",
            "email": "operateur-pour-autrui@example.test", "lang": "fr_CA",
            "groups_id": [(6, 0, [
                self.env.ref("base.group_user").id,
                self.env.ref("bf_securetransfer.group_securetransfer_user").id])]})
        t = self.env["secure.transfer"].api_create(
            self.brand, {"sender_name": "Expéditeur", "sender_email": EXPEDITEUR,
                         "recipient_emails": "dest-refus-op@example.test",
                         "message": "CONTENU", "retention_days": 7},
            "203.0.113.10", "essai/1.0", "fr_CA")
        t = t.with_user(usager).sudo()
        self.assertTrue(t._reply_would_reach_sender())
        with self.assertRaisesRegex(UserError, "adresse personnelle"):
            t.action_finalize()
        self.assertFalse(self._courriels(t))
        # L'usager système n'est la boîte de personne : le même envoi, lancé
        # par une tâche planifiée, n'est pas une adresse personnelle.
        self.assertFalse(t.with_user(self.env.ref("base.user_root")).sudo()
                         ._reply_would_reach_sender())

    def test_adresses_personnelles_comptent_l_operateur(self):
        operateur = self.env["res.users"].with_context(no_reset_password=True).create({
            "name": "Opérateur", "login": "st-operateur-perso",
            "email": "Operateur-Perso@Example.test"})
        t = self.env["secure.transfer"].api_create(
            self.brand, {"sender_name": "Expéditeur", "sender_email": EXPEDITEUR,
                         "recipient_emails": "dest-perso@example.test",
                         "message": "CONTENU", "retention_days": 7},
            "203.0.113.10", "essai/1.0", "fr_CA")
        t.sudo().operator_id = operateur
        self.assertIn("operateur-perso@example.test", t._adresses_personnelles())
        self.assertIn(EXPEDITEUR, t._adresses_personnelles())

    def test_sans_aucune_adresse_un_from_qui_n_est_pas_personnel_passe(self):
        """Envoi de la page publique : l'usager public n'a pas d'adresse, le
        From n'est l'adresse de personne. L'envoi part, et ni la réponse ni
        le From ne vont à l'expéditeur."""
        self._sans_adresse()
        public = self.env.ref("base.public_user")
        self.assertFalse(public.email)
        t = self.env["secure.transfer"].with_user(public).sudo().api_create(
            self.brand, {"sender_name": "Expéditeur", "sender_email": EXPEDITEUR,
                         "recipient_emails": "dest-public@example.test",
                         "message": "CONTENU", "retention_days": 7},
            "203.0.113.10", "essai/1.0", "fr_CA")
        self.assertFalse(t._reply_would_reach_sender())
        t.action_finalize()
        for m in self._liens(t):
            self.assertNotIn(EXPEDITEUR, m.reply_to or "")
            self.assertNotIn(EXPEDITEUR, m.email_from or "")

    # ------------------------------- pièces d'une réponse (original .eml)
    @staticmethod
    def _reponse_encodee(token, url, in_reply_to=None):
        """Une réponse qui cite le lien SANS que le jeton y paraisse en clair :
        texte en quoted-printable coupé au milieu du jeton, HTML en base64,
        objet en mots encodés coupés au milieu du jeton."""
        html = base64.encodebytes((
            "<p>Merci é</p><blockquote>Télécharger : <a href=\"%s\">%s</a>"
            "</blockquote>" % (url, url)).encode()).decode()
        prefixe = url[:-len(token)]
        lignes = [
            "From: Dest <dest-reponse-eml@example.test>",
            "To: marque@example.test",
            "Subject: =?utf-8?q?Re=3A_lien_=C3=A9_%s?= =?utf-8?q?%s?=" % (
                token[:16], token[16:]),
            "Message-ID: <reponse-eml-%s@example.test>" % token[:6],
        ]
        if in_reply_to:
            lignes += ["In-Reply-To: %s" % in_reply_to,
                       "References: %s" % in_reply_to]
        lignes += [
            "MIME-Version: 1.0",
            'Content-Type: multipart/alternative; boundary="frontiere"',
            "",
            "--frontiere",
            'Content-Type: text/plain; charset="utf-8"',
            "Content-Transfer-Encoding: quoted-printable",
            "",
            "Merci !",
            "> T=C3=A9l=C3=A9charger : %s%s=" % (prefixe, token[:10]),
            "%s" % token[10:],
            "",
            "--frontiere",
            'Content-Type: text/html; charset="utf-8"',
            "Content-Transfer-Encoding: base64",
            "",
            html,
            "--frontiere--",
            "",
        ]
        brut = "\r\n".join(lignes)
        assert token not in brut, "le jeton ne doit pas y être en clair"
        return brut

    def _sans_jeton_decode(self, octets, token):
        msg = message_from_bytes(octets, policy=email_policy.SMTP)
        self.assertNotIn(token, str(msg["Subject"]))
        vus = 0
        for part in msg.walk():
            if part.is_multipart():
                continue
            contenu = part.get_content()
            self.assertNotIn(token, contenu)
            self.assertIn(SHARE_TOKEN_MASK, contenu)
            vus += 1
        self.assertEqual(vus, 2)

    def test_original_eml_joint_masque_avant_stockage(self):
        """Serveur entrant « Garder l'original » : la passerelle joint
        ``original_email.eml`` (``message.as_string()``, une chaîne). Le jeton
        cité y est masqué, même encodé, avant stockage et avis."""
        t = self._transfert()
        token = t.sudo().token
        brut = self._reponse_encodee(token, t._share_url())
        binaire = bytes(range(256)) * 8
        message = t.message_post(
            body="Merci !", message_type="email",
            subtype_xmlid="mail.mt_comment",
            attachments=[("original_email.eml", brut, {}),
                         ("photo.bin", binaire)])
        eml = message.attachment_ids.filtered(
            lambda a: a.name == "original_email.eml")
        self.assertEqual(len(eml), 1)
        self.assertNotIn(token.encode(), eml.raw)
        self._sans_jeton_decode(eml.raw, token)
        # Une pièce binaire qui ne porte pas le jeton reste intacte.
        photo = message.attachment_ids.filtered(lambda a: a.name == "photo.bin")
        self.assertEqual(photo.raw, binaire)

    def test_reponse_par_la_passerelle_original_garde_masque(self):
        """Le vrai chemin : une réponse au courriel de lien relevée par la
        passerelle, original gardé. Ni le message, ni l'objet, ni l'original
        joint ne portent le jeton."""
        t = self._transfert()
        token = t.sudo().token
        lien = self._courriels(t).filtered(
            lambda m: (m.email_to or "").strip() != EXPEDITEUR)[:1]
        self.assertTrue(lien.mail_message_id.message_id)
        brut = self._reponse_encodee(token, t._share_url(),
                                     in_reply_to=lien.mail_message_id.message_id)
        self.env["mail.thread"].sudo().message_process(
            False, brut.encode(), save_original=True)
        message = self.env["mail.message"].sudo().search([
            ("model", "=", "secure.transfer"), ("res_id", "=", t.id),
            ("message_id", "=", "<reponse-eml-%s@example.test>" % token[:6])])
        self.assertEqual(len(message), 1, "la réponse revient au fil du transfert")
        self.assertNotIn(token, message.body or "")
        self.assertNotIn(token, message.subject or "")
        eml = message.attachment_ids.filtered(
            lambda a: a.name == "original_email.eml")
        self.assertEqual(len(eml), 1)
        self.assertNotIn(token.encode(), eml.raw)
        self._sans_jeton_decode(eml.raw, token)

    # ------------------------------- .eml à en-tête mal formé, pièce PDF
    MAL_FORME = "Resent-To: a:b:c;;;<>@@"

    def test_eml_sans_jeton_a_en_tete_mal_forme_passe_intact(self):
        """Un en-tête mal formé fait lever la lecture moderne du courriel
        (``AttributeError``). Une pièce sans jeton n'a rien à masquer : elle
        passe intacte, au lieu d'être écartée du message."""
        t = self._transfert()
        brut = "\r\n".join([
            "From: Dest <dest-mal-forme@example.test>",
            "To: marque@example.test",
            self.MAL_FORME,
            "Subject: =?utf-8?q?Re=3A_pi=C3=A8ce?=",
            "MIME-Version: 1.0",
            'Content-Type: text/plain; charset="utf-8"',
            "Content-Transfer-Encoding: base64",
            "",
            base64.encodebytes("Merci é, rien à masquer".encode()).decode(),
            "",
        ]).encode()
        message = t.message_post(
            body="Merci !", message_type="email",
            subtype_xmlid="mail.mt_comment",
            attachments=[("original_email.eml", brut, {})])
        eml = message.attachment_ids.filtered(
            lambda a: a.name == "original_email.eml")
        self.assertEqual(len(eml), 1, "la pièce n'est pas écartée")
        self.assertEqual(eml.raw, brut)

    def test_eml_avec_jeton_a_en_tete_mal_forme_est_masque(self):
        """Même en-tête mal formé, et le jeton cité encodé (objet en mots
        encodés, corps en base64 et quoted-printable) : la pièce est relue
        en compat32 et masquée, pas écartée."""
        t = self._transfert()
        token = t.sudo().token
        brut = self._reponse_encodee(token, t._share_url()).replace(
            "To: marque@example.test\r\n",
            "To: marque@example.test\r\n%s\r\n" % self.MAL_FORME, 1)
        self.assertIn(self.MAL_FORME, brut)
        message = t.message_post(
            body="Merci !", message_type="email",
            subtype_xmlid="mail.mt_comment",
            attachments=[("original_email.eml", brut.encode(), {})])
        eml = message.attachment_ids.filtered(
            lambda a: a.name == "original_email.eml")
        self.assertEqual(len(eml), 1, "la pièce n'est pas écartée")
        self.assertNotIn(token.encode(), eml.raw)
        self.assertIn(self.MAL_FORME.encode(), eml.raw)
        self._sans_jeton_decode(eml.raw, token)

    @staticmethod
    def _pdf(url):
        """Un PDF minimal : une page, une annotation de lien dont ``/URI``
        porte ``url`` en clair, et une table ``xref`` aux positions exactes."""
        objets = [
            "<< /Type /Catalog /Pages 2 0 R >>",
            "<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
            "<< /Type /Page /Parent 2 0 R /MediaBox [0 0 200 200] "
            "/Annots [4 0 R] >>",
            "<< /Type /Annot /Subtype /Link /Rect [0 0 100 20] "
            "/A << /S /URI /URI (%s) >> >>" % url,
        ]
        sortie = b"%PDF-1.4\n"
        positions = []
        for n, corps in enumerate(objets, start=1):
            positions.append(len(sortie))
            sortie += ("%d 0 obj\n%s\nendobj\n" % (n, corps)).encode()
        xref = len(sortie)
        sortie += ("xref\n0 %d\n0000000000 65535 f \n" % (len(objets) + 1)).encode()
        for position in positions:
            sortie += ("%010d 00000 n \n" % position).encode()
        sortie += ("trailer\n<< /Size %d /Root 1 0 R >>\nstartxref\n%d\n%%%%EOF\n"
                   % (len(objets) + 1, xref)).encode()
        return sortie

    def test_pdf_joint_garde_sa_taille_et_perd_le_jeton(self):
        """Une pièce qui n'est pas un courriel : le masque a la longueur du
        jeton. Le PDF garde sa taille et ses positions (``startxref`` et la
        table ``xref`` pointent toujours au bon octet)."""
        t = self._transfert()
        token = t.sudo().token
        pdf = self._pdf(t._share_url())
        self.assertIn(token.encode(), pdf)
        message = t.message_post(
            body="Voir la pièce", message_type="email",
            subtype_xmlid="mail.mt_comment",
            attachments=[("lien.pdf", pdf, {})])
        piece = message.attachment_ids.filtered(lambda a: a.name == "lien.pdf")
        self.assertEqual(len(piece), 1)
        apres = piece.raw
        self.assertNotIn(token.encode(), apres)
        self.assertEqual(len(apres), len(pdf))
        self.assertIn(b"/URI (", apres)
        self.assertIn(SHARE_TOKEN_MASK.encode(), apres)
        # Les positions tiennent : chaque entrée de la table tombe sur son objet.
        xref = int(apres.rsplit(b"startxref\n", 1)[1].split(b"\n", 1)[0])
        self.assertTrue(apres[xref:].startswith(b"xref\n"))
        entrees = apres[xref:].split(b"\n")[3:7]
        for n, entree in enumerate(entrees, start=1):
            position = int(entree[:10])
            self.assertTrue(apres[position:].startswith(b"%d 0 obj" % n))

    # ------------------------------------ écran « une fois » (client web)
    def test_ecran_une_fois_ne_laisse_pas_le_lien_dans_l_onglet(self):
        """Odoo 18 range l'action entière (``_originalAction``, sa copie JSON)
        dans ``sessionStorage["current_action"]`` au montage de l'écran.
        ``forgetShownLink`` la récrit sans le lien, avant le montage, et garde
        ce dont le fil d'Ariane a besoin. Joué sous node, comme le fait
        ``action_service.js`` : la copie JSON prise, puis la copie de l'objet.
        Sans node, l'essai est sauté (l'image odoo:18 l'a, pour rtlcss)."""
        node = shutil.which("node")
        if not node:
            self.skipTest("node absent")
        with open(os.path.join(RACINE, "static", "src", "zk",
                               "zk_link_forget.js"), encoding="utf-8") as f:
            source = f.read()
        t = self._transfert(destinataires=False)
        action = t._action_link_once()
        scenario = """
const action = %s;
action._originalAction = JSON.stringify(action);
const copie = { ...action };
forgetShownLink(copie);
console.log(JSON.stringify({ params: copie.params,
                             rangee: copie._originalAction }));
""" % json.dumps(action)
        sortie = subprocess.run(
            [node, "--input-type=module", "-e", source + "\n" + scenario],
            capture_output=True, text=True, timeout=60, check=True).stdout
        resultat = json.loads(sortie)
        token = t.sudo().token
        self.assertNotIn(token, resultat["rangee"])
        rangee = json.loads(resultat["rangee"])
        self.assertEqual(rangee["params"]["url"], "")
        self.assertEqual(resultat["params"]["url"], "")
        # Ce que le fil d'Ariane et « Ouvrir le transfert » relisent reste.
        self.assertTrue(rangee["params"]["plain"])
        self.assertEqual(rangee["params"]["transfer_id"], t.id)
        self.assertEqual(rangee["tag"], "bf_securetransfer.zk_link")

    def test_ecran_une_fois_oublie_le_lien_apres_l_avoir_lu(self):
        """Contrat de l'écran : en mode ``plain``, il lit le lien, PUIS appelle
        ``forgetShownLink`` sur l'action reçue, dans ``setup()`` (donc avant le
        montage, où Odoo écrit la copie rangée)."""
        with open(os.path.join(RACINE, "static", "src", "zk",
                               "zk_link_action.js"), encoding="utf-8") as f:
            source = f.read()
        self.assertIn('import { forgetShownLink } from "./zk_link_forget";', source)
        setup = source[source.index("setup() {"):source.index("async copy()")]
        lu = setup.index('this.url = this.params.url || "";')
        oubli = setup.index("forgetShownLink(this.props.action);")
        self.assertLess(lu, oubli)


    def test_migration_retire_les_trois_morceaux(self):
        mig = _migration()
        apres = mig.recrire(AVANT)
        self.assertIsNotNone(apres)
        self.assertNotIn("share", apres)
        self.assertNotIn("Consulter le transfert", apres)
        self.assertNotIn("Lien de partage", apres)
        self.assertIn("Échéance", apres)
        self.assertIn('<t t-set="logo_src" t-value="False"/>\n<t t-set="contenu">', apres)
        self.assertIsNone(mig.recrire(apres), "rejouée, elle ne change rien")

    def test_migration_laisse_un_gabarit_retouche(self):
        mig = _migration()
        double = AVANT.replace("</table>\n", "</table>\n" + AVANT.split("</table>\n")[1]
                               .split("<p>Échéance")[0], 1)
        self.assertIsNone(mig.recrire(double), "deux boutons : la langue reste telle quelle")

    # --------------------------- style de coupure de l'accusé (18.0.1.30.1)
    def _corps_accuse(self):
        gabarit = self.env.ref("bf_securetransfer.mail_template_transfer_receipt")
        self.env.flush_all()
        self.env.cr.execute("SELECT body_html FROM mail_template WHERE id = %s",
                            [gabarit.id])
        return gabarit, self.env.cr.fetchone()[0]

    def test_migration_1_30_1_style_l_accuse_d_une_autre_lignee(self):
        """Forme stockée d'une lignée qui a retiré le lien de l'accusé avant la
        18.0.1.29.1 : ni lien, ni style sur la cellule du nom. La migration
        pose le style dans chaque langue ; rejouée, elle ne change rien."""
        mig = _migration("18.0.1.30.1")
        ancien, nouveau = mig.NOM
        gabarit, livre = self._corps_accuse()
        self.assertTrue(livre)
        sans_style = {}
        for lang, corps in livre.items():
            self.assertEqual(corps.count(nouveau), 1, lang)
            self.assertNotIn("_share_url", corps)
            sans_style[lang] = corps.replace(nouveau, ancien)
            self.assertNotIn("overflow-wrap:anywhere", sans_style[lang])
        self.env.cr.execute("UPDATE mail_template SET body_html = %s::jsonb WHERE id = %s",
                            [json.dumps(sans_style), gabarit.id])
        gabarit.invalidate_recordset(["body_html"])
        mig.migrate(self.env.cr, "18.0.1.30.0")
        _gabarit, apres = self._corps_accuse()
        self.assertEqual(apres, livre, "chaque langue retrouve le style")
        mig.migrate(self.env.cr, "18.0.1.30.0")
        _gabarit, rejoue = self._corps_accuse()
        self.assertEqual(rejoue, livre, "rejouée, elle ne change rien")

    def test_migration_1_30_1_recrire(self):
        mig = _migration("18.0.1.30.1")
        ancien, nouveau = mig.NOM
        forme_1_28_3 = ('<table><tr><td style="padding:6px 0; %s></td></tr></table>'
                        '<p>Échéance</p>' % ancien)
        apres = mig.recrire(forme_1_28_3)
        self.assertIsNotNone(apres)
        self.assertIn(nouveau, apres)
        self.assertEqual(apres.count("overflow-wrap:anywhere"), 1)
        self.assertIsNone(mig.recrire(apres), "second passage : rien")
        # Lignée courante : déjà stylée, laissée telle quelle.
        _gabarit, livre = self._corps_accuse()
        for lang, corps in livre.items():
            with self.subTest(lang=lang):
                self.assertIsNone(mig.recrire(corps))
        # Cellule en double (gabarit retouché) : laissée.
        self.assertIsNone(mig.recrire(forme_1_28_3 + forme_1_28_3))
