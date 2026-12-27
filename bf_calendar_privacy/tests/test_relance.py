"""La relance de deux jours : à qui elle écrit, et surtout à qui elle n'écrit pas."""

from datetime import timedelta
from unittest.mock import patch

from odoo import fields
from odoo.tests.common import TransactionCase, new_test_user, tagged

from .common import consentement, monter_decor, rencontre

PARAM = "bf_calendar_privacy.consent_auto_request"


@tagged("post_install", "-at_install", "bf_calendar_privacy")
class TestRelance(TransactionCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        monter_decor(cls)
        cls.env["ir.config_parameter"].sudo().set_param(PARAM, "1")

    def _relancer(self, echec=False):
        """Jouer le cron en captant les envois : rend la liste des destinataires."""
        envoyes = []
        Consent = type(self.env["privacy.consent"])

        def faux_envoi(consent):
            if echec:
                raise RuntimeError("échec d'envoi simulé")
            envoyes.append(consent.subject_partner_id)

        with patch.object(Consent, "_send_consent_request_email", faux_envoi):
            n = self.env["calendar.event"]._cron_bf_recording_consent_requests()
        self.assertEqual(n, len(envoyes))
        return envoyes

    def _demandes(self, partenaire):
        return self.env["privacy.consent"].sudo().search([
            ("subject_partner_id", "=", partenaire.id),
            ("purpose_id.code", "=", "recording"),
        ])

    # ------------------------------------------------------------------
    def test_relance_part_a_l_invite_externe_qui_n_a_rien_repondu(self):
        rencontre(self, timedelta(days=1), self.invitee | self.collegue.partner_id)
        envoyes = self._relancer()
        self.assertEqual(envoyes, [self.invitee], "L'invitée, pas le collègue ni l'organisateur.")
        demande = self._demandes(self.invitee)
        self.assertEqual(len(demande), 1)
        self.assertEqual(demande.status, "pending")
        self.assertEqual(demande.collection_method, "email")
        self.assertEqual(demande.notice_id, self.notice)
        self.assertFalse(self._demandes(self.collegue.partner_id))

    def test_interrupteur_ferme_rien_ne_part(self):
        self.env["ir.config_parameter"].sudo().set_param(PARAM, "0")
        rencontre(self, timedelta(days=1), self.invitee)
        self.assertEqual(self._relancer(), [])
        self.assertFalse(self._demandes(self.invitee))

    def test_trop_loin_rien_ne_part(self):
        rencontre(self, timedelta(days=3, hours=12), self.invitee)
        self.assertEqual(self._relancer(), [])

    def test_rencontre_passee_rien_ne_part(self):
        rencontre(self, -timedelta(hours=2), self.invitee)
        self.assertEqual(self._relancer(), [])

    def test_invite_qui_a_decline_n_est_pas_relance(self):
        event = rencontre(self, timedelta(days=1), self.invitee)
        event.attendee_ids.filtered(lambda a: a.partner_id == self.invitee).state = "declined"
        self.assertEqual(self._relancer(), [])

    def test_rencontre_annulee_rien_ne_part(self):
        event = rencontre(self, timedelta(days=1), self.invitee)
        if "bf_event_status" not in event._fields:
            self.skipTest("bf_event_status absent")
        event.bf_event_status = "cancelled"
        self.assertEqual(self._relancer(), [])

    def test_invitation_recue_rien_ne_part(self):
        event = rencontre(self, timedelta(days=1), self.invitee)
        if "x_imip_uid" not in event._fields:
            self.skipTest("x_imip_uid absent (bf_email_management non installé)")
        event.x_imip_uid = "essai-archive@exemple.org"
        self.assertEqual(self._relancer(), [])

    def test_on_ne_redemande_pas_a_qui_a_repondu_ou_attend(self):
        rencontre(self, timedelta(days=1), self.invitee | self.invite2)
        consentement(self, self.invitee, "refused", refused_at=fields.Datetime.now())
        consentement(self, self.invite2, "pending")
        self.assertEqual(self._relancer(), [])

    def test_accord_valide_suffit_accord_echu_relance(self):
        rencontre(self, timedelta(days=1), self.invitee | self.invite2)
        consentement(self, self.invitee, "granted")
        consentement(self, self.invite2, "granted",
                     expires_at=fields.Datetime.now() - timedelta(days=1))
        self.assertEqual(self._relancer(), [self.invite2])

    def test_un_accord_qui_a_pris_fin_ne_ressuscite_pas_un_vieux_refus(self):
        """Refus ancien, puis accord, puis fin de l'accord.
        La réponse qui compte est la plus récente : on redemande."""
        rencontre(self, timedelta(days=1), self.invitee | self.invite2)
        consentement(self, self.invitee, "refused", refused_at=fields.Datetime.now())
        consentement(self, self.invitee, "expired")
        consentement(self, self.invite2, "refused", refused_at=fields.Datetime.now())
        consentement(self, self.invite2, "granted",
                     expires_at=fields.Datetime.now() - timedelta(days=1))
        self.assertEqual(sorted(self._relancer(), key=lambda p: p.id),
                         sorted(self.invitee | self.invite2, key=lambda p: p.id))

    def test_rencontre_importee_par_une_synchro_rien_ne_part(self):
        """Sans ORGANIZER lu (avant la 2.33 de la
        synchro, ou .ics muet), une invitation d'un client acceptée dans
        l'agenda ressemble à la nôtre."""
        if "x_sync_source" not in self.env["calendar.event"]._fields:
            self.skipTest("calendar_nextcloud_sync absent")
        rencontre(self, timedelta(days=1), self.invitee, x_sync_source="nextcloud")
        rencontre(self, timedelta(days=1), self.invite2, x_sync_source="google")
        self.assertFalse(self._relancer())

    def test_rencontre_synchronisee_dont_l_organisateur_lu_est_le_notre(self):
        """La synchro a lu l'ORGANIZER, et c'est l'organisateur interne
        (adresse de sa fiche, ou son login) : la rencontre redevient la nôtre."""
        if "x_sync_organizer" not in self.env["calendar.event"]._fields:
            self.skipTest("calendar_nextcloud_sync absent")
        rencontre(self, timedelta(days=1), self.invitee, x_sync_source="nextcloud",
                  x_sync_organizer="orgaarchive@example.com")
        rencontre(self, timedelta(days=1), self.invite2, x_sync_source="google",
                  x_sync_organizer="essai_orga_archive")
        self.assertEqual(sorted(self._relancer(), key=lambda p: p.id),
                         sorted(self.invitee | self.invite2, key=lambda p: p.id))

    def test_rencontre_synchronisee_organisee_par_un_autre_rien_ne_part(self):
        """L'adresse lue n'est pas celle de `user_id` (l'importeur, un collègue,
        un client) : rien ne prouve que `user_id` organise."""
        if "x_sync_organizer" not in self.env["calendar.event"]._fields:
            self.skipTest("calendar_nextcloud_sync absent")
        rencontre(self, timedelta(days=1), self.invitee, x_sync_source="nextcloud",
                  x_sync_organizer="colleguearchive@example.com")
        rencontre(self, timedelta(days=1), self.invite2, x_sync_source="nextcloud",
                  x_sync_organizer="client@ailleurs.example")
        self.assertFalse(self._relancer())

    def test_invitation_acceptee_dans_un_client_d_agenda_rien_ne_part(self):
        """`bf_dav_server` pose l'organisateur externe dans
        `x_imip_organizer` sans `x_imip_uid`, et le détenteur en `user_id`."""
        event = rencontre(self, timedelta(days=1), self.invitee)
        if "x_imip_organizer" not in event._fields:
            self.skipTest("x_imip_organizer absent (bf_email_management non installé)")
        event.x_imip_organizer = "client@ailleurs.example"
        self.assertEqual(self._relancer(), [])

    def test_serie_acceptee_dans_un_client_d_agenda_rien_ne_part(self):
        """Le marqueur posé à la création d'une
        série doit tenir sur ses occurrences, y compris celle de dans un jour."""
        if "x_imip_organizer" not in self.env["calendar.event"]._fields:
            self.skipTest("x_imip_organizer absent (bf_email_management non installé)")
        rencontre(self, timedelta(days=1) - timedelta(weeks=1), self.invitee,
                  x_imip_organizer="client@ailleurs.example", recurrency=True,
                  rrule_type="daily", interval=7, count=3)
        self.assertEqual(self._relancer(), [])

    def test_organisateur_odoobot_ou_absent_rien_ne_part(self):
        rencontre(self, timedelta(days=1), self.invitee,
                  user_id=self.env.ref("base.user_root").id)
        rencontre(self, timedelta(days=1), self.invite2, user_id=False)
        self.assertFalse(self._relancer())

    def test_organisateur_portail_ou_archive_rien_ne_part(self):
        portail = new_test_user(self.env, login="essai_portail_archive",
                                groups="base.group_portal")
        parti = new_test_user(self.env, login="essai_parti_archive",
                              groups="base.group_user")
        parti.active = False
        rencontre(self, timedelta(days=1), self.invitee, user_id=portail.id)
        rencontre(self, timedelta(days=1), self.invite2, user_id=parti.id)
        self.assertFalse(self._relancer())

    def test_le_jour_d_odoobot_est_celui_de_la_societe(self):
        """Une rencontre importée par une synchro a OdooBot pour organisateur :
        la fenêtre se compte au fuseau de la société, jamais au sien."""
        event = rencontre(self, timedelta(days=1), self.invitee,
                          user_id=self.env.ref("base.user_root").id)
        self.env.ref("base.user_root").tz = "UTC"
        self.env.company.partner_id.tz = "Pacific/Auckland"
        # 2026-12-16 20:00 UTC = 17 décembre à Auckland, 16 en UTC.
        instant = fields.Datetime.to_datetime("2026-12-16 20:00:00")
        self.assertEqual(str(event._bf_jour_local(instant)), "2026-12-17")

    def test_une_seule_demande_pour_deux_rencontres(self):
        rencontre(self, timedelta(days=1), self.invitee)
        rencontre(self, timedelta(days=1, hours=3), self.invitee)
        self.assertEqual(self._relancer(), [self.invitee])
        self.assertEqual(len(self._demandes(self.invitee)), 1)
        # Le lendemain, la demande en attente écarte la personne.
        self.assertEqual(self._relancer(), [])

    def test_preferences_de_contact_respectees(self):
        rencontre(self, timedelta(days=1), self.invitee | self.invite2)
        self.env["privacy.contact.preference"].sudo().create({
            "partner_id": self.invitee.id, "do_not_contact": True,
        })
        self.env["mail.blacklist"].sudo()._add(self.invite2.email)
        self.assertEqual(self._relancer(), [])

    def test_un_envoi_qui_leve_ne_laisse_pas_de_demande(self):
        rencontre(self, timedelta(days=1), self.invitee)
        self._relancer(echec=True)
        self.assertFalse(self._demandes(self.invitee),
                         "Sans demande gardée, le passage suivant réessaie.")
        self.assertEqual(self._relancer(), [self.invitee])

    def test_le_vrai_envoi_part_et_le_dit_au_chatter(self):
        """Sans capter la méthode : le courriel de demande de privacy_consent
        est rendu et noté au chatter du consentement."""
        rencontre(self, timedelta(days=1), self.invitee)
        n = self.env["calendar.event"]._cron_bf_recording_consent_requests()
        self.assertEqual(n, 1)
        demande = self._demandes(self.invitee)
        self.assertEqual(demande.status, "pending")
        notes = " ".join(demande.message_ids.mapped("body"))
        self.assertIn(self.invitee.email, notes)
        self.assertNotIn("NON envoy", notes, "Un échec d'envoi contient aussi l'adresse.")
