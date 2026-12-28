# -*- coding: utf-8 -*-
"""Le mode « avis et lien de refus » à la réservation, et la route d'état.

B7 : la case d'enregistrement obligatoire cède la place à l'information et à
la possibilité de refuser, quand la société règle le mode « avis ». A3 : la
page montre le texte de la version d'avis que la réservation consigne. A12 :
la route publique d'état ne rend plus la date du consentement.

Le mode est éteint par défaut : la moitié des essais vérifie que rien ne
change tant qu'il l'est.
"""
import json
import os
import re
from datetime import timedelta
from unittest.mock import patch

import pytz

from odoo import Command, fields
from odoo.modules.migration import load_script
from odoo.modules.module import get_module_path
from odoo.tests import HttpCase, TransactionCase, new_test_user, tagged

INV_FR = "ZZ-INVITATION-FR"
INV_EN = "ZZ-INVITATION-EN"
REF_FR = "ZZ-REFUS-FR"
REF_EN = "ZZ-REFUSAL-EN"
CORPS = (
    '<section class="bf-notice-invitation" lang="fr"><p>%s fins et moyens</p></section>'
    '<section class="bf-notice-invitation" lang="en"><p>%s purposes and means</p></section>'
    '<section class="bf-notice-refusal" lang="fr"><p>%s conditions et frais</p></section>'
    '<section class="bf-notice-refusal" lang="en"><p>%s conditions and fees</p></section>'
    "<h2>ZZ avis complet avis</h2>"
) % (INV_FR, INV_EN, REF_FR, REF_EN)


def _decor(case, slug):
    """Un type de rendez-vous qui enregistre, son avis et sa version à parties."""
    env = case.env
    attendances = [
        Command.create({
            "name": "j%s" % d, "dayofweek": str(d), "hour_from": 0.0,
            "hour_to": 24.0, "day_period": "morning",
        })
        for d in range(7)
    ]
    calendrier = env["resource.calendar"].create({
        "name": "24/7 zz avis %s" % slug, "attendance_ids": attendances, "tz": "UTC"})
    ressource = env["resource.resource"].create({
        "name": "zz material avis %s" % slug, "calendar_id": calendrier.id,
        "resource_type": "material", "tz": "UTC"})
    combinaison = env["resource.booking.combination"].create({
        "resource_ids": [Command.set([ressource.id])]})
    case.societe = env.company
    case.notice = env.ref("privacy_consent.notice_recording")
    case.purpose = env.ref("privacy_consent.purpose_recording")
    # Le drapeau de la finalité est un geste de pose : l'essai le pose lui-même.
    case.purpose.sudo().requires_express_opt_in = False
    case.version = env["privacy.notice.version"].sudo().create({
        "notice_id": case.notice.id, "version": "9.1-zzavis", "body": CORPS,
        "effective_date": fields.Date.today(),
    })
    case.type_rdv = env["resource.booking.type"].create({
        "name": "zz type avis %s" % slug, "slug": slug,
        "duration": 1.0, "slot_duration": 1.0,
        "modifications_deadline": 0.0, "combination_assignment": "sorted",
        "resource_calendar_id": calendrier.id, "video_provider": "none",
        "requires_recording_consent": True,
        "recording_notice_id": case.notice.id,
        "offers_newsletter_signup": False,
        "sends_intake_acknowledgement": False,
        "company_id": case.societe.id,
        "is_public": True, "listed_on_landing": False,
        "combination_rel_ids": [
            Command.create({"sequence": 0, "combination_id": combinaison.id})],
    })
    case.societe.sudo().bf_recording_consent_mode = "legacy"
    env["ir.config_parameter"].sudo().set_param(
        "bf_appointment.consent_auto_request", "1")


def _taches(case, resa):
    return case.env["mail.activity"].sudo().search([
        ("res_model", "=", "resource.booking"), ("res_id", "=", resa.id)])


def _contrat(case, event):
    """Ce que le processeur de rencontres lirait pour cette rencontre, ou rien
    sans `bf_calendar_privacy`."""
    Event = case.env["calendar.event"]
    if not hasattr(Event, "bf_recording_block_lookup"):
        return None
    return Event.sudo().bf_recording_block_lookup(event_id=event.id)


def _consentements(case, partner):
    return case.env["privacy.consent"].sudo().with_context(active_test=False).search([
        ("subject_partner_id", "=", partner.id),
        ("purpose_id", "=", case.purpose.id),
    ])


