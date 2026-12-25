# -*- coding: utf-8 -*-
"""Page du rendez-vous : finitions et consentements Loi 25 de la rencontre (18.0.3.3.0).

Ce que ces essais tiennent en place :

* la personne qui réserve retrouve, sur la page de son rendez-vous et dans ses
  courriels, les consentements qui touchent CETTE rencontre (enregistrement,
  infolettre) ;
* le lien à jeton d'un consentement (qui permet de le retirer ou d'y répondre)
  n'est QUE dans ses courriels : jamais sur la page, qu'ouvre le jeton du
  rendez-vous que l'.ics donne à tous les participants ; la page offre de
  l'envoyer à l'adresse au dossier, en POST, au plus une fois par 10 minutes
  et 3 fois par jour ;
* les états, dates et versions ne se lisent que par la personne PROUVÉE :
  connectée à son compte, ou dont le navigateur a créé le rendez-vous ; tout
  autre détenteur du lien voit le même bloc neutre, qu'il y ait ou non quelque
  chose au dossier ;
* la page n'écrit rien ; le courriel prolonge le lien ;
* un invité n'est jamais pris pour le demandeur ; à plusieurs, rien ne s'affiche ;
* un retrait ou un refus se voit aussi : c'est une réponse, pas un trou ;
* la page n'offre plus deux boutons pour la même chose (« Replanifier » et
  « Déplacer ce rendez-vous ») ;
* les dates se lisent comme des dates : « 5 janvier », « Mardi 5 janvier 2027 »,
  et non « 2027-01-05 » ou « Mardi 5 Janvier 2027 ».
"""

import datetime
import re
from unittest.mock import patch
from datetime import timedelta

from odoo import Command, fields
from odoo.tests import HttpCase, TransactionCase, tagged


class _Socle:

    @classmethod
    def _monter(cls):
        cls.env = cls.env(context=dict(cls.env.context, tracking_disable=True, tz="UTC"))
        attendances = [
            Command.create({
                "name": "j%s" % d, "dayofweek": str(d), "hour_from": 0.0,
                "hour_to": 24.0, "day_period": "morning",
            })
            for d in range(7)
        ]
        cls.calendar = cls.env["resource.calendar"].create({
            "name": "24/7 essai", "attendance_ids": attendances, "tz": "UTC"})
        cls.resource = cls.env["resource.resource"].create({
            "name": "Salle essai", "calendar_id": cls.calendar.id,
            "resource_type": "material", "tz": "UTC"})
        cls.combination = cls.env["resource.booking.combination"].create({
            "resource_ids": [Command.set([cls.resource.id])]})
        cls.notice = cls.env.ref("privacy_consent.notice_recording")
        cls.purpose = cls.env.ref("privacy_consent.purpose_recording")
        cls.booking_type = cls.env["resource.booking.type"].create({
            "name": "Type essai", "duration": 1.0, "slot_duration": 1.0,
            "modifications_deadline": 0.0, "combination_assignment": "sorted",
            "resource_calendar_id": cls.calendar.id, "is_public": True,
            "listed_on_landing": False,
            "requires_recording_consent": True,
            "recording_notice_id": cls.notice.id,
            "combination_rel_ids": [
                Command.create({"sequence": 0, "combination_id": cls.combination.id})],
        })
        cls.type_sans = cls.booking_type.copy({
            "name": "Type essai sans consentement",
            "requires_recording_consent": False, "recording_notice_id": False,
            "offers_newsletter_signup": False,
        })
        cls.partner = cls.env["res.partner"].create({
            "name": "Cliente essai", "email": "cliente_essai@essai.invalid", "lang": "fr_CA"})

    def _reservation(self, booking_type=None, dans=3):
        start = (fields.Datetime.now() + timedelta(days=dans)).replace(
            minute=0, second=0, microsecond=0)
        return self.env["resource.booking"].create({
            "type_id": (booking_type or self.booking_type).id,
            "partner_ids": [Command.set([self.partner.id])],
            "combination_id": self.combination.id,
            "combination_auto_assign": False,
            "start": start, "duration": 1.0,
        })

    def _accorde(self, partner=None):
        return self.env["privacy.consent"].sudo().create({
            "subject_partner_id": (partner or self.partner).id,
            "purpose_id": self.purpose.id,
            "notice_id": self.notice.id,
            "status": "granted",
            "granted_at": fields.Datetime.now(),
        })


