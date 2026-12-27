"""Le mode « avis et lien de refus », côté modèle.

Le bloc de l'invitation et sa trace, l'accord implicite, le blocage et son
repérage, l'avis à l'organisateur. La page de refus, jouée en HTTP, est dans
`test_page_refus.py`.
"""

from datetime import timedelta
from unittest.mock import patch

from odoo import fields
from odoo.exceptions import AccessError, UserError
from odoo.tests.common import TransactionCase, new_test_user, tagged

from ..models.calendar_event import PARAM_INTERRUPTEUR
from .common_avis import (
    CORPS, INV_EN, INV_FR, PARTIE_INVITATION, REF_FR, SALLE, Sortants,
    consentement_avis, consentements_de, invite_de, lien_de, mode_avis,
    monter_decor_avis, rencontre_avis,
)

# La classe du bloc de l'avis dans un courriel. Recopiée, pas importée : ces
# essais doivent se charger aussi contre le code d'avant, pour y échouer.
SLOT_CLASS = "bf-recording-notice"


class _Base(Sortants, TransactionCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        monter_decor_avis(cls)

    def setUp(self):
        super().setUp()
        mode_avis(self)
        self.Event = self.env["calendar.event"]

    def _informer(self, event, partenaire, quand=None):
        """Poser la trace que l'envoi de l'invitation aurait laissée."""
        invite_de(event, partenaire).sudo().write({
            "bf_recording_informed_at": quand or (event.start - timedelta(days=2)),
            "bf_recording_notice_version_id": self.version.id,
            "bf_recording_informed_lang": "fr",
        })

    def _inviter_par_le_coeur(self, event):
        reperes = self._reperes()
        with self._espion():
            event.with_context(
                no_mail_to_attendees=False, mail_defer_seconds=0,
            ).attendee_ids._send_invitation_emails()
            self._vider(reperes)
        return reperes


@tagged("post_install", "-at_install", "bf_calendar_privacy", "avis")
class TestModeEtInvitation(_Base):

    # --- Le réglage -------------------------------------------------------
    def test_le_mode_herite_est_le_defaut_et_ne_change_rien(self):
        neuve = self.env["res.company"].sudo().create({"name": "zz essai avis bis"})
        self.assertEqual(neuve.bf_recording_consent_mode, "legacy")
        mode_avis(self, False)
        event = rencontre_avis(self, timedelta(days=3), self.invitee | self.invite2)
        self.assertFalse(event._bf_recording_notice_version())
        self.assertFalse(event._bf_recording_notice_slot(partner=self.invitee))
        self._inviter_par_le_coeur(event)
        self.assertTrue(self._pour(self.invitee.email), "l'invitation devait partir")
        for courriel in self.partis:
            self.assertNotIn(SLOT_CLASS, courriel["body"])
            self.assertNotIn(INV_FR, courriel["body"])
        self.assertFalse(invite_de(event, self.invitee).bf_recording_informed_at)
        self.assertFalse(event.with_user(self.collegue).bf_recording_banner)

    def test_le_mode_avis_exige_les_deux_parties_de_l_avis(self):
        event = rencontre_avis(self, timedelta(days=3), self.invitee)
        self.assertEqual(event._bf_recording_notice_version(), self.version)
        self.env["privacy.notice.version"].sudo().create({
            "notice_id": self.notice.id, "version": "9.2",
            "body": PARTIE_INVITATION + "<h2>zz sans page de refus</h2>",
            "effective_date": fields.Date.today(),
        })
        self.notice.invalidate_recordset(["current_version_id"])
        self.assertNotEqual(self.notice.current_version_id, self.version)
        self.assertFalse(event._bf_recording_notice_version())
        self.assertFalse(event._bf_recording_notice_slot(partner=self.invitee))

    def test_une_finalite_a_consentement_expres_garde_le_mode_herite(self):
        self.finalite.sudo().requires_express_opt_in = True
        event = rencontre_avis(self, timedelta(days=3), self.invitee)
        self.assertFalse(event._bf_recording_notice_version())
        self._inviter_par_le_coeur(event)
        for courriel in self.partis:
            self.assertNotIn(SLOT_CLASS, courriel["body"])
        self.assertFalse(invite_de(event, self.invitee).bf_recording_informed_at)

    def test_le_texte_vient_de_la_version_scellee(self):
        from ..models.notice_parts import notice_part
        texte, langue = notice_part(CORPS, "invitation", "fr_CA")
        self.assertIn(INV_FR, texte)
        self.assertNotIn(INV_EN, texte)
        self.assertEqual(langue, "fr")
        self.assertIn(INV_EN, notice_part(CORPS, "invitation", "en_US")[0])
        # Une langue absente : l'autre sert, la personne est informée quand même.
        self.assertIn(INV_FR, notice_part(CORPS, "invitation", "es_ES")[0])
        self.assertEqual(notice_part("<p>zz</p>", "invitation", "fr"), (False, False))
        self.assertTrue(self.version.verify_integrity())
        event = rencontre_avis(self, timedelta(days=3), self.invitee)
        bloc = event._bf_recording_notice_slot(partner=self.invitee)
        self.assertIn(INV_FR, bloc)
        self.assertNotIn(REF_FR, bloc, "la page de refus n'est pas dans l'invitation")

    # --- L'invitation du cœur ---------------------------------------------
    def test_l_invitation_du_coeur_porte_le_bloc_de_chacun(self):
        event = rencontre_avis(
            self, timedelta(days=3), self.invitee | self.invite2 | self.collegue.partner_id)
        fr, en = invite_de(event, self.invitee), invite_de(event, self.invite2)
        self._inviter_par_le_coeur(event)
        pour_fr, pour_en = self._pour(self.invitee.email), self._pour(self.invite2.email)
        self.assertEqual(len(pour_fr), 1)
        self.assertEqual(len(pour_en), 1)
        self.assertIn(INV_FR, pour_fr[0]["body"])
        self.assertNotIn(INV_EN, pour_fr[0]["body"])
        self.assertIn(lien_de(fr), pour_fr[0]["body"])
        self.assertNotIn(lien_de(en), pour_fr[0]["body"])
        self.assertNotIn(en.access_token, pour_fr[0]["body"])
        self.assertIn(INV_EN, pour_en[0]["body"])
        self.assertIn(lien_de(en), pour_en[0]["body"])
        self.assertNotIn(lien_de(fr), pour_en[0]["body"])
        self.assertNotIn(fr.access_token, pour_en[0]["body"])
        pour_collegue = self._pour(self.collegue.email)
        self.assertTrue(pour_collegue, "le collègue reçoit son invitation")
        for courriel in pour_collegue + self._pour(self.organisateur.email):
            self.assertNotIn(SLOT_CLASS, courriel["body"])
            self.assertNotIn(INV_FR, courriel["body"])
            self.assertNotIn(INV_EN, courriel["body"])

    def test_la_trace_se_pose_a_l_envoi_reussi_et_pas_avant(self):
        event = rencontre_avis(
            self, timedelta(days=3), self.invitee | self.collegue.partner_id)
        fr = invite_de(event, self.invitee)
        reperes = self._reperes()
        invitation = self.env.ref("calendar.calendar_template_meeting_invitation")
        with self._espion():
            # `force_send=False` : le message est écrit, le courriel attend en file.
            event.with_context(
                no_mail_to_attendees=False, mail_defer_seconds=0,
            ).attendee_ids._send_mail_to_attendees(invitation, force_send=False)
            self.assertFalse(self.partis)
            self.assertFalse(fr.bf_recording_informed_at, "rien n'est encore parti")
            self._vider(reperes)
        self.assertTrue(self._pour(self.invitee.email))
        fr.invalidate_recordset()
        self.assertTrue(fr.bf_recording_informed_at)
        self.assertEqual(fr.bf_recording_notice_version_id, self.version)
        self.assertEqual(fr.bf_recording_informed_lang, "fr")
        self.assertFalse(invite_de(event, self.collegue.partner_id).bf_recording_informed_at)
        self.assertFalse(invite_de(event, self.organisateur.partner_id).bf_recording_informed_at)
        self.assertFalse(consentements_de(self, self.invitee), "informer ne consigne aucun accord")

    def test_le_gabarit_du_client_n_est_ni_reecrit_ni_possede(self):
        gabarit = self.env.ref("calendar.calendar_template_meeting_invitation")
        # Le corps d'un gabarit est traduit : le client l'a modifié dans la
        # langue de son invitée.
        gabarit = gabarit.with_context(lang=self.invitee.lang)
        gabarit.sudo().body_html = "<p>ZZ-TEXTE-DU-CLIENT</p>"
        avant = gabarit.body_html
        event = rencontre_avis(self, timedelta(days=3), self.invitee)
        self._inviter_par_le_coeur(event)
        corps = self._pour(self.invitee.email)[0]["body"]
        self.assertIn("ZZ-TEXTE-DU-CLIENT", corps)
        self.assertIn(INV_FR, corps)
        gabarit.invalidate_recordset()
        self.assertEqual(gabarit.body_html, avant)
        possedes = self.env["ir.model.data"].sudo().search([
            ("module", "=", "bf_calendar_privacy"), ("model", "=", "mail.template")])
        self.assertFalse(possedes, "une montée ne doit pouvoir réécrire aucun gabarit")

    def test_seule_l_invitation_porte_le_bloc(self):
        event = rencontre_avis(self, timedelta(days=3), self.invitee)
        rappel = self.env.ref("calendar.calendar_template_meeting_reminder")
        reperes = self._reperes()
        with self._espion():
            event.with_context(
                no_mail_to_attendees=False, mail_defer_seconds=0,
            ).attendee_ids._send_mail_to_attendees(rappel, force_send=True)
            self._vider(reperes)
        self.assertTrue(self._pour(self.invitee.email))
        for courriel in self.partis:
            self.assertNotIn(SLOT_CLASS, courriel["body"])
        self.assertFalse(invite_de(event, self.invitee).bf_recording_informed_at)

    def test_une_rencontre_passee_ne_porte_ni_bloc_ni_trace(self):
        """Une rencontre que l'avis ne concerne plus : rien à annoncer."""
        passee = rencontre_avis(self, timedelta(days=-3), self.invitee)
        self.assertTrue(passee._bf_recording_notice_version(), "le mode doit être effectif")
        self.assertFalse(passee._bf_recording_notice_slot())
        self.assertFalse(passee._bf_recording_notice_slot(partner=self.invitee))
        self.assertFalse(passee._bf_recording_mark_informed(self.invitee))
        self.assertFalse(invite_de(passee, self.invitee).bf_recording_informed_at)
        a_venir = rencontre_avis(self, timedelta(days=3), self.invitee)
        self.assertIn(INV_FR, a_venir._bf_recording_notice_slot(partner=self.invitee))
        self.assertTrue(a_venir._bf_recording_mark_informed(self.invitee))

    def test_un_envoi_qui_echoue_ne_pose_aucune_trace(self):
        """Par le vrai chemin d'envoi : le serveur de courriel REFUSE le
        message. Rien n'est simulé de ce que fait `mail.mail` ensuite."""
        event = rencontre_avis(self, timedelta(days=3), self.invitee)
        fr = invite_de(event, self.invitee)
        reperes = self._reperes()
        invitation = self.env.ref("calendar.calendar_template_meeting_invitation")
        event.with_context(
            no_mail_to_attendees=False, mail_defer_seconds=0,
        ).attendee_ids._send_mail_to_attendees(invitation, force_send=False)
        courriel = self._depuis(reperes, "mail.mail").filtered(
            lambda m: self.invitee in m.recipient_ids)
        self.assertEqual(len(courriel), 1, "le courriel de l'invitée devait attendre en file")
        Serveur = type(self.env["ir.mail_server"])
        appels = []

        def refuse(serveur, *args, **kwargs):
            appels.append(1)
            raise OSError("zz refus du serveur avis")

        with patch.object(Serveur, "send_email", refuse):
            courriel.send(raise_exception=False)
        self.assertEqual(len(appels), 1, "l'envoi est allé jusqu'au serveur de courriel")
        self.assertEqual(courriel.exists().state, "exception")
        self.assertIn("zz refus du serveur avis", courriel.failure_reason)
        fr.invalidate_recordset()
        self.assertFalse(fr.bf_recording_informed_at, "un courriel refusé n'a informé personne")
        self.assertFalse(fr.bf_recording_notice_version_id)
        # Le même courriel, remis en file et accepté cette fois : la trace se pose.
        courriel.write({"state": "outgoing", "failure_reason": False})
        with self._espion():
            courriel.send()
        self.assertTrue(self._pour(self.invitee.email))
        fr.invalidate_recordset()
        self.assertTrue(fr.bf_recording_informed_at)
        self.assertEqual(fr.bf_recording_informed_channel, "invitation")

    def test_la_trace_ne_va_qu_aux_destinataires_servis(self):
        event = rencontre_avis(self, timedelta(days=3), self.invitee | self.invite2)
        faits = event._bf_recording_mark_informed(self.invitee)
        self.assertEqual(faits, invite_de(event, self.invitee))
        self.assertTrue(invite_de(event, self.invitee).bf_recording_informed_at)
        self.assertFalse(invite_de(event, self.invite2).bf_recording_informed_at)

    def test_une_rencontre_sans_invite_externe_ne_porte_pas_le_bloc(self):
        """Entre collègues, il n'y a personne à informer."""
        event = rencontre_avis(self, timedelta(days=3), self.collegue.partner_id)
        self.assertTrue(event._bf_recording_notice_version(), "le mode doit être effectif")
        self.assertFalse(event._bf_recording_notice_slot())
        gabarit = self.env.ref("bf_calendar_invite.mail_template_calendar_invite")
        corps = gabarit._render_field("body_html", event.ids, compute_lang=True)[event.id]
        self.assertNotIn(SLOT_CLASS, corps)

    # --- L'invitation du bouton COURRIEL ----------------------------------
    def test_l_invitation_du_bouton_courriel_est_refaite_par_destinataire(self):
        event = rencontre_avis(
            self, timedelta(days=3), self.invitee | self.invite2 | self.collegue.partner_id)
        fr, en = invite_de(event, self.invitee), invite_de(event, self.invite2)
        gabarit = self.env.ref("bf_calendar_invite.mail_template_calendar_invite")
        corps = gabarit._render_field("body_html", event.ids, compute_lang=True)[event.id]
        self.assertIn(SLOT_CLASS, corps, "l'organisateur voit le bloc en rédigeant")
        self.assertNotIn(
            "/calendar/meeting/recording/",
            corps.split(SLOT_CLASS, 1)[1].split("</section>", 1)[0])
        reperes = self._reperes()
        with self._espion():
            message = event.with_context(mail_defer_seconds=0).message_post(
                body=corps, message_type="comment", subtype_xmlid="mail.mt_comment",
                partner_ids=(self.invitee | self.invite2 | self.collegue.partner_id).ids,
                email_layout_xmlid="bf_onboarding_base.bf_mail_layout",
            )
            self._vider(reperes)
        pour_fr, pour_en = self._pour(self.invitee.email), self._pour(self.invite2.email)
        self.assertEqual(len(pour_fr), 1)
        self.assertEqual(len(pour_en), 1)
        self.assertIn(INV_FR, pour_fr[0]["body"])
        self.assertIn(lien_de(fr), pour_fr[0]["body"])
        self.assertNotIn(lien_de(en), pour_fr[0]["body"])
        self.assertIn(INV_EN, pour_en[0]["body"])
        self.assertNotIn(INV_FR, pour_en[0]["body"])
        self.assertIn(lien_de(en), pour_en[0]["body"])
        pour_collegue = self._pour(self.collegue.email)
        self.assertTrue(pour_collegue)
        for courriel in pour_collegue:
            self.assertNotIn(SLOT_CLASS, courriel["body"])
            self.assertNotIn(INV_EN, courriel["body"])
        # Le fil garde le message tel que rédigé : aucun lien personnel en base.
        self.assertNotIn(fr._bf_recording_link_signature(), message.body)
        self.assertNotIn(en._bf_recording_link_signature(), message.body)
        fr.invalidate_recordset()
        en.invalidate_recordset()
        self.assertEqual(fr.bf_recording_notice_version_id, self.version)
        self.assertEqual(en.bf_recording_informed_lang, "en")
        self.assertFalse(invite_de(event, self.collegue.partner_id).bf_recording_informed_at)

    def test_un_autre_message_de_la_rencontre_ne_porte_rien(self):
        event = rencontre_avis(self, timedelta(days=3), self.invitee)
        reperes = self._reperes()
        with self._espion():
            event.with_context(mail_defer_seconds=0).message_post(
                body="zz un mot", message_type="comment", subtype_xmlid="mail.mt_comment",
                partner_ids=self.invitee.ids)
            self._vider(reperes)
        self.assertTrue(self._pour(self.invitee.email))
        for courriel in self.partis:
            self.assertNotIn(SLOT_CLASS, courriel["body"])
        self.assertFalse(invite_de(event, self.invitee).bf_recording_informed_at)

    # --- La relance de deux jours -----------------------------------------
    def _relance(self):
        self.env["ir.config_parameter"].sudo().set_param(PARAM_INTERRUPTEUR, "1")
        demandes = []
        Consent = type(self.env["privacy.consent"])
        with patch.object(Consent, "_send_consent_request_email",
                          lambda consent: demandes.append(consent.subject_partner_id.id)):
            self.Event._cron_bf_recording_consent_requests()
        return demandes

    def test_la_relance_ne_demande_rien_a_qui_l_invitation_a_informe(self):
        event = rencontre_avis(self, timedelta(days=1), self.invitee | self.invite2)
        self._informer(event, self.invitee, quand=fields.Datetime.now())
        demandes = self._relance()
        self.assertNotIn(self.invitee.id, demandes)
        self.assertIn(self.invite2.id, demandes, "qui n'a pas été informé se fait demander")
        self.assertFalse(consentements_de(self, self.invitee))

    def test_la_relance_demande_comme_avant_en_mode_herite(self):
        mode_avis(self, False)
        event = rencontre_avis(self, timedelta(days=1), self.invitee | self.invite2)
        self._informer(event, self.invitee, quand=fields.Datetime.now())
        demandes = self._relance()
        self.assertIn(self.invitee.id, demandes)
        self.assertIn(self.invite2.id, demandes)


@tagged("post_install", "-at_install", "bf_calendar_privacy", "avis")
class TestAccordImplicite(_Base):

    def _cron(self):
        return self.Event._cron_bf_recording_implied_consents()

    def test_accord_consigne_une_fois_la_rencontre_commencee(self):
        event = rencontre_avis(self, -timedelta(hours=1), self.invitee)
        self._informer(event, self.invitee)
        fr = invite_de(event, self.invitee)
        reperes = self._reperes()
        self._cron()
        consent = consentements_de(self, self.invitee)
        self.assertEqual(len(consent), 1)
        self.assertEqual(consent.status, "granted")
        self.assertEqual(consent.consent_form, "implied")
        self.assertEqual(consent.collection_method, "notice")
        self.assertEqual(consent.granted_at, event.start)
        self.assertEqual(consent.informed_at, fr.bf_recording_informed_at)
        self.assertEqual(consent.notice_version_id, self.version)
        self.assertEqual(consent.company_id, self.societe)
        self.assertEqual(consent.bf_recording_event_id, event)
        self.assertEqual(consent.evidence_ids.mapped("evidence_type"), ["notice_sent"])
        self.assertEqual(consent.evidence_ids.consent_action, "inform")
        self.assertTrue(fr.bf_recording_settled_at)
        self._rien_n_est_parti(reperes, "consigner un accord implicite")

    def test_rien_avant_le_debut(self):
        event = rencontre_avis(self, timedelta(hours=2), self.invitee)
        self._informer(event, self.invitee)
        self._cron()
        self.assertFalse(consentements_de(self, self.invitee))
        self.assertFalse(invite_de(event, self.invitee).bf_recording_settled_at)
        # Appelé directement, l'examen refuse aussi, et ne se marque pas : la
        # rencontre sera examinée une fois commencée.
        self.assertFalse(invite_de(event, self.invitee)._bf_recording_settle())
        self.assertFalse(consentements_de(self, self.invitee))
        self.assertFalse(invite_de(event, self.invitee).bf_recording_settled_at)

    def test_rien_si_l_information_n_a_pas_precede_le_debut(self):
        event = rencontre_avis(self, -timedelta(hours=1), self.invitee)
        self._informer(event, self.invitee, quand=event.start + timedelta(minutes=5))
        self._cron()
        self.assertFalse(consentements_de(self, self.invitee))
        self.assertTrue(invite_de(event, self.invitee).bf_recording_settled_at)

    def test_rien_sans_information(self):
        rencontre_avis(self, -timedelta(hours=1), self.invitee)
        self._cron()
        self.assertFalse(consentements_de(self, self.invitee))

    def test_rien_pour_qui_a_decline(self):
        event = rencontre_avis(self, -timedelta(hours=1), self.invitee)
        self._informer(event, self.invitee)
        invite_de(event, self.invitee).sudo().state = "declined"
        self._cron()
        self.assertFalse(consentements_de(self, self.invitee))
        self.assertTrue(invite_de(event, self.invitee).bf_recording_settled_at)

    def test_rien_par_dessus_un_refus(self):
        event = rencontre_avis(self, -timedelta(hours=1), self.invitee)
        self._informer(event, self.invitee)
        refus = consentement_avis(self, self.invitee, "refused")
        self._cron()
        self.assertEqual(consentements_de(self, self.invitee), refus)

    def test_rien_par_dessus_un_refus_de_transcription(self):
        event = rencontre_avis(self, -timedelta(hours=1), self.invitee)
        self._informer(event, self.invitee)
        consentement_avis(self, self.invitee, "refused", finalite=self.finalite_transcription)
        self._cron()
        self.assertFalse(consentements_de(self, self.invitee))
        self.assertTrue(invite_de(event, self.invitee).bf_recording_settled_at)

    def test_rien_pour_un_usager_interne(self):
        event = rencontre_avis(self, -timedelta(hours=1), self.collegue.partner_id)
        self._informer(event, self.collegue.partner_id)
        self._cron()
        self.assertFalse(consentements_de(self, self.collegue.partner_id))
        self.assertTrue(invite_de(event, self.collegue.partner_id).bf_recording_settled_at)

    def test_rien_pour_une_finalite_a_consentement_expres(self):
        event = rencontre_avis(self, -timedelta(hours=1), self.invitee)
        self._informer(event, self.invitee)
        self.finalite.sudo().requires_express_opt_in = True
        self._cron()
        self.assertFalse(consentements_de(self, self.invitee))
        self.assertTrue(
            invite_de(event, self.invitee).bf_recording_settled_at,
            "l'invité est examiné et classé, sans erreur ni accord")

    def test_rien_en_mode_herite(self):
        event = rencontre_avis(self, -timedelta(hours=1), self.invitee)
        self._informer(event, self.invitee)
        mode_avis(self, False)
        self._cron()
        self.assertFalse(consentements_de(self, self.invitee))

    def test_rien_pour_une_rencontre_archivee(self):
        event = rencontre_avis(self, -timedelta(hours=1), self.invitee)
        self._informer(event, self.invitee)
        event.sudo().active = False
        self._cron()
        self.assertFalse(consentements_de(self, self.invitee))

    def test_rejouer_ne_consigne_rien_de_plus(self):
        event = rencontre_avis(self, -timedelta(hours=1), self.invitee)
        self._informer(event, self.invitee)
        self._cron()
        self._cron()
        self.assertEqual(len(consentements_de(self, self.invitee)), 1)
        # Même si la marque d'examen se perdait, le socle ne double pas l'accord.
        invite_de(event, self.invitee).sudo().bf_recording_settled_at = False
        self._cron()
        self.assertEqual(len(consentements_de(self, self.invitee)), 1)

    def test_un_accord_expres_en_vigueur_n_est_pas_double(self):
        expres = consentement_avis(
            self, self.invitee, "granted", quand=fields.Datetime.now() - timedelta(days=30))
        event = rencontre_avis(self, -timedelta(hours=1), self.invitee)
        self._informer(event, self.invitee)
        self._cron()
        self.assertEqual(consentements_de(self, self.invitee), expres)
        self.assertEqual(expres.consent_form, "express")
        self.assertFalse(expres.bf_recording_event_id)


@tagged("post_install", "-at_install", "bf_calendar_privacy", "avis")
class TestBlocage(_Base):

    def test_un_refus_bloque_et_dit_qui_quoi_quand(self):
        event = rencontre_avis(self, timedelta(days=2), self.invitee | self.invite2)
        self.assertEqual(event._bf_recording_block_state(), {
            "blocked": False, "event_id": event.id, "refusals": [], "reason": "no_refusal"})
        quand = fields.Datetime.now().replace(microsecond=0) - timedelta(hours=3)
        consentement_avis(self, self.invitee, "refused", quand=quand,
                           bf_recording_refusal_choice="manual_report")
        etat = event._bf_recording_block_state()
        self.assertTrue(etat["blocked"])
        self.assertEqual(etat["reason"], "refusal")
        self.assertEqual(etat["refusals"], [{
            "partner_id": self.invitee.id, "name": self.invitee.name,
            "choice": "manual_report", "date": fields.Datetime.to_string(quand),
        }])
        event.invalidate_recordset()
        self.assertTrue(event.bf_recording_blocked)
        self.assertEqual(event.bf_recording_refusal_details, etat["refusals"])

    def test_un_refus_de_transcription_bloque_aussi(self):
        event = rencontre_avis(self, timedelta(days=2), self.invitee)
        consentement_avis(self, self.invitee, "refused", finalite=self.finalite_transcription)
        etat = event._bf_recording_block_state()
        self.assertTrue(etat["blocked"])
        self.assertEqual(etat["refusals"][0]["choice"], "unspecified")

    def test_un_retrait_bloque_comme_un_refus(self):
        event = rencontre_avis(self, timedelta(days=2), self.invitee)
        consentement_avis(self, self.invitee, "withdrawn")
        self.assertTrue(event._bf_recording_block_state()["blocked"])

    def test_le_dernier_mot_decide(self):
        event = rencontre_avis(self, timedelta(days=2), self.invitee | self.invite2)
        maintenant = fields.Datetime.now()
        consentement_avis(self, self.invitee, "refused", quand=maintenant - timedelta(days=9))
        consentement_avis(self, self.invitee, "granted", quand=maintenant - timedelta(days=2))
        self.assertFalse(event._bf_recording_block_state()["blocked"])
        consentement_avis(self, self.invite2, "granted", quand=maintenant - timedelta(days=9))
        consentement_avis(self, self.invite2, "refused", quand=maintenant - timedelta(days=2))
        etat = event._bf_recording_block_state()
        self.assertTrue(etat["blocked"])
        self.assertEqual([ligne["partner_id"] for ligne in etat["refusals"]], [self.invite2.id])

    def test_entre_deux_refus_le_detail_garde_le_plus_recent(self):
        """Un refus par finalité : une ligne par personne, celle du dernier."""
        event = rencontre_avis(self, timedelta(days=2), self.invitee | self.invite2)
        maintenant = fields.Datetime.now().replace(microsecond=0)
        ancien, recent = maintenant - timedelta(days=9), maintenant - timedelta(days=1)
        consentement_avis(self, self.invitee, "refused", quand=ancien,
                           bf_recording_refusal_choice="no_report")
        consentement_avis(self, self.invitee, "refused", finalite=self.finalite_transcription,
                           quand=recent, bf_recording_refusal_choice="manual_report")
        # Dans l'autre ordre de création : le plus récent a le plus petit identifiant.
        consentement_avis(self, self.invite2, "refused", finalite=self.finalite_transcription,
                           quand=recent, bf_recording_refusal_choice="manual_report")
        consentement_avis(self, self.invite2, "refused", quand=ancien,
                           bf_recording_refusal_choice="no_report")
        lignes = {l["partner_id"]: l for l in event._bf_recording_block_state()["refusals"]}
        self.assertEqual(sorted(lignes), sorted((self.invitee | self.invite2).ids))
        for partenaire in self.invitee | self.invite2:
            self.assertEqual(lignes[partenaire.id]["choice"], "manual_report", partenaire.name)
            self.assertEqual(lignes[partenaire.id]["date"], fields.Datetime.to_string(recent))

    def test_une_demande_en_attente_ne_dit_rien(self):
        event = rencontre_avis(self, timedelta(days=2), self.invitee)
        consentement_avis(self, self.invitee, "pending")
        self.assertFalse(event._bf_recording_block_state()["blocked"])

    def test_sans_invite_externe_jamais_bloquee(self):
        event = rencontre_avis(self, timedelta(days=2), self.collegue.partner_id)
        consentement_avis(self, self.collegue.partner_id, "refused")
        consentement_avis(self, self.organisateur.partner_id, "refused")
        self.assertEqual(event._bf_recording_block_state(), {
            "blocked": False, "event_id": event.id, "refusals": [],
            "reason": "no_external_guest"})

    def test_qui_a_decline_puis_refuse_bloque(self):
        """Décliner puis refuser, c'est refuser : la page l'a dit à la
        personne, et son refus tient si elle vient quand même."""
        event = rencontre_avis(self, timedelta(days=2), self.invitee | self.invite2)
        consentement_avis(self, self.invitee, "refused")
        invite_de(event, self.invitee).sudo().state = "declined"
        etat = event._bf_recording_block_state()
        self.assertTrue(etat["blocked"])
        self.assertEqual(etat["reason"], "refusal")
        seule = rencontre_avis(self, timedelta(days=2), self.invitee)
        invite_de(seule, self.invitee).sudo().state = "declined"
        self.assertEqual(seule._bf_recording_block_state()["reason"], "refusal",
                         "une invitée qui a décliné reste une invitée externe")

    def test_le_refus_consigne_par_une_autre_societe_bloque(self):
        """Pour le BLOCAGE, un refus consigné dans n'importe quelle société de
        la base compte : finalité de l'autre société comprise."""
        event = rencontre_avis(self, timedelta(days=2), self.invitee | self.invite2)
        autre = self.env["res.company"].sudo().create({"name": "zz autre avis"})
        consentement_avis(self, self.invitee, "refused", company_id=autre.id)
        self.assertTrue(event._bf_recording_block_state()["blocked"])
        finalite_autre = self.env["privacy.purpose"].sudo().create({
            "name": "zz enregistrement autre avis", "code": "recording",
            "company_id": autre.id})
        consentement_avis(self, self.invite2, "refused", finalite=finalite_autre,
                           company_id=autre.id)
        self.assertEqual(
            {ligne["partner_id"] for ligne in event._bf_recording_block_state()["refusals"]},
            {self.invitee.id, self.invite2.id})

    # --- Le repérage ------------------------------------------------------
    def _lookup(self, **criteres):
        return self.Event.with_user(self.garde).bf_recording_block_lookup(**criteres)

    def test_reperage_par_identifiant_et_forme_de_la_reponse(self):
        event = rencontre_avis(self, timedelta(days=2), self.invitee)
        consentement_avis(self, self.invitee, "refused", bf_recording_refusal_choice="no_report")
        reponse = self._lookup(event_id=event.id)
        self.assertEqual(sorted(reponse), ["blocked", "event_id", "reason", "refusals"])
        self.assertTrue(reponse["blocked"])
        self.assertEqual(reponse["event_id"], event.id)
        self.assertEqual(sorted(reponse["refusals"][0]), ["choice", "date", "name", "partner_id"])
        self.assertEqual(reponse["refusals"][0]["choice"], "no_report")

    def test_reperage_reserve_aux_usagers_internes(self):
        portail = new_test_user(
            self.env, login="zz_portail_avis", groups="base.group_portal",
            email="zz-portail-avis@example.invalid")
        event = rencontre_avis(self, timedelta(days=2), self.invitee)
        with self.assertRaises(AccessError):
            self.Event.with_user(portail).bf_recording_block_lookup(event_id=event.id)
        with self.assertRaises(AccessError):
            self.Event.with_user(self.env.ref("base.public_user")).bf_recording_block_lookup(
                emails=[self.invitee.email])

    def test_reperage_par_la_salle_departage_par_la_fenetre(self):
        proche = rencontre_avis(self, timedelta(days=2), self.invitee, videocall_location=SALLE)
        loin = rencontre_avis(self, timedelta(days=9), self.invite2, videocall_location=SALLE)
        consentement_avis(self, self.invitee, "refused")
        a_l_heure = self._lookup(
            talk_token="zzavisabc", start=fields.Datetime.to_string(proche.start))
        self.assertEqual(a_l_heure["event_id"], proche.id)
        self.assertTrue(a_l_heure["blocked"])
        dans = self._lookup(
            talk_token="zzavisabc",
            start=fields.Datetime.to_string(loin.start - timedelta(minutes=5)),
            stop=loin.stop.isoformat() + "Z")
        self.assertEqual(dans["event_id"], loin.id)
        self.assertFalse(dans["blocked"])
        ailleurs = self._lookup(
            talk_token="zzavisabc",
            start=fields.Datetime.to_string(loin.start + timedelta(days=30)),
            stop=fields.Datetime.to_string(loin.stop + timedelta(days=30)))
        self.assertEqual(ailleurs, {
            "blocked": False, "event_id": False, "refusals": [], "reason": "no_event"})

    def test_reperage_par_la_salle_lue_dans_le_lieu(self):
        event = rencontre_avis(self, timedelta(hours=2), self.invitee, location=SALLE)
        self.assertEqual(self._lookup(talk_token="zzavisabc")["event_id"], event.id)

    def test_un_jeton_voisin_ne_trouve_pas_la_salle(self):
        rencontre_avis(self, timedelta(hours=2), self.invitee, videocall_location=SALLE)
        self.assertNotEqual(self._lookup(talk_token="zzavisabc")["reason"], "no_event")
        for voisin in ("zzavisab", "zzavisab_", "zzavisab%", "zavisabc"):
            self.assertEqual(self._lookup(talk_token=voisin)["reason"], "no_event", voisin)

    def test_reperage_par_la_fenetre_et_les_adresses(self):
        event = rencontre_avis(self, timedelta(days=2), self.invitee)
        rencontre_avis(self, timedelta(days=2), self.invite2)
        consentement_avis(self, self.invitee, "refused")
        reponse = self._lookup(
            start=fields.Datetime.to_string(event.start),
            stop=fields.Datetime.to_string(event.stop),
            emails=[self.invitee.email.upper(), "zz-inconnu-avis@example.invalid"])
        self.assertEqual(reponse["event_id"], event.id)
        self.assertTrue(reponse["blocked"])

    def test_sans_rencontre_les_adresses_repondent(self):
        consentement_avis(self, self.invitee, "refused", bf_recording_refusal_choice="no_report")
        consentement_avis(self, self.collegue.partner_id, "refused")
        self.env.user.company_id = self.societe
        reponse = self.Event.with_user(self.garde).with_company(
            self.societe).bf_recording_block_lookup(
            emails="%s, %s, %s" % (self.invitee.email, self.invite2.email, self.collegue.email))
        self.assertEqual(reponse["reason"], "refusal_by_email")
        self.assertFalse(reponse["event_id"])
        self.assertEqual([l["partner_id"] for l in reponse["refusals"]], [self.invitee.id])
        sans = self._lookup(emails=[self.invite2.email])
        self.assertEqual(sans, {
            "blocked": False, "event_id": False, "refusals": [],
            "reason": "no_refusal_by_email"})
        self.assertEqual(self._lookup()["reason"], "no_event")


@tagged("post_install", "-at_install", "bf_calendar_privacy", "avis")
class TestAvisALOrganisateur(_Base):

    def _vers(self, reperes):
        """Les destinataires de tout ce qui s'est mis en file depuis `reperes`."""
        notifications = self._depuis(reperes, "mail.notification")
        courriels = self._depuis(reperes, "mail.mail")
        return notifications.res_partner_id | courriels.recipient_ids, courriels

    def test_un_refus_avise_l_organisateur_et_lui_seul(self):
        event = rencontre_avis(self, timedelta(days=2), self.invitee | self.invite2)
        reperes = self._reperes()
        consent = event.with_user(self.collegue).with_context(
            mail_defer_seconds=0)._bf_recording_register_refusal(
            self.invitee, "no_report", request_obj=None, note="zz dit au téléphone")
        self.assertEqual(consent.status, "refused")
        destinataires, courriels = self._vers(reperes)
        self.assertEqual(destinataires, self.organisateur.partner_id)
        self.assertFalse(any(c.email_to for c in courriels), "aucune adresse libre")
        avis = self._depuis(reperes, "mail.message").filtered(
            lambda m: m.model == "calendar.event" and m.res_id == event.id)
        self.assertEqual(len(avis), 1)
        self.assertEqual(avis.partner_ids, self.organisateur.partner_id)
        self.assertIn(self.invitee.name, avis.body)
        self.assertIn("No meeting report", avis.body)

    def test_l_organisateur_qui_consigne_n_est_pas_avise(self):
        event = rencontre_avis(self, timedelta(days=2), self.invitee)
        reperes = self._reperes()
        event.with_user(self.organisateur).with_context(
            mail_defer_seconds=0)._bf_recording_register_refusal(
            self.invitee, "no_report", request_obj=None)
        self.assertFalse(self._depuis(reperes, "mail.message").filtered(
            lambda m: m.model == "calendar.event" and m.res_id == event.id))
        self._rien_n_est_parti(reperes, "un refus consigné par l'organisateur")

    def test_le_bandeau_nomme_le_refus_ou_dit_qu_il_n_y_en_a_pas(self):
        event = rencontre_avis(self, timedelta(days=2), self.invitee | self.invite2)
        self._informer(event, self.invite2)
        vue = event.with_user(self.collegue)
        self.assertIn("No refusal on file", vue.bf_recording_banner)
        self.assertIn(self.invitee.name, vue.bf_recording_banner, "qui n'a pas été informé est nommé")
        self.assertNotIn("Do not record", vue.bf_recording_banner)
        consentement_avis(self, self.invite2, "refused", bf_recording_refusal_choice="manual_report")
        vue.invalidate_recordset()
        self.assertIn("Do not record", vue.bf_recording_banner)
        self.assertIn(self.invite2.name, vue.bf_recording_banner)
        self.assertIn("Meeting report written by hand", vue.bf_recording_banner)
        interne = rencontre_avis(self, timedelta(days=2), self.collegue.partner_id)
        self.assertFalse(interne.with_user(self.collegue).bf_recording_banner)

    def test_le_bandeau_d_une_rencontre_privee_ne_nomme_personne(self):
        event = rencontre_avis(self, timedelta(days=2), self.invitee, privacy="private")
        consentement_avis(self, self.invitee, "refused")
        vue = event.with_user(self.collegue)
        self.assertTrue(vue.bf_recording_blocked)
        self.assertFalse(vue.bf_recording_banner)
        self.assertFalse(vue.bf_recording_refusal_details)
        self.assertIn(self.invitee.name, event.with_user(self.organisateur).bf_recording_banner)

    def test_le_rappel_part_une_fois_a_l_organisateur_seul(self):
        event = rencontre_avis(self, timedelta(minutes=30), self.invitee | self.invite2)
        sans_refus = rencontre_avis(self, timedelta(minutes=40), self.invite2)
        plus_tard = rencontre_avis(self, timedelta(hours=5), self.invitee)
        consentement_avis(self, self.invitee, "refused")
        reperes = self._reperes()
        cron = self.Event.with_context(mail_defer_seconds=0)
        cron._cron_bf_recording_organizer_reminder()
        self.assertTrue(event.bf_recording_reminder_sent_at)
        self.assertFalse(sans_refus.bf_recording_reminder_sent_at)
        self.assertFalse(plus_tard.bf_recording_reminder_sent_at)
        destinataires, courriels = self._vers(reperes)
        self.assertEqual(destinataires, self.organisateur.partner_id)
        self.assertFalse(any(c.email_to for c in courriels))
        rappels = self._depuis(reperes, "mail.message").filtered(
            lambda m: m.model == "calendar.event" and m.res_id == event.id)
        self.assertEqual(len(rappels), 1)
        self.assertIn(self.invitee.name, rappels.body)
        cron._cron_bf_recording_organizer_reminder()
        self.assertEqual(len(self._depuis(reperes, "mail.message").filtered(
            lambda m: m.model == "calendar.event")), 1, "un seul rappel par rencontre")

    def test_aucun_rappel_en_mode_herite(self):
        mode_avis(self, False)
        event = rencontre_avis(self, timedelta(minutes=30), self.invitee)
        consentement_avis(self, self.invitee, "refused")
        reperes = self._reperes()
        self.Event.with_context(mail_defer_seconds=0)._cron_bf_recording_organizer_reminder()
        self.assertFalse(event.bf_recording_reminder_sent_at)
        self._rien_n_est_parti(reperes, "le rappel en mode hérité")

    # --- Le refus de vive voix --------------------------------------------
    def _assistant(self, event, partenaire, usager=None, **valeurs):
        return self.env["bf.recording.verbal.refusal"].with_user(
            usager or self.collegue).with_context(mail_defer_seconds=0).create(
            dict({"event_id": event.id, "partner_id": partenaire.id}, **valeurs))

    def test_le_refus_de_vive_voix_se_consigne_avec_son_choix(self):
        event = rencontre_avis(
            self, -timedelta(minutes=5), self.invitee | self.collegue.partner_id)
        accord = consentement_avis(
            self, self.invitee, "granted", quand=fields.Datetime.now() - timedelta(days=20))
        self._assistant(event, self.invitee, choice="manual_report",
                        note="zz dit en ouverture").action_confirm()
        refus = consentements_de(self, self.invitee) - accord
        self.assertEqual(len(refus), 1)
        self.assertEqual(refus.status, "refused")
        self.assertEqual(refus.collection_method, "verbal")
        self.assertEqual(refus.bf_recording_refusal_choice, "manual_report")
        self.assertEqual(refus.bf_recording_event_id, event)
        self.assertEqual(refus.notice_version_id, self.version)
        self.assertEqual(refus.evidence_ids.evidence_type, "verbal_note")
        self.assertEqual(refus.evidence_ids.consent_action, "refuse")
        self.assertEqual(refus.evidence_ids.collected_by_user_id, self.collegue)
        self.assertIn("zz dit en ouverture", refus.evidence_ids.note)
        self.assertEqual(accord.status, "withdrawn", "l'accord en vigueur est retiré")
        self.assertTrue(accord.withdrawn_at)
        etat = event._bf_recording_block_state()
        self.assertTrue(etat["blocked"])
        self.assertEqual(etat["refusals"][0]["choice"], "manual_report")

    def test_le_refus_de_vive_voix_ne_vaut_que_pour_un_invite_externe(self):
        event = rencontre_avis(
            self, timedelta(days=1), self.invitee | self.collegue.partner_id)
        for partenaire in (self.invite2, self.collegue.partner_id):
            with self.assertRaises(UserError):
                self._assistant(event, partenaire).action_confirm()
            self.assertFalse(consentements_de(self, partenaire))

    def test_le_refus_de_vive_voix_exige_le_droit_d_ecrire_sur_la_rencontre(self):
        event = rencontre_avis(self, timedelta(days=1), self.invitee, privacy="private")
        with self.assertRaises(AccessError):
            self._assistant(event, self.invitee).action_confirm()
        self.assertFalse(consentements_de(self, self.invitee))


@tagged("post_install", "-at_install", "bf_calendar_privacy", "avis")
class TestDeuxLanguesAvis(Sortants, TransactionCase):
    """Le module se lit en anglais ET en français.

    Les autres essais de ce fichier lisent en `en_US` : ils ne prouvent que la
    source anglaise, et un `fr_CA.po` vide ou non lu les laisserait tous
    passer. Ici, le français que la montée a laissé en base est effacé, le
    catalogue LIVRÉ est rechargé, puis chaque texte est lu dans les deux
    langues : libellé, choix, vue, message d'erreur, et surtout ce que voit
    une personne invitée (le lien du bloc d'invitation).
    """

    CHAMPS = ("bf_recording_blocked", "bf_recording_consent_mode",
              "bf_recording_refusal_choice", "bf_recording_informed_at",
              "bf_recording_meeting_refusal_at", "bf_recording_informed_channel")

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        monter_decor_avis(cls)
        cls.env["res.lang"]._activate_lang("en_US")
        cr = cls.env.cr
        cr.execute(
            "UPDATE ir_model_fields SET field_description = field_description - 'fr_CA',"
            " help = help - 'fr_CA' WHERE name = ANY(%s)", [list(cls.CHAMPS)])
        cr.execute(
            "UPDATE ir_model_fields_selection s SET name = s.name - 'fr_CA'"
            " FROM ir_model_fields f WHERE f.id = s.field_id AND f.name = ANY(%s)",
            [list(cls.CHAMPS)])
        cls.vue = cls.env.ref("bf_calendar_privacy.view_calendar_event_form_recording")
        cr.execute("UPDATE ir_ui_view SET arch_db = arch_db - 'fr_CA' WHERE id = %s", [cls.vue.id])
        cls.groupe = cls.env.ref("bf_calendar_privacy.group_recording_guard")
        cr.execute("UPDATE res_groups SET name = name - 'fr_CA' WHERE id = %s", [cls.groupe.id])
        cls.env.invalidate_all()
        cls.env["ir.module.module"]._load_module_terms(
            ["bf_calendar_privacy"], ["fr_CA"], overwrite=True)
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
            self._libelle("calendar.event", "bf_recording_blocked", "en_US"), "Recording blocked")
        self.assertEqual(
            self._libelle("calendar.event", "bf_recording_blocked", "fr_CA"), "Enregistrement bloqué")

    def test_termes_de_la_ronde_2(self):
        for champ, anglais, francais in (
                ("bf_recording_meeting_refusal_at", "Recording refused for this meeting on",
                 "Enregistrement refusé pour cette rencontre le"),
                ("bf_recording_informed_channel", "Informed of the recording by",
                 "Information sur l'enregistrement donnée par")):
            self.assertEqual(self._libelle("calendar.attendee", champ, "en_US"), anglais)
            self.assertEqual(self._libelle("calendar.attendee", champ, "fr_CA"), francais)
        self.assertEqual(
            self._choix("calendar.attendee", "bf_recording_informed_channel",
                        "booking_page", "fr_CA"), "Page de réservation")
        self.assertEqual(self.groupe.with_context(lang="en_US").name,
                         "Recording guard (meeting processor)")
        self.assertEqual(self.groupe.with_context(lang="fr_CA").name,
                         "Garde de l'enregistrement (processeur de rencontres)")

    def test_choix(self):
        self.assertEqual(
            self._choix("res.company", "bf_recording_consent_mode", "notice", "en_US"),
            "Notice in the invitation and refusal link")
        self.assertEqual(
            self._choix("res.company", "bf_recording_consent_mode", "notice", "fr_CA"),
            "Avis dans l'invitation et lien de refus")
        self.assertEqual(
            self._choix("privacy.consent", "bf_recording_refusal_choice", "manual_report", "en_US"),
            "Meeting report written by hand")
        self.assertEqual(
            self._choix("privacy.consent", "bf_recording_refusal_choice", "manual_report", "fr_CA"),
            "Compte rendu rédigé à la main")

    def test_vue_de_la_rencontre(self):
        self.assertIn("Record a verbal refusal", self.vue.with_context(lang="en_US").arch_db)
        fr = self.vue.with_context(lang="fr_CA").arch_db
        self.assertIn("Consigner un refus de vive voix", fr)
        self.assertNotIn("Record a verbal refusal", fr)

    def test_message_d_erreur(self):
        portail = new_test_user(
            self.env, "zz-portail-langues-avis", groups="base.group_portal",
            email="zz-portail-langues-avis@example.invalid")
        for lang, attendu in (
                ("en_US", "Only internal users may ask whether a recording is blocked."),
                ("fr_CA", "Seul le personnel interne peut demander si un enregistrement est bloqué.")):
            with self.assertRaises(AccessError) as erreur:
                self.env["calendar.event"].with_user(portail).with_context(
                    lang=lang).bf_recording_block_lookup(event_id=1)
            self.assertEqual(erreur.exception.args[0], attendu)

    def test_le_lien_de_l_invitation_suit_la_langue_de_chaque_personne(self):
        mode_avis(self)
        event = rencontre_avis(self, timedelta(days=3), self.invitee | self.invite2)
        fr = str(event._bf_recording_notice_slot(partner=self.invitee))
        en = str(event._bf_recording_notice_slot(partner=self.invite2))
        self.assertIn("ou en lire les conditions</a>", fr)
        self.assertNotIn("read the conditions", fr)
        self.assertIn(">Refuse the recording, or read the conditions</a>", en)
        self.assertNotIn("lire les conditions", en)
        # Ce que l'organisateur voit en rédigeant, dans SA langue.
        self.assertIn("Each guest receives here a personal link to refuse the recording.",
                      str(event.with_context(lang="en_US")._bf_recording_notice_slot()))
        self.assertIn("Chaque personne invitée reçoit ici un lien personnel",
                      str(event.with_context(lang="fr_CA")._bf_recording_notice_slot()))