@tagged("post_install", "-at_install", "bf_appointment", "avis")
class TestAvisReservation(TransactionCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.env = cls.env(context=dict(cls.env.context, tracking_disable=True, tz="UTC"))
        _decor(cls, "zz-type-avis-modele")
        cls.personne = cls.env["res.partner"].create({
            "name": "zz demandeuse avis", "email": "zz.demandeuse.avis@example.invalid"})

    def _avis(self):
        self.societe.sudo().bf_recording_consent_mode = "notice"

    def _lien(self, partner=None):
        return self.type_rdv._bf_create_onetime_link(partner or self.personne)

    # -- Le mode effectif ---------------------------------------------------

    def test_le_mode_herite_est_le_defaut(self):
        champ = self.env["res.company"]._fields["bf_recording_consent_mode"]
        self.assertEqual(champ.default(self.env["res.company"]), "legacy")
        self.assertFalse(self.type_rdv._bf_recording_notice_version())
        self.assertFalse(self.type_rdv._bf_recording_notice_texts("fr"))

    def test_le_mode_avis_rend_la_version_que_la_reservation_consigne(self):
        self._avis()
        version = self.type_rdv._bf_recording_notice_version()
        self.assertEqual(version, self.version)
        self.assertEqual(
            version, self.env["resource.booking"]._bf_notice_version(self.notice))

    def test_une_finalite_a_consentement_expres_garde_la_case(self):
        self._avis()
        self.purpose.sudo().requires_express_opt_in = True
        self.assertFalse(self.type_rdv._bf_recording_notice_version())

    def test_une_version_sans_les_deux_parties_garde_la_case(self):
        self._avis()
        self.version.sudo().effective_date = fields.Date.today() - timedelta(days=5)
        self.env["privacy.notice.version"].sudo().create({
            "notice_id": self.notice.id, "version": "9.2-zzavis",
            "body": '<section class="bf-notice-invitation" lang="fr"><p>seule</p></section>',
            "effective_date": fields.Date.today(),
        })
        self.notice.invalidate_recordset(["current_version_id"])
        self.assertFalse(self.type_rdv._bf_recording_notice_version())

    def test_une_version_datee_dans_le_futur_est_ignoree(self):
        """Point 17. Une version à venir n'est pas encore le texte de l'avis :
        ni pour la page, ni pour la preuve que la réservation consigne."""
        self._avis()
        Version = self.env["privacy.notice.version"].sudo()
        future = Version.create({
            "notice_id": self.notice.id, "version": "9.9-zzavis", "body": CORPS,
            "effective_date": fields.Date.today() + timedelta(days=1),
        })
        self.notice.invalidate_recordset(["current_version_id"])
        Booking = self.env["resource.booking"]
        self.assertEqual(Booking._bf_notice_version(self.notice), self.version)
        self.assertEqual(self.type_rdv._bf_recording_notice_version(), self.version)
        # Une version à venir SANS les parties n'éteint pas le mode non plus.
        Version.create({
            "notice_id": self.notice.id, "version": "9.95-zzavis", "body": "<p>zz</p>",
            "effective_date": fields.Date.today() + timedelta(days=2),
        })
        self.notice.invalidate_recordset(["current_version_id"])
        self.assertEqual(self.type_rdv._bf_recording_notice_version(), self.version)
        # Le jour venu, elle devient la version montrée ET consignée.
        future.effective_date = fields.Date.today()
        self.version.sudo().effective_date = fields.Date.today() - timedelta(days=5)
        self.notice.invalidate_recordset(["current_version_id"])
        self.assertEqual(Booking._bf_notice_version(self.notice), future)
        self.assertEqual(self.type_rdv._bf_recording_notice_version(), future)
        # Toutes deux à venir : ni l'une ni l'autre n'est la version de l'avis.
        (future | self.version).write({"effective_date": fields.Date.today() + timedelta(days=3)})
        self.notice.invalidate_recordset(["current_version_id"])
        reste = Booking._bf_notice_version(self.notice)
        self.assertFalse(reste & (future | self.version))
        self.assertFalse(self.type_rdv._bf_recording_notice_version() & (future | self.version))

    def test_la_page_ne_montre_que_la_version_que_la_preuve_nommera(self):
        """A3. Si la version en vigueur selon le registre n'est pas celle que
        la réservation consigne, la page garde sa case."""
        self._avis()
        autre = self.env["privacy.notice.version"].sudo().create({
            "notice_id": self.notice.id, "version": "9.0-zzavis", "body": CORPS,
            "effective_date": fields.Date.today() - timedelta(days=9)})
        Booking = type(self.env["resource.booking"])
        with patch.object(Booking, "_bf_notice_version", lambda modele, notice: autre):
            self.assertFalse(self.type_rdv._bf_recording_notice_version())
        self.assertEqual(self.type_rdv._bf_recording_notice_version(), self.version)

    def test_la_page_lit_l_interrupteur_de_l_agenda(self):
        """Point 17. Une seule source pour le mode : avec `bf_calendar_privacy`,
        la page de réservation lit SON interrupteur, et ne peut pas être en
        mode « avis » quand l'invitation ne l'est pas."""
        Event = self.env["calendar.event"]
        if not hasattr(Event, "_bf_recording_notice_mode"):
            self.skipTest("bf_calendar_privacy absent : la règle est tenue par ce module")
        self._avis()
        self.assertEqual(
            self.type_rdv._bf_recording_notice_version(),
            Event._bf_recording_notice_mode(self.societe))
        vues = []

        def eteint(modele, company):
            vues.append(company)
            return self.env["privacy.notice.version"]

        with patch.object(type(Event), "_bf_recording_notice_mode", eteint):
            self.assertFalse(self.type_rdv._bf_recording_notice_version())
            self.assertFalse(self.type_rdv._bf_recording_notice_texts("fr"))
        self.assertEqual(vues, [self.societe, self.societe])
        # La version de l'agenda est celle d'un AUTRE avis que celui du type :
        # la page garde sa case, la preuve nommerait un avis qu'elle n'a pas montré.
        autre_avis = self.env["privacy.notice"].sudo().create({
            "name": "zz autre avis avis", "purpose_id": self.purpose.id})
        autre = self.env["privacy.notice.version"].sudo().create({
            "notice_id": autre_avis.id, "version": "1.0-zzavis", "body": CORPS,
            "effective_date": fields.Date.today()})
        with patch.object(type(Event), "_bf_recording_notice_mode", lambda m, c: autre):
            self.assertFalse(self.type_rdv._bf_recording_notice_version())

    def test_sans_l_agenda_la_meme_regle_est_tenue_ici(self):
        """Une base sans `bf_calendar_privacy` lit la règle de ce module : elle
        rend, cas par cas, ce que rend celle de l'agenda."""
        Type = self.env["resource.booking.type"]
        Event = self.env["calendar.event"]

        def les_deux():
            ici = Type._bf_recording_mode_local(self.societe)
            if hasattr(Event, "_bf_recording_notice_mode"):
                self.assertEqual(ici, Event._bf_recording_notice_mode(self.societe))
            return ici

        self.assertFalse(les_deux(), "mode hérité : aucune version")
        self._avis()
        self.assertEqual(les_deux(), self.version)
        self.purpose.sudo().requires_express_opt_in = True
        self.assertFalse(les_deux(), "une finalité à consentement exprès se demande")
        self.purpose.sudo().requires_express_opt_in = False
        self.assertEqual(les_deux(), self.version)
        self.env["privacy.notice.version"].sudo().create({
            "notice_id": self.notice.id, "version": "9.2-zzavis",
            "body": "<p>zz sans parties</p>",
            "effective_date": fields.Date.today()})
        self.version.sudo().effective_date = fields.Date.today() - timedelta(days=1)
        self.notice.invalidate_recordset(["current_version_id"])
        self.assertFalse(les_deux(), "une version sans les deux parties n'informe pas")

    def test_un_type_sans_enregistrement_n_a_pas_d_avis(self):
        self._avis()
        self.type_rdv.requires_recording_consent = False
        self.assertFalse(self.type_rdv._bf_recording_notice_version())

    def test_les_textes_suivent_la_langue_de_la_page(self):
        self._avis()
        fr = self.type_rdv._bf_recording_notice_texts("fr")
        en = self.type_rdv._bf_recording_notice_texts("en")
        self.assertIn(INV_FR, fr["information"])
        self.assertNotIn(INV_EN, fr["information"])
        self.assertIn(REF_FR, fr["refusal"])
        self.assertIn(INV_EN, en["information"])
        self.assertIn(REF_EN, en["refusal"])
        self.assertNotIn(REF_FR, en["refusal"])

    # -- La réponse de la page ------------------------------------------------

    def test_sans_refus_la_trace_est_posee_et_aucun_consentement_n_est_ecrit(self):
        self._avis()
        resa = self._lien()
        avant = fields.Datetime.now()
        self.assertTrue(resa._bf_recording_notice_to_show())
        self.assertTrue(resa._bf_recording_page_answer("", str(self.version.id)))
        self.assertGreaterEqual(resa.bf_recording_informed_at, avant.replace(microsecond=0))
        self.assertEqual(resa.bf_recording_notice_version_id, self.version)
        self.assertFalse(_consentements(self, self.personne),
                         "l'accord implicite n'est pas consigné à la réservation")
        self.assertEqual(resa.bf_consent_state, "informed")
        self.assertFalse(resa._bf_recording_notice_to_show(), "l'avis ne se remontre pas")

    def test_en_mode_herite_la_page_n_ecrit_rien(self):
        resa = self._lien()
        self.assertFalse(resa._bf_recording_notice_to_show())
        self.assertFalse(resa._bf_recording_page_answer("no_report", str(self.version.id)))
        self.assertFalse(resa.bf_recording_informed_at)
        self.assertFalse(_consentements(self, self.personne))
        self.assertEqual(resa.bf_consent_state, "missing")

    def test_une_version_perimee_n_informe_pas_mais_un_refus_se_consigne(self):
        """Point 10. Sans refus, une page périmée n'a informé personne. Un
        REFUS, lui, se consigne toujours, et sa preuve dit ce que la page
        montrait."""
        self._avis()
        resa = self._lien()
        for montree in ("0", "", None, "abc", str(self.version.id + 9999)):
            self.assertFalse(resa._bf_recording_page_answer("", montree), montree)
        self.assertFalse(resa.bf_recording_informed_at)
        for rang, montree in enumerate(("0", "", None, "abc", str(self.version.id + 9999))):
            with self.subTest(version_montree=montree):
                personne = self.env["res.partner"].create({
                    "name": "zz périmée %d avis" % rang,
                    "email": "zz.perimee.%d.avis@example.invalid" % rang})
                # (b) fiche connue : le refus est consigné sur la réservation.
                connue = self._lien(personne)
                self.assertTrue(connue._bf_recording_page_answer(" No_Report ", montree))
                self.assertEqual(connue.bf_recording_page_refusal_choice, "no_report")
                self.assertIn("version de l'avis montrée par la page : aucune",
                              connue.sudo().bf_recording_page_refusal_proof)
                # (a) fiche créée par la réservation : le refus va au registre.
                neuve = self.env["res.partner"].create({
                    "name": "zz périmée neuve %d avis" % rang,
                    "email": "zz.perimee.neuve.%d.avis@example.invalid" % rang})
                creee = self._lien(neuve)
                creee.sudo().bf_recording_subject_created = True
                consent = creee._bf_recording_page_answer("refuse", montree)
                self.assertEqual(consent.status, "refused")
                self.assertFalse(consent.bf_recording_refusal_choice)
                self.assertIn("en vigueur : %s" % self.version.display_name, consent.notes or "")

    def test_le_refus_d_une_fiche_creee_par_la_reservation_va_au_registre(self):
        """Point 5 (a). La fiche vient d'être créée par cette réservation, le
        registre n'a aucun mot d'elle : le refus est son premier mot."""
        self._avis()
        resa = self._lien()
        resa.sudo().bf_recording_subject_created = True
        consent = resa._bf_recording_page_answer("manual_report", str(self.version.id))
        self.assertEqual(consent.status, "refused")
        self.assertEqual(consent.bf_recording_refusal_choice, "manual_report")
        self.assertEqual(consent.notice_version_id, self.version)
        self.assertEqual(consent.subject_partner_id, self.personne)
        preuve = self.env["privacy.consent.evidence"].sudo().search(
            [("consent_id", "=", consent.id)])
        self.assertEqual(len(preuve), 1)
        self.assertEqual(preuve.consent_action, "refuse")
        self.assertIn(INV_FR, preuve.consent_snapshot)
        self.assertIn(REF_FR, preuve.consent_snapshot)
        self.assertEqual(resa.bf_consent_state, "refused")
        self.assertFalse(resa.bf_recording_informed_at)
        self.assertFalse(resa.sudo().bf_recording_page_refusal_at,
                         "au registre : pas besoin de la marque de la rencontre")
        self.assertFalse(_taches(self, resa))
        self.assertFalse(resa._bf_recording_notice_to_show(), "un refus ne se redemande pas")

    def test_le_refus_pour_une_fiche_existante_ne_touche_pas_au_registre(self):
        """Point 5 (b). Un formulaire public, rempli par n'importe qui avec
        l'adresse de quelqu'un, ne réécrit pas son dossier : le refus bloque
        cette rencontre, l'accord exprès reste, une tâche va au personnel."""
        self._avis()
        accord = self.env["privacy.consent"].sudo().create({
            "subject_partner_id": self.personne.id, "purpose_id": self.purpose.id,
            "notice_id": self.notice.id, "status": "granted",
            "granted_at": fields.Datetime.now() - timedelta(days=10),
        })
        resa = self._lien()
        self.assertEqual(resa.bf_consent_state, "granted")
        self.assertIs(resa._bf_recording_page_answer(
            "no_report", str(self.version.id),
            evidence={"ip_address": "203.0.113.9", "user_agent": "zz-navigateur-avis"},
            source_note="/appointment/zz/book"), True)
        self.assertEqual(accord.status, "granted", "l'accord exprès reste")
        self.assertFalse(accord.withdrawn_at)
        self.assertEqual(_consentements(self, self.personne), accord)
        marque = resa.sudo()
        self.assertTrue(marque.bf_recording_page_refusal_at)
        self.assertEqual(marque.bf_recording_page_refusal_choice, "no_report")
        for attendu in ("203.0.113.9", "zz-navigateur-avis", "/appointment/zz/book", " UTC"):
            self.assertIn(attendu, marque.bf_recording_page_refusal_proof)
        self.assertEqual(resa.bf_consent_state, "refused")
        self.assertFalse(resa.bf_recording_informed_at)
        self.assertFalse(resa._bf_recording_notice_to_show())
        self.assertNotIn("recording", [a["code"] for a in resa._bf_missing_consents()],
                         "un refus reçu par la page est une réponse : on ne redemande pas")
        tache = _taches(self, resa)
        self.assertEqual(len(tache), 1)
        self.assertFalse(tache.user_id.share)
        self.assertIn(self.personne.name, tache.summary)
        # Rejouer le même formulaire ne refait ni la marque ni la tâche.
        avant = marque.bf_recording_page_refusal_at
        resa._bf_recording_page_answer("manual_report", str(self.version.id))
        self.assertEqual(marque.bf_recording_page_refusal_at, avant)
        self.assertEqual(marque.bf_recording_page_refusal_choice, "no_report")
        self.assertEqual(len(_taches(self, resa)), 1)

    def test_la_tache_du_refus_se_lit_dans_la_langue_de_qui_la_recoit(self):
        """Le français de la tâche vient du catalogue livré (`fr_CA.po`)."""
        self._avis()
        resa = self._lien()
        responsable = new_test_user(
            self.env, login="zz_resp_rdv_avis", groups="base.group_user",
            email="zz.resp.rdv.avis@example.invalid", lang="fr_CA")
        resa.sudo().user_id = responsable
        self.assertIs(resa._bf_recording_page_answer("no_report", str(self.version.id)), True)
        tache = _taches(self, resa)
        self.assertEqual(tache.user_id, responsable)
        self.assertEqual(
            tache.summary,
            "Enregistrement refusé sur la page de réservation au nom de %s : à confirmer"
            % self.personne.name)
        self.assertIn("par le formulaire public", tache.note)
        self.assertNotIn("from the public form", tache.note)

    def test_une_fiche_creee_qui_a_deja_parle_n_est_plus_a_son_premier_mot(self):
        """Point 5. « Créée par cette réservation » ne suffit pas : dès que le
        registre a un mot de la personne (enregistrement OU transcription), le
        formulaire public n'y touche plus."""
        self._avis()
        transcription = self.env["privacy.purpose"].sudo().search(
            [("code", "=", "transcription")], limit=1)
        self.assertTrue(transcription)
        self.env["privacy.consent"].sudo().create({
            "subject_partner_id": self.personne.id, "purpose_id": transcription.id,
            "status": "granted", "granted_at": fields.Datetime.now() - timedelta(days=3),
        })
        resa = self._lien()
        resa.sudo().bf_recording_subject_created = True
        self.assertFalse(resa._bf_recording_first_word(self.personne))
        self.assertIs(resa._bf_recording_page_answer("no_report", str(self.version.id)), True)
        self.assertFalse(_consentements(self, self.personne))
        self.assertTrue(resa.sudo().bf_recording_page_refusal_at)

    def test_un_choix_inconnu_n_est_pas_un_refus(self):
        """Au modèle, une valeur hors vocabulaire ne consigne aucun refus (le
        contrôleur, lui, la rejette par un 400). Un choix connu se lit sans ses
        espaces ni ses majuscules."""
        self._avis()
        resa = self._lien()
        self.assertIs(resa._bf_recording_page_answer("accept_all", str(self.version.id)), True)
        self.assertFalse(_consentements(self, self.personne))
        self.assertTrue(resa.bf_recording_informed_at)
        self.assertFalse(resa.sudo().bf_recording_page_refusal_at)
        autre = self._lien(self.env["res.partner"].create({
            "name": "zz casse avis", "email": "zz.casse.avis@example.invalid"}))
        autre._bf_recording_page_answer("  Manual_Report\n", str(self.version.id))
        self.assertEqual(autre.sudo().bf_recording_page_refusal_choice, "manual_report")
        self.assertFalse(autre.bf_recording_informed_at)

    def test_la_marque_ne_tient_plus_apres_un_oui_expres(self):
        """Le refus reçu par la page cède au oui exprès que la personne donne
        ensuite elle-même au registre : c'est son dernier mot, lu au socle."""
        self._avis()
        resa = self._lien()
        resa._bf_recording_page_answer("no_report", str(self.version.id))
        self.assertTrue(resa._bf_recording_page_refusal_stands())
        self.assertEqual(resa.bf_consent_state, "refused")
        # Un accord implicite, ou plus ancien que le refus, ne le lève pas.
        ancien = self.env["privacy.consent"].sudo().create({
            "subject_partner_id": self.personne.id, "purpose_id": self.purpose.id,
            "notice_id": self.notice.id, "status": "granted",
            "granted_at": fields.Datetime.now() - timedelta(days=10),
        })
        self.assertTrue(resa._bf_recording_page_refusal_stands())
        ancien.sudo().write({"status": "withdrawn", "withdrawn_at": fields.Datetime.now()})
        self.env["privacy.consent"].sudo().create({
            "subject_partner_id": self.personne.id, "purpose_id": self.purpose.id,
            "notice_id": self.notice.id, "status": "granted",
            "granted_at": fields.Datetime.now() + timedelta(seconds=5),
        })
        resa.invalidate_recordset(["bf_consent_state"])
        self.assertFalse(resa._bf_recording_page_refusal_stands())
        self.assertEqual(resa.bf_consent_state, "granted")

    # -- La demande par courriel ----------------------------------------------

    def _en_attente(self):
        return _consentements(self, self.personne).filtered(lambda c: c.status == "pending")

    def test_aucune_demande_par_courriel_pour_une_personne_informee(self):
        self._avis()
        resa = self._lien()
        resa._bf_recording_page_answer("", str(self.version.id))
        Mail = self.env["mail.mail"].sudo()
        avant = Mail.search_count([])
        self.assertEqual(resa._bf_missing_consents(), [])
        resa._bf_ensure_consents(source_note="essai avis")
        self.assertFalse(self._en_attente(), "aucune demande ne doit naître")
        self.assertEqual(Mail.search_count([]), avant, "aucun courriel ne doit naître")
        self.assertEqual(
            self.env["ir.config_parameter"].sudo().get_param(
                "bf_appointment.consent_auto_request"), "1",
            "l'interrupteur n'est pas touché")

    def test_une_reservation_sans_page_reste_sur_la_demande(self):
        """Saisie au back-office, satellite : personne n'a montré l'avis."""
        self._avis()
        resa = self._lien()
        self.assertEqual([a["code"] for a in resa._bf_missing_consents()], ["recording"])
        with patch.object(type(self.env["mail.template"]), "send_mail", lambda *a, **k: False):
            resa._bf_ensure_consents(source_note="essai avis")
        self.assertEqual(len(self._en_attente()), 1)

    def test_en_mode_herite_une_trace_ancienne_ne_coupe_pas_la_demande(self):
        self._avis()
        resa = self._lien()
        resa._bf_recording_page_answer("", str(self.version.id))
        self.societe.sudo().bf_recording_consent_mode = "legacy"
        resa.invalidate_recordset(["bf_consent_state"])
        self.assertEqual([a["code"] for a in resa._bf_missing_consents()], ["recording"])
        self.assertEqual(resa.bf_consent_state, "missing")

    # -- La trace suit la rencontre ---------------------------------------------

    def _confirmer(self, resa):
        debut = pytz.utc.localize(
            (fields.Datetime.now() + timedelta(days=2)).replace(minute=0, second=0, microsecond=0))
        creneau = self.type_rdv._bf_candidate_slots(debut, debut + timedelta(days=2))[0]
        resa.start = creneau.astimezone(pytz.utc).replace(tzinfo=None)
        with patch.object(type(resa), "_send_appointment_email", lambda *a, **k: None):
            resa.with_context(bf_consents_handled=True).action_confirm()
        self.assertTrue(resa.meeting_id)
        return resa.meeting_id.attendee_ids.filtered(lambda a: a.partner_id == resa.partner_id)

    def test_la_trace_est_recopiee_sur_l_invite_de_la_rencontre(self):
        Attendee = self.env["calendar.attendee"]
        if "bf_recording_informed_at" not in Attendee._fields:
            self.skipTest("bf_calendar_privacy absent : la trace reste sur la réservation")
        self._avis()
        resa = self._lien()
        resa._bf_recording_page_answer("", str(self.version.id))
        invite = self._confirmer(resa)
        self.assertEqual(len(invite), 1)
        self.assertEqual(invite.bf_recording_informed_at, resa.bf_recording_informed_at)
        self.assertEqual(invite.bf_recording_notice_version_id, self.version)
        self.assertEqual(invite.bf_recording_informed_channel, "booking_page")
        self.assertFalse(invite.bf_recording_meeting_refusal_at)
        self.assertEqual(_contrat(self, resa.meeting_id)["reason"], "no_refusal")

    def test_le_refus_de_la_page_bloque_la_rencontre_pour_le_processeur(self):
        """Point 5 (b). La marque est recopiée sur l'invité de la rencontre :
        le contrat rend `blocked: true` et `reason: "refusal"` pour CETTE
        rencontre, et pas pour une autre rencontre de la personne."""
        Attendee = self.env["calendar.attendee"]
        if "bf_recording_meeting_refusal_at" not in Attendee._fields:
            self.skipTest("bf_calendar_privacy absent : la marque reste sur la réservation")
        self._avis()
        accord = self.env["privacy.consent"].sudo().create({
            "subject_partner_id": self.personne.id, "purpose_id": self.purpose.id,
            "notice_id": self.notice.id, "status": "granted",
            "granted_at": fields.Datetime.now() - timedelta(days=10),
        })
        resa = self._lien()
        resa._bf_recording_page_answer("manual_report", str(self.version.id))
        invite = self._confirmer(resa)
        self.assertEqual(len(invite), 1)
        self.assertEqual(invite.bf_recording_meeting_refusal_at,
                         resa.sudo().bf_recording_page_refusal_at)
        self.assertEqual(invite.bf_recording_meeting_refusal_choice, "manual_report")
        self.assertEqual(invite.sudo().bf_recording_meeting_refusal_proof,
                         resa.sudo().bf_recording_page_refusal_proof)
        self.assertFalse(invite.bf_recording_informed_at)
        reponse = _contrat(self, resa.meeting_id)
        self.assertEqual((reponse["blocked"], reponse["reason"]), (True, "refusal"))
        self.assertEqual(reponse["refusals"], [{
            "partner_id": self.personne.id, "name": self.personne.name,
            "choice": "manual_report",
            "date": fields.Datetime.to_string(resa.sudo().bf_recording_page_refusal_at)}])
        self.assertEqual(accord.status, "granted")
        # Une autre réservation de la même personne, sans refus : pas bloquée.
        autre = self._lien()
        autre._bf_recording_page_answer("", str(self.version.id))
        self._confirmer(autre)
        self.assertFalse(_contrat(self, autre.meeting_id)["blocked"])

    def test_le_courriel_de_la_reservation_porte_le_lien_personnel(self):
        """Point 5 (b). Le lien personnel SIGNÉ part dans les courriels de la
        réservation adressés à la personne, et à elle seule : c'est par lui
        qu'elle confirme son refus au registre."""
        Event = self.env["calendar.event"]
        if not hasattr(Event, "_bf_recording_notice_slot"):
            self.skipTest("bf_calendar_privacy absent : aucun lien de refus")
        self._avis()
        # La langue de la personne est posée : sans elle, l'avis suit la langue par
        # défaut de la base, et une base neuve est en anglais.
        self.env["res.lang"]._activate_lang("fr_CA")
        self.personne.lang = "fr_CA"
        resa = self._lien()
        resa._bf_recording_page_answer("no_report", str(self.version.id))
        invite = self._confirmer(resa)
        # La rencontre est tenue par un usager interne : celle d'un organisateur
        # qui n'en est pas un (OdooBot ici) n'a ni avis ni lien.
        interne = new_test_user(
            self.env, login="zz_orga_rdv_avis", groups="base.group_user",
            email="zz.orga.rdv.avis@example.invalid")
        resa.meeting_id.sudo().user_id = interne
        lien = "/calendar/meeting/recording/%d/%s" % (
            invite.id, invite._bf_recording_link_signature())
        tiers = self.env["res.partner"].create({
            "name": "zz tiers avis", "email": "zz.tiers.avis@example.invalid"})
        partis = []
        Serveur = type(self.env["ir.mail_server"])
        originale = Serveur.build_email

        def espion(serveur, *args, **kwargs):
            partis.append((kwargs.get("email_to"), kwargs.get("body") or ""))
            return originale(serveur, *args, **kwargs)

        def envoyer(**valeurs):
            del partis[:]
            courriel = self.env["mail.mail"].sudo().create(dict({
                "subject": "zz confirmation avis", "body_html": "<p>zz corps avis</p>",
                "model": "resource.booking", "res_id": resa.id,
                "email_from": "zz-essai-avis@example.invalid", "auto_delete": False,
            }, **valeurs))
            with patch.object(Serveur, "build_email", espion), \
                    patch.object(Serveur, "send_email", lambda *a, **k: "<zz@example.invalid>"):
                courriel.send()
            self.assertEqual(len(partis), 1)
            self.assertNotIn(lien, courriel.body_html, "rien de signé ne reste en base")
            return partis[0][1]

        pour_elle = envoyer(recipient_ids=[(4, self.personne.id)])
        self.assertIn(lien, pour_elle)
        self.assertIn(INV_FR, pour_elle)
        self.assertIn("zz corps avis", pour_elle)
        self.assertIn(lien, envoyer(email_to=self.personne.email))
        for nom, valeurs in (
                ("un tiers", {"recipient_ids": [(4, tiers.id)]}),
                ("une liste", {"email_to": "%s,%s" % (self.personne.email, tiers.email)}),
                ("un autre modèle", {"recipient_ids": [(4, self.personne.id)],
                                     "model": "res.partner", "res_id": self.personne.id})):
            with self.subTest(cas=nom):
                corps = envoyer(**valeurs)
                self.assertNotIn("/calendar/meeting/recording/", corps)
                self.assertNotIn(INV_FR, corps)
        resa.meeting_id.sudo().user_id = self.env.ref("base.user_root")
        self.assertNotIn("/calendar/meeting/recording/",
                         envoyer(recipient_ids=[(4, self.personne.id)]),
                         "une rencontre que nous ne tenons pas n'a pas de lien")
        resa.meeting_id.sudo().user_id = interne
        self.assertIn(lien, envoyer(recipient_ids=[(4, self.personne.id)]))
        self.societe.sudo().bf_recording_consent_mode = "legacy"
        self.assertNotIn("/calendar/meeting/recording/",
                         envoyer(recipient_ids=[(4, self.personne.id)]))

    def test_la_pre_migration_refuse_un_registre_trop_vieux(self):
        """Point 1. Le script `pre` passe sur le registre du banc, et REFUSE
        dès qu'une des méthodes requises manque à `privacy.consent`."""
        script = load_script(os.path.join(
            get_module_path("bf_appointment"), "migrations", "18.0.3.5.0",
            "pre-registre.py"), "zz_bf_appointment_pre_registre")
        script.migrate(self.env.cr, "18.0.3.4.0")
        Consent = type(self.env["privacy.consent"])
        self.assertEqual(
            set(script.REQUISES), {"_privacy_latest_decisions", "_privacy_standing_refusals"})
        for nom in script.REQUISES:
            with self.subTest(methode=nom):
                porteuses = [(k, vars(k)[nom]) for k in Consent.__mro__ if nom in vars(k)]
                self.assertTrue(porteuses)
                for classe, _originale in porteuses:
                    delattr(classe, nom)
                try:
                    with self.assertRaises(RuntimeError) as leve:
                        script.migrate(self.env.cr, "18.0.3.4.0")
                finally:
                    for classe, originale in porteuses:
                        setattr(classe, nom, originale)
                self.assertIn(nom, str(leve.exception))
                self.assertIn("bf_appointment", str(leve.exception))
        script.migrate(self.env.cr, "18.0.3.4.0")


@tagged("post_install", "-at_install", "bf_appointment", "avis")
class TestAvisPagesPubliques(HttpCase):

    def setUp(self):
        super().setUp()
        if not self.env["ir.module.module"].sudo().search_count(
                [("name", "=", "website"), ("state", "=", "installed")]):
            self.skipTest("module `website` absent : routes non routées")
        _decor(self, "zz-type-avis-page")
        # Le limiteur de réservations est en mémoire, par adresse IP, et tous
        # les essais HTTP du module viennent de 127.0.0.1 : sans ce ménage,
        # les demandes d'ici épuisent le seau d'un essai qui passe après.
        from odoo.addons.bf_appointment.controllers import main as ctrl
        ctrl._bucket_data.clear()
        self.addCleanup(ctrl._bucket_data.clear)
        self.env.cr.flush()

    def _avis(self):
        self.societe.sudo().bf_recording_consent_mode = "notice"
        self.env.cr.flush()

    def _page(self):
        reponse = self.url_open("/appointment/%s" % self.type_rdv.slug)
        self.assertEqual(reponse.status_code, 200)
        return reponse.text

    def _reserver(self, page, courriel, **champs):
        jeton = re.search(r'name="csrf_token"[^>]*value="([^"]+)"', page).group(1)
        donnees = {"csrf_token": jeton, "name": "zz personne avis", "email": courriel}
        donnees.update(champs)
        with patch.object(type(self.env["resource.booking"]),
                          "_send_appointment_email", lambda *a, **k: None):
            reponse = self.url_open("/appointment/%s/book" % self.type_rdv.slug, data=donnees)
        resa = self.env["resource.booking"].sudo().search([
            ("type_id", "=", self.type_rdv.id), ("partner_ids.email", "=", courriel)])
        return reponse, resa

    def _version_montree(self, page):
        trouve = re.search(r'name="bf_recording_notice_version"[^>]*value="(\d+)"', page)
        return trouve and trouve.group(1)

    # -- B7 et A3 : le formulaire d'accueil -----------------------------------

    def test_en_mode_herite_la_case_obligatoire_reste(self):
        page = self._page()
        self.assertIn('id="bf_consent_recording"', page)
        self.assertNotIn('name="bf_recording_choice"', page)
        self.assertNotIn(INV_FR, page)
        reponse, resa = self._reserver(page, "zz.herite.avis@example.invalid")
        self.assertFalse(resa, "sans la case, le mode hérité refuse toujours la demande")

    def test_en_mode_avis_la_page_informe_et_n_exige_rien(self):
        self._avis()
        page = self._page()
        self.assertNotIn('id="bf_consent_recording"', page, "la case obligatoire est restée")
        self.assertNotIn('name="bf_consent_recording"', page)
        self.assertIn(INV_FR, page, "la page montre le texte de la version consignée")
        self.assertIn(REF_FR, page)
        self.assertNotIn(INV_EN, page)
        self.assertIn('name="bf_recording_choice"', page)
        self.assertEqual(self._version_montree(page), str(self.version.id))
        self.assertIn("9.1-zzavis", page, "la page nomme la version")
        # La page publique est en français par défaut.
        self.assertIn("Je préfère que la rencontre ne soit pas enregistrée", page)
        self.assertNotIn("I would rather the meeting not be recorded", page)

    def test_en_mode_avis_la_page_anglaise_informe_en_anglais(self):
        """Ce que lit une personne externe sur la page anglaise du site."""
        site = self.env["website"].sudo().search([], limit=1)
        publiees = site.language_ids.mapped("code")
        defaut = site.default_lang_id.code
        anglais = next((c for c in publiees if c.startswith("en") and c != defaut), None)
        if not anglais:
            self.skipTest("le site ne publie pas d'anglais : publiées = %s" % publiees)
        self._avis()
        reponse = self.url_open("/%s/appointment/%s" % (
            self.env["res.lang"]._lang_get(anglais).url_code, self.type_rdv.slug))
        self.assertEqual(reponse.status_code, 200)
        page = reponse.text
        self.assertIn(INV_EN, page, "la page anglaise montre la partie anglaise de la version")
        self.assertIn(REF_EN, page)
        self.assertNotIn(INV_FR, page)
        self.assertNotIn(REF_FR, page)
        for attendu in ("I would rather the meeting not be recorded",
                        "I do not refuse the recording",
                        "I refuse the recording: no meeting report",
                        "I refuse the recording: meeting report written by hand",
                        "Notice version:"):
            self.assertIn(attendu, page)
        for absent in ("Je préfère que la rencontre ne soit pas enregistrée", "Version de l’avis"):
            self.assertNotIn(absent, page)

    def test_en_mode_avis_la_reservation_passe_sans_case_et_garde_la_trace(self):
        self._avis()
        page = self._page()
        reponse, resa = self._reserver(
            page, "zz.informee.avis@example.invalid",
            bf_recording_notice_version=self._version_montree(page), bf_recording_choice="")
        self.assertEqual(len(resa), 1, reponse.url)
        self.assertTrue(resa.bf_recording_informed_at)
        self.assertEqual(resa.bf_recording_notice_version_id, self.version)
        self.assertFalse(_consentements(self, resa.partner_id))
        self.assertEqual(resa.bf_consent_state, "informed")

    def test_en_mode_avis_le_refus_d_une_personne_inconnue_va_au_registre(self):
        """Point 5 (a), en HTTP. L'adresse n'était connue de personne : la
        fiche naît de cette réservation, et le refus est son premier mot."""
        self._avis()
        page = self._page()
        reponse, resa = self._reserver(
            page, "zz.refus.avis@example.invalid",
            bf_recording_notice_version=self._version_montree(page),
            bf_recording_choice="no_report")
        self.assertEqual(len(resa), 1, reponse.url)
        self.assertTrue(resa.bf_recording_subject_created)
        consent = _consentements(self, resa.partner_id)
        self.assertEqual(len(consent), 1)
        self.assertEqual(consent.status, "refused")
        self.assertEqual(consent.bf_recording_refusal_choice, "no_report")
        self.assertEqual(consent.notice_version_id, self.version)
        preuve = self.env["privacy.consent.evidence"].sudo().search(
            [("consent_id", "=", consent.id)])
        self.assertIn(INV_FR, preuve.consent_snapshot)
        self.assertTrue(preuve.ip_address, "la preuve porte la requête")
        self.assertFalse(resa.bf_recording_informed_at)
        self.assertFalse(resa.bf_recording_page_refusal_at)
        self.assertFalse(_taches(self, resa))

    def test_un_refus_forge_ne_reecrit_pas_le_dossier_d_une_cliente(self):
        """Point 5 (b), en HTTP. Un visiteur tape l'adresse d'une cliente qui
        a donné son accord exprès : son dossier ne bouge pas."""
        for rang, archivee in enumerate((False, True)):
            with self.subTest(fiche_archivee=archivee):
                adresse = "zz.cliente.%d.avis@example.invalid" % rang
                cliente = self.env["res.partner"].create({
                    "name": "zz cliente %d avis" % rang, "email": adresse})
                accord = self.env["privacy.consent"].sudo().create({
                    "subject_partner_id": cliente.id, "purpose_id": self.purpose.id,
                    "notice_id": self.notice.id, "status": "granted",
                    "granted_at": fields.Datetime.now() - timedelta(days=30)})
                if archivee:
                    cliente.active = False
                self._avis()
                page = self._page()
                reponse, resa = self._reserver(
                    page, adresse.upper(),
                    bf_recording_notice_version=self._version_montree(page),
                    bf_recording_choice="no_report")
                resa = resa or self.env["resource.booking"].sudo().search(
                    [("type_id", "=", self.type_rdv.id)], order="id desc", limit=1)
                self.assertEqual(len(resa), 1, reponse.url)
                self.env.invalidate_all()
                self.assertFalse(resa.bf_recording_subject_created)
                self.assertEqual(accord.status, "granted", "l'accord exprès reste")
                self.assertEqual(_consentements(self, cliente), accord)
                self.assertFalse(_consentements(self, resa.partner_id) - accord)
                self.assertTrue(resa.bf_recording_page_refusal_at)
                self.assertEqual(resa.bf_recording_page_refusal_choice, "no_report")
                self.assertIn("/appointment/%s/book" % self.type_rdv.slug,
                              resa.bf_recording_page_refusal_proof)
                self.assertEqual(resa.bf_consent_state, "refused")
                self.assertEqual(len(_taches(self, resa)), 1)

    def test_un_choix_inconnu_est_une_requete_mal_faite(self):
        """Point 18. Une valeur non vide inconnue : 400 sur les deux routes,
        et rien n'est créé ni confirmé. Jamais un silence."""
        self._avis()
        page = self._page()
        for choix in ("zz", "refuser", "no-report", "accept_all"):
            with self.subTest(route="book", choix=choix):
                reponse, resa = self._reserver(
                    page, "zz.malfaite.avis@example.invalid",
                    bf_recording_notice_version=self._version_montree(page),
                    bf_recording_choice=choix)
                self.assertEqual(reponse.status_code, 400)
                self.assertFalse(resa)
        self.assertFalse(self.env["res.partner"].sudo().with_context(active_test=False).search(
            [("email", "=", "zz.malfaite.avis@example.invalid")]))
        resa, base = self._lien("zz.lien.malfaite.avis@example.invalid")
        ouverte = self.url_open(base + "/schedule")
        jeton = re.search(r'name="csrf_token"[^>]*value="([^"]+)"', ouverte.text).group(1)
        quand = (fields.Datetime.now() + timedelta(days=3)).replace(
            minute=0, second=0, microsecond=0)
        reponse = self.url_open(base + "/confirm", data={
            "csrf_token": jeton, "when": pytz.utc.localize(quand).isoformat(),
            "bf_recording_notice_version": self._version_montree(ouverte.text),
            "bf_recording_choice": "zz"}, allow_redirects=False)
        self.assertEqual(reponse.status_code, 400)
        resa.invalidate_recordset()
        self.assertNotEqual(resa.state, "confirmed")
        self.assertFalse(resa.bf_recording_page_refusal_at)
        # Le même vocabulaire que la page de refus, normalisé.
        reponse, bonne = self._reserver(
            page, "zz.normalisee.avis@example.invalid",
            bf_recording_notice_version=self._version_montree(page),
            bf_recording_choice="  Manual_Report ")
        self.assertEqual(len(bonne), 1, reponse.url)
        self.assertEqual(
            _consentements(self, bonne.partner_id).bf_recording_refusal_choice, "manual_report")

    # -- La page de choix de créneau (lien personnel) ---------------------------

    def _lien(self, courriel):
        personne = self.env["res.partner"].create({"name": "zz lien avis", "email": courriel})
        resa = self.type_rdv._bf_create_onetime_link(personne)
        resa._portal_ensure_token()
        self.env.cr.flush()
        return resa, "/appointment/b/%d/%s" % (resa.id, resa.access_token)

    def _confirmer(self, resa, base, **champs):
        maintenant = fields.Datetime.now()
        creneaux = self.type_rdv._bf_candidate_slots(
            fields.Datetime.context_timestamp(resa, maintenant) + timedelta(hours=2),
            fields.Datetime.context_timestamp(resa, maintenant) + timedelta(days=7),
            limit=1)
        quand = creneaux[0].astimezone(pytz.utc)
        with patch.object(type(self.env["resource.booking"]),
                          "_send_appointment_email", lambda *a, **k: None):
            page = self.url_open(base + "/schedule")
            self.assertEqual(page.status_code, 200)
            jeton = re.search(r'name="csrf_token"[^>]*value="([^"]+)"', page.text).group(1)
            donnees = {"csrf_token": jeton, "when": quand.isoformat()}
            donnees.update({cle: valeur(page.text) if callable(valeur) else valeur
                            for cle, valeur in champs.items()})
            reponse = self.url_open(base + "/confirm", data=donnees, allow_redirects=False)
        self.assertIn(reponse.status_code, (302, 303))
        resa.invalidate_recordset()
        return page.text

    def test_la_page_de_creneau_montre_l_avis_et_la_confirmation_garde_la_trace(self):
        self._avis()
        resa, base = self._lien("zz.lien.avis@example.invalid")
        page = self._confirmer(resa, base, bf_recording_notice_version=self._version_montree)
        self.assertIn(INV_FR, page)
        self.assertIn('name="bf_recording_choice"', page)
        self.assertNotIn('name="bf_consent_recording"', page, "la case est restée")
        self.assertEqual(resa.state, "confirmed")
        self.assertTrue(resa.bf_recording_informed_at)
        self.assertEqual(resa.bf_recording_notice_version_id, self.version)
        self.assertFalse(_consentements(self, resa.partner_id))

    def test_la_page_de_creneau_consigne_le_refus_pour_la_rencontre(self):
        """Point 5 (b). Le lien personnel de réservation vise une fiche qui
        existait : le refus fait dans la fenêtre de confirmation vaut pour la
        rencontre, et la page de confirmation le dit sans rien promettre de plus."""
        self._avis()
        resa, base = self._lien("zz.lien.refus.avis@example.invalid")
        self._confirmer(resa, base, bf_recording_notice_version=self._version_montree,
                        bf_recording_choice="manual_report")
        self.assertEqual(resa.state, "confirmed")
        self.assertFalse(_consentements(self, resa.partner_id))
        self.assertTrue(resa.bf_recording_page_refusal_at)
        self.assertEqual(resa.bf_recording_page_refusal_choice, "manual_report")
        self.assertIn("/appointment/b/%d/.../confirm" % resa.id,
                      resa.bf_recording_page_refusal_proof)
        self.assertEqual(len(_taches(self, resa)), 1)
        reponse = _contrat(self, resa.meeting_id)
        if reponse is not None:
            self.assertEqual((reponse["blocked"], reponse["reason"]), (True, "refusal"))

    def test_la_page_de_confirmation_dit_la_portee_du_refus(self):
        """Point 5 (b). À qui vient de réserver (ce navigateur), la page de
        confirmation dit que le refus vaut pour cette rencontre, sans rien
        promettre de plus ; un autre navigateur n'en lit rien."""
        self._avis()
        adresse = "zz.portee.avis@example.invalid"
        self.env["res.partner"].create({"name": "zz portée avis", "email": adresse})
        page = self._page()
        reponse, resa = self._reserver(
            page, adresse, bf_recording_notice_version=self._version_montree(page),
            bf_recording_choice="no_report")
        self.assertEqual(len(resa), 1, reponse.url)
        resa._portal_ensure_token()
        self.env.cr.flush()
        base = "/appointment/b/%d/%s" % (resa.id, resa.access_token)
        self._confirmer(resa, base)
        self.assertEqual(resa.state, "confirmed")
        confirmation = self.url_open(base)
        self.assertEqual(confirmation.status_code, 200)
        self.assertIn("bf-recording-page-refusal", confirmation.text)
        self.assertIn("est noté pour cette rencontre", confirmation.text)
        self.assertNotIn("is noted for this meeting", confirmation.text)
        # Le renvoi au lien du courriel suit ce que le courriel porte vraiment.
        lien = "utilisez le lien sur l’enregistrement dans votre courriel"
        courriel = self.env["mail.mail"].sudo().new(
            {"model": "resource.booking", "res_id": resa.id})
        self.assertEqual(
            bool(courriel._bf_recording_booking_slot(resa.sudo()._bf_consent_subject())),
            resa._bf_recording_mail_has_refusal_link(),
            "la page et le courriel ne disent pas la même chose du lien")
        if resa._bf_recording_mail_has_refusal_link():
            self.assertIn(lien, confirmation.text)
        else:
            self.assertNotIn(lien, confirmation.text)
        with patch.object(type(resa), "_bf_recording_mail_has_refusal_link",
                          lambda self: False):
            sans_lien = self.url_open(base).text
        self.assertIn("est noté pour cette rencontre", sans_lien)
        self.assertNotIn(lien, sans_lien)
        self.assertIn("communiquez avec nous", sans_lien)
        with patch.object(type(resa), "_bf_recording_mail_has_refusal_link",
                          lambda self: True):
            avec_lien = self.url_open(base).text
        self.assertIn(lien, avec_lien)
        self.assertNotIn("communiquez avec nous", avec_lien)
        self.opener.cookies.clear()
        self.assertNotIn("bf-recording-page-refusal", self.url_open(base).text)
        # Une réservation sans refus ne porte pas ce paragraphe.
        sans_refus, autre = self._reserver(
            self._page(), "zz.portee.sans.avis@example.invalid",
            bf_recording_notice_version=self._version_montree(page), bf_recording_choice="")
        self.assertEqual(len(autre), 1, sans_refus.url)
        autre._portal_ensure_token()
        self.env.cr.flush()
        base_autre = "/appointment/b/%d/%s" % (autre.id, autre.access_token)
        self._confirmer(autre, base_autre)
        self.assertNotIn("bf-recording-page-refusal", self.url_open(base_autre).text)

    def test_en_mode_herite_la_page_de_creneau_garde_sa_case(self):
        resa, base = self._lien("zz.lien.herite.avis@example.invalid")
        page = self.url_open(base + "/schedule").text
        self.assertIn('name="bf_consent_recording"', page)
        self.assertNotIn('name="bf_recording_choice"', page)
        self.assertNotIn(INV_FR, page)

    # -- A12 : la route d'état ne rend plus la date ------------------------------

    def _etat(self, courriel):
        reponse = self.url_open(
            "/appointment/_consent_check",
            data=json.dumps({"jsonrpc": "2.0", "method": "call", "params": {
                "email": courriel, "slug": self.type_rdv.slug}}),
            headers={"Content-Type": "application/json"},
        )
        return reponse.json()["result"]

    def test_la_route_d_etat_ne_rend_plus_la_date(self):
        personne = self.env["res.partner"].create({
            "name": "zz etat avis", "email": "zz.etat.avis@example.invalid"})
        self.env["privacy.consent"].sudo().create({
            "subject_partner_id": personne.id, "purpose_id": self.purpose.id,
            "notice_id": self.notice.id, "status": "granted",
            "granted_at": fields.Datetime.now(),
        })
        self.env.cr.flush()
        connu = self._etat("zz.etat.avis@example.invalid")
        inconnu = self._etat("zz.personne.avis@example.invalid")
        self.assertIs(connu["recording"]["active"], True)
        self.assertIs(inconnu["recording"]["active"], False)
        for reponse in (connu, inconnu):
            for cle in ("recording", "marketing"):
                self.assertEqual(sorted(reponse[cle]), ["active"], reponse)
        self.assertNotIn(str(fields.Date.today().year), json.dumps(connu))

    def test_la_page_ne_promet_plus_de_date(self):
        page = self._page()
        self.assertNotIn('data-bf-date="recording"', page)
        self.assertNotIn('data-bf-date="marketing"', page)


@tagged("post_install", "-at_install", "bf_appointment", "avis")
class TestAvisDeuxLangues(TransactionCase):
    """Les libellés neufs se lisent en anglais ET en français.

    Même patron que `test_deux_langues.py` : le français que la montée a
    laissé en base est effacé, le catalogue LIVRÉ est rechargé, puis chaque
    texte est lu dans les deux langues. Un `fr_CA.po` dont les entrées neuves
    ne sont pas lues (terme absent du `.pot`) fait échouer ces essais.
    """

    CHAMPS = ("bf_recording_informed_at", "bf_recording_notice_version_id",
              "bf_consent_state", "bf_recording_consent_mode", "bf_recording_refusal_choice",
              "bf_recording_page_refusal_at", "bf_recording_subject_created")

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.env["res.lang"]._activate_lang("fr_CA")
        cls.env["res.lang"]._activate_lang("en_US")
        cr = cls.env.cr
        cr.execute(
            "UPDATE ir_model_fields SET field_description = field_description - 'fr_CA',"
            " help = help - 'fr_CA' WHERE name = ANY(%s)", [list(cls.CHAMPS)])
        cr.execute(
            "UPDATE ir_model_fields_selection s SET name = s.name - 'fr_CA'"
            " FROM ir_model_fields f WHERE f.id = s.field_id AND f.name = ANY(%s)",
            [list(cls.CHAMPS)])
        cls.vue = cls.env.ref("bf_appointment.res_config_settings_view_form_inherit")
        cr.execute("UPDATE ir_ui_view SET arch_db = arch_db - 'fr_CA' WHERE id = %s", [cls.vue.id])
        cls.env.invalidate_all()
        cls.env["ir.module.module"]._load_module_terms(["bf_appointment"], ["fr_CA"], overwrite=True)
        cls.env.invalidate_all()
        cls.env.registry.clear_cache()

    def _libelle(self, modele, champ, lang):
        m = self.env[modele].with_context(lang=lang)
        return m._fields[champ]._description_string(m.env)

    def _choix(self, modele, champ, cle, lang):
        m = self.env[modele].with_context(lang=lang)
        return dict(m._fields[champ]._description_selection(m.env))[cle]

    def test_libelle_d_un_champ(self):
        self.assertEqual(
            self._libelle("resource.booking", "bf_recording_informed_at", "en_US"),
            "Informed of the recording on")
        self.assertEqual(
            self._libelle("resource.booking", "bf_recording_informed_at", "fr_CA"),
            "Information sur l'enregistrement donnée le")
        # Les champs de la ronde 2.
        for champ, anglais, francais in (
                ("bf_recording_page_refusal_at", "Recording refused on the booking page on",
                 "Enregistrement refusé sur la page de réservation le"),
                ("bf_recording_subject_created", "Contact created by this booking",
                 "Contact créé par cette réservation")):
            self.assertEqual(self._libelle("resource.booking", champ, "en_US"), anglais)
            self.assertEqual(self._libelle("resource.booking", champ, "fr_CA"), francais)

    def test_choix(self):
        self.assertEqual(
            self._choix("resource.booking", "bf_consent_state", "informed", "en_US"),
            "Informed, no refusal")
        self.assertEqual(
            self._choix("resource.booking", "bf_consent_state", "informed", "fr_CA"),
            "Information donnée, aucun refus")
        self.assertEqual(
            self._choix("res.company", "bf_recording_consent_mode", "legacy", "fr_CA"),
            "Demander le consentement (comme avant)")
        # Un choix d'avant ce lot garde son français après le rechargement.
        self.assertEqual(
            self._choix("resource.booking", "bf_consent_state", "missing", "fr_CA"), "Manquant")

    def test_reglage(self):
        self.assertIn("Recording: consent mode", self.vue.with_context(lang="en_US").arch_db)
        fr = self.vue.with_context(lang="fr_CA").arch_db
        self.assertIn("Enregistrement : mode de consentement", fr)
        self.assertNotIn("Recording: consent mode", fr)