@tagged("post_install", "-at_install", "bf_appointment", "bf_appointment_consentements")
class TestConsentementsDeLaRencontre(_Socle, TransactionCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls._monter()

    def test_rien_quand_le_type_ne_touche_a_aucun_consentement(self):
        self._accorde()
        resa = self._reservation(self.type_sans)
        self.assertEqual(resa.bf_meeting_consents(), [])
        self.assertNotIn("Vos consentements", str(resa._bf_consents_html()))

    def test_rien_quand_la_personne_n_a_rien_au_dossier(self):
        resa = self._reservation()
        self.assertEqual(resa.bf_meeting_consents(), [])

    def test_l_enregistrement_accorde_se_voit_avec_son_lien(self):
        consent = self._accorde()
        resa = self._reservation()
        self.assertEqual(resa.bf_meeting_consents()[0]["url"], "",
                         "sans avec_liens (la page), aucun lien à jeton")
        lignes = resa.bf_meeting_consents(avec_liens=True)
        self.assertEqual(len(lignes), 1)
        ligne = lignes[0]
        self.assertEqual(ligne["code"], "recording")
        self.assertEqual(ligne["status"], "granted")
        self.assertEqual(ligne["status_label"], "Accordé")
        self.assertEqual(ligne["action_label"], "Voir ou retirer")
        self.assertIn("/privacy/consent/%d/%s" % (consent.id, consent.access_token), ligne["url"])
        self.assertTrue(ligne["date"], "la date d'accord manque")

    def test_un_retrait_se_voit_aussi(self):
        consent = self._accorde()
        consent.sudo().write({"status": "withdrawn", "withdrawn_at": fields.Datetime.now()})
        resa = self._reservation()
        ligne = resa.bf_meeting_consents()[0]
        self.assertEqual(ligne["status"], "withdrawn")
        self.assertEqual(ligne["status_label"], "Retiré")
        self.assertEqual(ligne["action_label"], "Voir")

    def test_un_refus_et_une_expiration_se_lisent_en_francais(self):
        # Ces états vivent dans un dictionnaire bilingue, hors catalogue. La bascule
        # vers la source anglaise avait traduit leur côté FRANÇAIS (« Refused », « Expired »).
        consent = self._accorde()
        consent.sudo().write({"status": "refused", "refused_at": fields.Datetime.now()})
        resa = self._reservation().with_context(lang="fr_CA")
        ligne = resa.bf_meeting_consents()[0]
        self.assertEqual(ligne["status"], "refused")
        self.assertEqual(ligne["status_label"], "Refusé")
        self.assertIn("Refusé", str(resa._bf_consents_html()))
        self.assertEqual(resa.with_context(lang="en_US").bf_meeting_consents()[0]["status_label"],
                         "Refused")
        consent.sudo().write({"status": "expired", "expires_at": fields.Datetime.now()})
        ligne = resa.bf_meeting_consents()[0]
        self.assertEqual(ligne["status"], "expired")
        self.assertEqual(ligne["status_label"], "Expiré")
        self.assertEqual(resa.with_context(lang="en_US").bf_meeting_consents()[0]["status_label"],
                         "Expired")

    def test_le_plus_recent_fait_foi(self):
        ancien = self._accorde()
        ancien.sudo().write({"status": "withdrawn", "withdrawn_at": fields.Datetime.now()})
        neuf = self._accorde()
        ligne = self._reservation().bf_meeting_consents(avec_liens=True)[0]
        self.assertIn("/privacy/consent/%d/" % neuf.id, ligne["url"])
        self.assertEqual(ligne["status"], "granted")

    def test_anglais(self):
        self._accorde()
        resa = self._reservation().with_context(lang="en_US")
        ligne = resa.bf_meeting_consents()[0]
        self.assertEqual(ligne["label"], "Meeting recording and transcription")
        self.assertEqual(ligne["status_label"], "Given")
        self.assertEqual(ligne["action_label"], "View or withdraw")

    def test_le_courriel_prolonge_le_lien_la_page_rien(self):
        consent = self._accorde()
        echeance = fields.Datetime.now() + timedelta(days=1)
        consent.sudo().write({"access_token_expires_at": echeance})
        resa = self._reservation()
        resa.bf_meeting_consents()
        self.assertEqual(consent.access_token_expires_at, echeance, "la page a écrit")
        resa.bf_extra_cta_html()
        self.assertGreater(consent.access_token_expires_at,
                           fields.Datetime.now() + timedelta(days=80))

    def test_un_brouillon_ne_compte_pas(self):
        self._accorde()
        brouillon = self._accorde()
        brouillon.sudo().write({"status": "draft", "granted_at": False})
        self.assertTrue(brouillon.access_token, "le témoin suppose un jeton au brouillon")
        ligne = self._reservation().bf_meeting_consents()[0]
        self.assertEqual(ligne["status"], "granted")
        self.assertNotEqual(ligne["id"], brouillon.id)

    def test_l_invite_n_est_jamais_le_demandeur(self):
        # « Aaa » passe avant « Cliente » dans l'ordre de res.partner : c'est lui
        # que `partner_ids[:1]` prendrait.
        invite_p = self.env["res.partner"].create({
            "name": "Aaa invité essai", "email": "aaa_essai@essai.invalid"})
        self._accorde(invite_p)
        # 18.0.3.3.1 : la personne qui réserve a aussi le sien. Sans lui, la
        # branche « demandeur » ci-dessous n'avait rien à montrer, et elle n'était
        # jamais prise tant que l'invité devenait `partner_id`.
        self._accorde()
        resa = self._reservation()
        self.env["resource.booking.guest"].create({
            "booking_id": resa.id, "email": invite_p.email, "partner_id": invite_p.id,
            "state": "confirmed"})
        resa.write({"partner_ids": [Command.link(invite_p.id)]})
        resa.invalidate_recordset()
        consent_invite = self.env["privacy.consent"].sudo().search(
            [("subject_partner_id", "=", invite_p.id)])
        lignes = resa.bf_meeting_consents()
        self.assertNotIn(consent_invite.id, [ligne["id"] for ligne in lignes])
        self.assertNotIn(consent_invite.access_token, str(resa.bf_extra_cta_html()))
        # 18.0.3.3.1 : `partner_id` écarte les invités, la personne qui a réservé
        # reste le demandeur et voit les siens, jamais ceux de l'invité.
        self.assertEqual(resa.partner_ids[:1], invite_p, "l'invité doit trier en tête")
        self.assertEqual(resa.partner_id, self.partner)
        self.assertTrue(lignes, "la personne qui réserve doit encore voir les siens")

    def test_a_plusieurs_rien_ne_s_affiche(self):
        self._accorde()
        autre = self.env["res.partner"].create({"name": "Zed essai"})
        self._accorde(autre)
        resa = self._reservation()
        resa.write({"partner_ids": [Command.link(autre.id)]})
        self.assertEqual(resa.bf_meeting_consents(), [])

    def test_le_crochet_du_courriel_est_ferme_au_rpc(self):
        Booking = type(self.env["resource.booking"])
        for nom in ("bf_extra_cta_html", "bf_meeting_consents", "bf_send_consent_links"):
            self.assertTrue(getattr(getattr(Booking, nom), "_api_private", False), nom)

    def test_envoyer_le_lien_part_au_dossier_et_se_borne(self):
        consent = self._accorde()
        resa = self._reservation()
        # `privacy_consent` supprime son propre mail.mail après l'envoi : on
        # écoute l'envoi par destinataire, sous lequel tout passe.
        envois = []
        Consent = type(self.env["privacy.consent"])
        with patch.object(Consent, "_send_single_consent_email", autospec=True,
                          side_effect=lambda rec, gabarit, contact: envois.append(contact.email)):
            self.assertEqual(resa.bf_send_consent_links(), 1)
            self.assertEqual(envois, [self.partner.email], "à l'adresse au dossier, et à elle seule")
            self.assertEqual(resa.bf_send_consent_links(), 0, "deuxième envoi dans les 10 minutes")
            # Plafond de 3 par 24 heures : trois envois plus anciens que 10 minutes.
            self.env.cr.execute(
                "UPDATE mail_message SET create_date = now() at time zone 'UTC' - interval '1 hour' "
                "WHERE model = 'privacy.consent' AND res_id = %s", (consent.id,))
            self.env["mail.message"].invalidate_model()
            self.assertEqual(resa.bf_send_consent_links(), 1)
            self.env.cr.execute(
                "UPDATE mail_message SET create_date = now() at time zone 'UTC' - interval '1 hour' "
                "WHERE model = 'privacy.consent' AND res_id = %s", (consent.id,))
            self.env["mail.message"].invalidate_model()
            self.assertEqual(resa.bf_send_consent_links(), 1)
            self.env.cr.execute(
                "UPDATE mail_message SET create_date = now() at time zone 'UTC' - interval '1 hour' "
                "WHERE model = 'privacy.consent' AND res_id = %s", (consent.id,))
            self.env["mail.message"].invalidate_model()
            self.assertEqual(resa.bf_send_consent_links(), 0, "quatrième envoi dans les 24 heures")
        self.assertEqual(len(envois), 3)

    def test_le_courriel_porte_le_bloc(self):
        consent = self._accorde()
        resa = self._reservation()
        html = str(resa.bf_extra_cta_html())
        self.assertIn("Vos consentements pour cette rencontre", html)
        self.assertIn("/privacy/consent/%d/%s" % (consent.id, consent.access_token), html)
        # Le lien de déplacement reste là, avant le bloc.
        self.assertIn("/schedule", html)
        self.assertLess(html.index("/schedule"), html.index("Vos consentements"))

    def test_jamais_dans_l_ics(self):
        consent = self._accorde()
        resa = self._reservation()
        self.assertNotIn(consent.access_token, resa._bf_extra_links_text())
        for lien in resa.bf_extra_links():
            self.assertNotIn("/privacy/consent/", lien["url"])

    # -- Dates et doublon ------------------------------------------------------

    def test_dates_lisibles(self):
        resa = self._reservation()
        jour = datetime.date(2027, 1, 5)
        self.assertEqual(resa.appt_format_day(jour), "5 janvier")
        self.assertEqual(resa.appt_format_long_date(jour), "Mardi 5 janvier 2027")
        en = resa.with_context(lang="en_US")
        self.assertEqual(en.appt_format_day(jour), "January 5")
        self.assertEqual(en.appt_format_long_date(jour), "Tuesday, January 5, 2027")
        self.assertEqual(resa.bf_premiere_majuscule("mardi 5 janvier"), "Mardi 5 janvier")
        self.assertEqual(resa.bf_premiere_majuscule(""), "")

    def test_le_deplacement_porte_son_icone(self):
        lien = self._reservation().bf_extra_links()[0]
        self.assertEqual(lien.get("icon"), "fa-calendar")


@tagged("post_install", "-at_install", "bf_appointment", "bf_appointment_consentements")
class TestPageDuRendezVous(_Socle, HttpCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls._monter()

    def setUp(self):
        super().setUp()
        # Agent de robot, comme dans test_langue_lien_personnel : sans module qui retire
        # la langue de session, Odoo renvoie un navigateur à `/en/…` avant le contrôleur.
        self.opener.headers["User-Agent"] = (
            "Mozilla/5.0 (compatible; Googlebot/2.1; +http://www.google.com/bot.html)")

    def _page(self, resa):
        resa._portal_ensure_token()
        reponse = self.url_open("/appointment/b/%d/%s" % (resa.id, resa.access_token))
        self.assertEqual(reponse.status_code, 200)
        return reponse.text

    def test_un_seul_bouton_pour_deplacer(self):
        page = self._page(self._reservation())
        self.assertIn("Déplacer ce rendez-vous", page)
        self.assertNotIn("Replanifier", page)
        self.assertEqual(len(re.findall(r'href="[^"]*/schedule"', page)), 1, "un seul lien de déplacement")
        self.assertRegex(page, r'href="[^"]*/schedule"[^>]*>\s*<i class="fa fa-calendar me-1"')

    def test_date_sans_majuscule_au_mois(self):
        page = self._page(self._reservation())
        self.assertNotIn("text-capitalize", page.split("bf-confirmation-card", 1)[-1].split("card-footer", 1)[0])

    def _bloc(self, page):
        return page.split('class="bf-consents', 1)[1].split("</section>", 1)[0] if 'class="bf-consents' in page else ""

    def test_un_tiers_ne_voit_ni_jeton_ni_etat(self):
        consent = self._accorde()
        resa = self._reservation()
        page = self._page(resa)
        bloc = self._bloc(page)
        self.assertIn("Consentements (Loi 25)", bloc)
        self.assertNotIn("Accordé", bloc)
        self.assertNotIn("Enregistrement et transcription", bloc)
        self.assertNotIn(consent.access_token, page)
        self.assertNotIn("/privacy/consent/", page)
        self.assertIn('action="/appointment/b/%d/%s/consents/send"' % (resa.id, resa.access_token), page)

    def test_le_bloc_neutre_ne_dit_pas_s_il_y_a_quelque_chose_au_dossier(self):
        vide = self._bloc(self._page(self._reservation()))
        self._accorde()
        plein = self._bloc(self._page(self._reservation(dans=4)))
        nettoie = lambda b: re.sub(r'/appointment/b/\d+/[^"]+|value="[^"]*"', "", b)
        self.assertTrue(vide)
        self.assertEqual(nettoie(vide), nettoie(plein))

    def test_la_personne_connectee_voit_ses_etats(self):
        self._accorde()
        resa = self._reservation()
        self.env["res.users"].create({
            "name": self.partner.name, "login": "cliente_essai", "password": "cliente_essai-mdp",
            "partner_id": self.partner.id,
            "groups_id": [Command.set([self.env.ref("base.group_portal").id])]})
        self.authenticate("cliente_essai", "cliente_essai-mdp")
        bloc = self._bloc(self._page(resa))
        self.assertIn("Vos consentements pour cette rencontre", bloc)
        self.assertIn("Accordé", bloc)
        self.assertIn('href="/my/privacy/consents"', bloc)
        self.assertNotIn("/consents/send", bloc)

    def test_le_navigateur_qui_a_reserve_voit_ses_etats(self):
        """Le chemin de la page de confirmation : le formulaire `/book`, puis la page."""
        type_rdv = self.booking_type.copy({"name": "Type essai formulaire", "slug": "type-essai-formulaire"})
        accueil = self.url_open("/appointment/%s" % type_rdv.slug)
        self.assertEqual(accueil.status_code, 200)
        jeton = re.search(r'name="csrf_token"[^>]*value="([^"]+)"', accueil.text).group(1)
        Modele = type(self.env["resource.booking"])
        with patch.object(Modele, "_send_appointment_email", lambda *a, **k: None):
            reponse = self.url_open("/appointment/%s/book" % type_rdv.slug, data={
                "csrf_token": jeton, "name": "Cliente essai", "email": self.partner.email,
                "bf_consent": "on", "bf_consent_recording": "1"})
        resa = self.env["resource.booking"].search([("type_id", "=", type_rdv.id)])
        self.assertEqual(len(resa), 1, reponse.url)
        url = "/appointment/b/%d/%s" % (resa.id, resa.access_token)
        bloc = self._bloc(self.url_open(url).text)
        self.assertIn("Vos consentements pour cette rencontre", bloc)
        self.assertIn("Accordé", bloc)
        # Un autre navigateur, avec le même lien : le bloc neutre.
        self.opener.cookies.clear()
        bloc = self._bloc(self.url_open(url).text)
        self.assertNotIn("Accordé", bloc)
        self.assertIn("Consentements (Loi 25)", bloc)

    def test_le_post_envoie_le_lien_au_dossier(self):
        self._accorde()
        resa = self._reservation()
        page = self._page(resa)
        jeton = re.search(r'/consents/send"[^>]*>\s*<input type="hidden" name="csrf_token" value="([^"]+)"', page)
        self.assertTrue(jeton, "le formulaire porte son jeton CSRF")
        envois = []
        Consent = type(self.env["privacy.consent"])
        with patch.object(Consent, "_send_single_consent_email", autospec=True,
                          side_effect=lambda rec, gabarit, contact: envois.append(contact.email)):
            reponse = self.url_open("/appointment/b/%d/%s/consents/send" % (resa.id, resa.access_token),
                                    data={"csrf_token": jeton.group(1)})
        self.assertEqual(reponse.status_code, 200)
        self.assertIn("consents_sent=1", reponse.url)
        self.assertIn("le lien est en route", reponse.text)
        self.assertEqual(envois, [self.partner.email])

    def test_le_lien_de_l_ics_n_ouvre_aucun_jeton_de_consentement(self):
        """Le chemin réel d'un tiers : la description de l'.ics donne la page."""
        consent = self._accorde()
        resa = self._reservation()
        resa._portal_ensure_token()
        ics = resa._generate_ics_data()
        ics = ics.decode() if isinstance(ics, bytes) else ics
        chemin = re.search(r"(/appointment/b/%d/[\w-]+)" % resa.id, ics.replace("\r\n ", ""))
        self.assertTrue(chemin, "l'.ics ne porte plus le lien du rendez-vous : témoin à revoir")
        page = self.url_open(chemin.group(1)).text
        self.assertIn("Consentements (Loi 25)", page)
        self.assertNotIn(consent.access_token, page)
        self.assertNotIn("Accordé", self._bloc(page))

    def test_envoyer_le_lien_exige_un_post(self):
        self._accorde()
        resa = self._reservation()
        resa._portal_ensure_token()
        url = "/appointment/b/%d/%s/consents/send" % (resa.id, resa.access_token)
        self.assertNotEqual(self.url_open(url).status_code, 200, "un GET n'envoie rien")
        self.assertFalse(self.env["mail.mail"].sudo().search_count([("model", "=", "privacy.consent")]
                                                                   + [("create_date", ">=", resa.create_date)]))

    def test_rien_sur_la_page_sans_consentement(self):
        page = self._page(self._reservation(self.type_sans))
        self.assertNotIn("bf-consents", page)
