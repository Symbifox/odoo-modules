"""« Jane Doe (via Company) » sur les courriels relayés pour une personne.

Les envois passent par le vrai chemin d'Odoo (mail.mail → ir.mail_server →
smtplib simulé), avec un serveur dont le from_filter est l'adresse de
l'entreprise, comme en production : sans lui, Odoo réécrit tout le From et
l'essai ne mesurerait rien.
"""
from unittest.mock import patch

from odoo.tests import Form, TransactionCase, new_test_user, tagged
from odoo.tools import config
from odoo.tools.mail import email_split_tuples

from odoo.addons.base.tests.common import MockSmtplibCase

COMPANY_EMAIL = "bonjour-essai@example.com"


@tagged("post_install", "-at_install")
class TestSenderVia(TransactionCase, MockSmtplibCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.company = cls.env.company
        cls.company.write({"name": "Renard Essai", "email": COMPANY_EMAIL})
        cls.env["ir.config_parameter"].sudo().set_param(
            "bf_mail_company_voice.company_voice", "record")
        cls.env["ir.mail_server"].search([]).unlink()
        cls.server = cls.env["ir.mail_server"].create({
            "name": "Relais essai", "smtp_host": "smtp.example.com",
            "from_filter": COMPANY_EMAIL,
        })
        # Une personne qui a son propre serveur (une adresse personnelle sur un autre domaine).
        cls.env["ir.mail_server"].create({
            "name": "Serveur perso", "smtp_host": "smtp2.example.com",
            "from_filter": "perso@own.example",
        })
        cls.internal = new_test_user(
            cls.env, login="interne_via", groups="base.group_user",
            name="Interne Essai", email="interne_via@example.com")
        cls.external = cls.env["res.partner"].create({
            "name": "Externe Essai", "email": "externe_via@example.com"})
        cls.client = cls.env["res.partner"].create({
            "name": "Client Test", "email": "client@client.example"})
        cls.record = cls.env["res.partner"].create({
            "name": "Fiche via", "company_id": cls.company.id})

    def _mail(self, email_from, partners, author=None, record=None, **vals):
        record = record or self.record
        return self.env["mail.mail"].sudo().create(dict({
            "subject": "Re: essai", "body_html": "<p>Réponse</p>",
            "email_from": email_from,
            "author_id": (author if author is not None else self.client).id,
            "recipient_ids": [(6, 0, partners.ids)],
            "model": "res.partner", "res_id": record.id,
        }, **vals))

    def _send(self, email_from, partners, notifications=COMPANY_EMAIL, **kw):
        mail = self._mail(email_from, partners, **kw)
        self.emails = []
        with patch.dict(config.options, {"email_from": notifications}), \
                self.mock_smtplib_connection():
            mail.send(raise_exception=True)
        return {e["smtp_to_list"][0]: e for e in self.emails}

    def _from(self, sent, partner):
        return sent[partner.email]["msg_from"]

    def assertFrom(self, sent, partner, name, address=COMPANY_EMAIL):
        self.assertEqual(
            email_split_tuples(self._from(sent, partner)), [(name, address)])

    def test_par_defaut_rien_ne_change(self):
        sent = self._send('"Client Test" <client@client.example>',
                          self.internal.partner_id | self.external)
        self.assertFrom(sent, self.external, "Client Test")
        self.assertFrom(sent, self.internal.partner_id, "Client Test")

    def test_reglage_de_societe_ajoute_via(self):
        self.company.bf_sender_display = "name_via"
        sent = self._send('"Client Test" <client@client.example>', self.external)
        self.assertFrom(sent, self.external, "Client Test (via Renard Essai)")
        # L'enveloppe ne bouge pas.
        self.assertEqual(sent[self.external.email]["smtp_from"], COMPANY_EMAIL)

    def test_nom_accentue_encode(self):
        self.company.bf_sender_display = "name_via"
        sent = self._send('"Éloïse Exemple" <client@client.example>', self.external)
        self.assertFrom(sent, self.external, "Éloïse Exemple (via Renard Essai)")
        self.assertIn("=?utf-8?", sent[self.external.email]["message"].split("\n\n")[0])

    def test_preference_d_usager_par_destinataire(self):
        self.internal.bf_sender_display = "name_via"
        sent = self._send('"Client Test" <client@client.example>',
                          self.internal.partner_id | self.external)
        self.assertFrom(
            sent, self.internal.partner_id, "Client Test (via Renard Essai)")
        self.assertFrom(sent, self.external, "Client Test")

    def test_preference_d_usager_l_emporte_sur_la_societe(self):
        self.company.bf_sender_display = "name_via"
        self.internal.bf_sender_display = "name"
        sent = self._send('"Client Test" <client@client.example>',
                          self.internal.partner_id | self.external)
        self.assertFrom(sent, self.internal.partner_id, "Client Test")
        self.assertFrom(sent, self.external, "Client Test (via Renard Essai)")

    def test_personne_sur_l_adresse_de_l_entreprise(self):
        # Une interne écrit sous l'adresse de l'entreprise : relayé, prend via.
        self.company.bf_sender_display = "name_via"
        sent = self._send(f'"Interne Essai" <{COMPANY_EMAIL}>', self.external,
                          author=self.internal.partner_id)
        self.assertFrom(sent, self.external, "Interne Essai (via Renard Essai)")

    def test_adresse_propre_de_la_personne_intouchee(self):
        self.company.bf_sender_display = "name_via"
        sent = self._send('"Perso" <perso@own.example>', self.external)
        self.assertFrom(sent, self.external, "Perso", "perso@own.example")

    def test_l_entreprise_sa_signature_et_le_robot_intouches(self):
        self.company.bf_sender_display = "name_via"
        sent = self._send(f'"Renard Essai" <{COMPANY_EMAIL}>', self.external,
                          author=self.company.partner_id)
        self.assertFrom(sent, self.external, "Renard Essai")
        # Signature d'équipe, même écrite par une personne.
        sent = self._send(f'"Renard Essai, Soutien" <{COMPANY_EMAIL}>', self.external,
                          author=self.internal.partner_id)
        self.assertFrom(sent, self.external, "Renard Essai, Soutien")
        # Un cron (root) qui envoie sous un nom de personne : pas d'auteur-personne.
        sent = self._send('"Client Test" <client@client.example>', self.external,
                          author=self.env.ref("base.partner_root"))
        self.assertFrom(sent, self.external, "Client Test")

    def test_adresse_nue_etrangere_intouchee(self):
        self.company.bf_sender_display = "name_via"
        sent = self._send("client@client.example", self.external)
        self.assertNotIn("(via", self._from(sent, self.external))

    def test_via_jamais_double(self):
        self.company.bf_sender_display = "name_via"
        sent = self._send('"Client Test (via Renard Essai)" <client@client.example>',
                          self.external)
        self.assertFrom(sent, self.external, "Client Test (via Renard Essai)")

    def test_l_en_tete_prive_ne_sort_jamais(self):
        self.company.bf_sender_display = "name_via"
        sent = self._send('"Client Test" <client@client.example>',
                          self.internal.partner_id | self.external)
        for email in sent.values():
            self.assertNotIn("X-BF-Sender-Via", email["message"])

    def test_reponse_identique_avec_ou_sans_via(self):
        def reply_to():
            sent = self._send('"Client Test" <client@client.example>', self.external)
            entetes = sent[self.external.email]["message"].split("\n\n")[0]
            return [ligne for ligne in entetes.splitlines()
                    if ligne.startswith("Reply-To:")]
        sans = reply_to()
        self.company.bf_sender_display = "name_via"
        avec = reply_to()
        self.assertTrue(sans)
        self.assertEqual(sans, avec)

    def test_adresse_de_notification_distincte(self):
        # La société a une adresse que le relais ne couvre pas,
        # Odoo envoie par l'adresse de notification (email_from de la conf).
        self.company.write({"email": "info@client-sans-relais.example",
                            "bf_sender_display": "name_via"})
        self.server.from_filter = "avis@relais.example"
        sent = self._send('"Client Test" <client@client.example>', self.external,
                          notifications="avis@relais.example")
        self.assertFrom(sent, self.external, "Client Test (via Renard Essai)",
                        "avis@relais.example")

    def test_societe_qui_relaie_et_non_celle_de_la_fiche(self):
        # Fiche d'une seconde société, courriel relayé par
        # l'adresse de la première : « via » nomme celle qui relaie.
        soeur = self.env["res.company"].create({"name": "Soeur Essai"})
        fiche = self.env["res.partner"].create(
            {"name": "Fiche soeur", "company_id": soeur.id})
        self.internal.bf_sender_display = "name_via"
        sent = self._send('"Client Test" <client@client.example>',
                          self.internal.partner_id, record=fiche)
        self.assertFrom(
            sent, self.internal.partner_id, "Client Test (via Renard Essai)")

    def test_page_reglages_affiche_et_enregistre(self):
        self.company.bf_sender_display = "name_via"
        form = Form(self.env["res.config.settings"])
        self.assertEqual(form.bf_sender_display, "name_via")
        form.bf_sender_display = "name"
        form.save().execute()
        self.assertEqual(self.company.bf_sender_display, "name")

    def test_usager_regle_sa_propre_preference(self):
        self.internal.with_user(self.internal).write({"bf_sender_display": "name_via"})
        self.assertEqual(self.internal.bf_sender_display, "name_via")

    def test_infolettre_jamais_via(self):
        # Une infolettre part sous un nom choisi, pour personne.
        if "mailing_id" not in self.env["mail.mail"]._fields:
            self.skipTest("mass_mailing absent")
        self.company.bf_sender_display = "name_via"
        mailing = self.env["mailing.mailing"].create({
            "subject": "Infolettre", "body_html": "<p>x</p>",
            "mailing_model_id": self.env.ref("base.model_res_partner").id,
        })
        sent = self._send('"Client Test" <client@client.example>', self.external,
                          mailing_id=mailing.id)
        self.assertFrom(sent, self.external, "Client Test")

    def _entrant(self, expediteur, message_id):
        brut = (
            f"From: {expediteur}\r\n"
            f"To: {COMPANY_EMAIL}\r\n"
            "Subject: Re: Fiche via\r\n"
            f"Message-ID: <{message_id}@client.example>\r\n"
            "Content-Type: text/plain; charset=utf-8\r\n\r\n"
            "Salut ! On regarde ça lundi.\r\n")
        self.record.message_subscribe(partner_ids=self.internal.partner_id.ids)
        self.internal.bf_sender_display = "name_via"
        # En essai, Odoo envoie l'avis aux abonnés sur-le-champ (force_send).
        with patch.dict(config.options, {"email_from": COMPANY_EMAIL}), \
                self.mock_smtplib_connection():
            self.env["mail.thread"].message_process(
                "res.partner", brut.encode(), thread_id=self.record.id)
        sent = {e["smtp_to_list"][0]: e for e in self.emails}
        self.assertIn(self.internal.partner_id.email, sent, "aucun avis à l'abonné")
        return sent

    def test_courriel_entrant_d_un_client_connu(self):
        # Le cas de départ : la réponse d'un client sur une fiche, relayée
        # aux abonnés par le vrai chemin d'entrée d'Odoo.
        sent = self._entrant('"Client Test" <client@client.example>', "connu-via")
        self.assertFrom(
            sent, self.internal.partner_id, "Client Test (via Renard Essai)")

    def test_courriel_entrant_d_un_inconnu(self):
        # Un expéditeur sans contact dans Odoo.
        sent = self._entrant('"Collegue Inconnu" <inconnu@ailleurs.example>',
                             "inconnu-via")
        self.assertFrom(
            sent, self.internal.partner_id, "Collegue Inconnu (via Renard Essai)")
