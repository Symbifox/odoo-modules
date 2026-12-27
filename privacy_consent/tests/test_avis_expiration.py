"""L'avis d'expiration se donne UNE fois par échéance.

Avant cette version, la tâche « Consentement expirant », marquée faite, revenait chaque matin
(le travail planifié ne regardait que les tâches OUVERTES), même pour un consentement déjà
renouvelé, et elle pouvait naître en retard.
Mais un renouvellement qui n'aboutit pas ne doit PAS faire taire l'avis, et
une tâche « À faire » posée à la main ne vaut pas avis.
"""
import importlib.util
import os
from datetime import datetime, timedelta

from freezegun import freeze_time

from odoo import fields
from odoo.tests import TransactionCase, tagged

from .test_refusal_closes_link import RefusalFixture

NOTE = "Consentement expirant le "


@tagged("post_install", "-at_install", "privacy_consent")
class TestAvisExpiration(TransactionCase, RefusalFixture):

    def setUp(self):
        super().setUp()
        self._build_fixture()
        self.todo = self.env.ref("mail.mail_activity_data_todo")
        # Une autrice qui peut ouvrir ses fiches, au fuseau UTC : l'avis va à l'auteur
        # s'il le peut, sinon au responsable de la base, dont le fuseau n'est pas celui de
        # l'essai. Sans elle, les échéances comparées ici dépendraient de l'heure de la passe.
        self.autrice = self.env["res.users"].with_context(no_reset_password=True).create({
            "name": "Autrice essai", "login": "autrice-essai@example.invalid", "tz": "UTC",
            "groups_id": [(4, self.env.ref("privacy_consent.group_privacy_user").id)]})
        self.consent = self._accorde(jours=20)

    def _accorde(self, jours):
        return self.Consent.browse(self.Consent.with_user(self.autrice).sudo().create({
            "subject_partner_id": self.partner.id, "purpose_id": self.purpose.id,
            "notice_id": self.notice.id, "status": "granted",
            "granted_at": fields.Datetime.now() - timedelta(days=300),
            "expires_at": fields.Datetime.now() + timedelta(days=jours),
        }).id)

    def _taches(self, consent):
        return self.env["mail.activity"].search([
            ("res_model", "=", "privacy.consent"), ("res_id", "=", consent.id),
            ("activity_type_id", "=", self.todo.id)])

    def _passer(self):
        self.Consent.cron_check_expiring_consents()
        self.env.flush_all()

    def test_une_tache_faite_ne_revient_pas(self):
        self._passer()
        taches = self._taches(self.consent)
        self.assertEqual(len(taches), 1, "le premier passage avertit")
        taches.action_feedback(feedback="vu")
        self._passer()
        self._passer()
        self.assertFalse(self._taches(self.consent), "la tâche faite est revenue")

    def test_une_tache_ouverte_n_est_pas_doublee(self):
        self._passer()
        self._passer()
        self.assertEqual(len(self._taches(self.consent)), 1)

    def test_un_renouvellement_accorde_fait_taire_l_avis(self):
        self.consent.action_renew()
        self.consent.renewed_to_id.status = "granted"
        self._passer()
        self.assertFalse(self._taches(self.consent))

    def test_un_renouvellement_accorde_puis_archive_n_eteint_pas_l_avis(self):
        self.consent.action_renew()
        self.consent.renewed_to_id.write({"status": "granted", "active": False})
        self._passer()
        self.assertEqual(len(self._taches(self.consent)), 1)

    def test_un_renouvellement_qui_n_aboutit_pas_avertit_une_fois(self):
        self.consent.action_renew()
        for statut in ("draft", "refused"):
            self.consent.renewed_to_id.status = statut
            self._passer()
            self.assertEqual(len(self._taches(self.consent)), 1, statut)
        self._taches(self.consent).action_feedback(feedback="vu")
        self._passer()
        self.assertFalse(self._taches(self.consent), "renouvelé non accordé : une fois, pas chaque jour")

    def test_une_tache_a_la_main_ne_vaut_pas_avis(self):
        self.consent.activity_schedule("mail.mail_activity_data_todo", summary="Appeler le client")
        self._passer()
        self.assertEqual(len(self._taches(self.consent)), 1, "pas de doublon tant qu'elle est ouverte")
        self.assertFalse(self.consent.expiry_warning_for, "une tâche à la main ne vaut pas avis")
        self._taches(self.consent).action_feedback(feedback="appelé")
        self._passer()
        tache = self._taches(self.consent)
        self.assertEqual(len(tache), 1)
        self.assertIn(NOTE, tache.note)

    def test_echeance_deplacee_sous_une_tache_ouverte_est_annoncee(self):
        self._passer()
        self.consent.sudo().expires_at = fields.Datetime.now() + timedelta(days=25)
        self._passer()
        self.assertEqual(len(self._taches(self.consent)), 1)
        self._taches(self.consent).action_feedback(feedback="vu (ancienne date)")
        self._passer()
        tache = self._taches(self.consent)
        self.assertEqual(len(tache), 1, "la nouvelle échéance n'a jamais été annoncée")
        self.assertIn(self.consent.expires_at.strftime("%Y-%m-%d"), tache.note)

    def test_une_nouvelle_echeance_avertit_de_nouveau(self):
        self._passer()
        self._taches(self.consent).action_feedback(feedback="vu")
        self.consent.sudo().expires_at = fields.Datetime.now() + timedelta(days=25)
        self._passer()
        self.assertEqual(len(self._taches(self.consent)), 1)

    def test_l_echeance_ne_nait_jamais_en_retard(self):
        proche = self._accorde(jours=3)
        self._passer()
        tache = self._taches(proche)
        self.assertEqual(len(tache), 1)
        self.assertEqual(tache.date_deadline, fields.Date.context_today(proche))
        self.assertEqual(self._taches(self.consent).date_deadline,
                         self.consent.expires_at.date() - timedelta(days=7))

    def test_l_echeance_suit_le_jour_de_la_personne(self):
        # Passage à 14 h 10 UTC le 14 décembre, déjà le 15 à Auckland.
        self.env.user.tz = "UTC"  # l'usager du travail planifié : jour UTC
        kiwi = self.env["res.users"].create({
            "name": "Personne à Auckland", "login": "kiwi-essai@example.invalid",
            "tz": "Pacific/Auckland",
            # Quelqu'un qui peut ouvrir le consentement : sinon l'avis va au responsable.
            "groups_id": [(4, self.env.ref("privacy_consent.group_privacy_user").id)]})
        with freeze_time("2026-12-14 14:10:00"):
            proche = self.Consent.with_user(kiwi).sudo().create({
                "subject_partner_id": self.partner.id, "purpose_id": self.purpose.id,
                "notice_id": self.notice.id, "status": "granted",
                "granted_at": datetime(2026, 2, 1, 6, 52),
                "expires_at": datetime(2026, 12, 17, 5, 0)})
            self.assertEqual(proche.create_uid, kiwi)
            self._passer()
            tache = self._taches(proche)
            self.assertEqual(tache.user_id, kiwi)
            self.assertEqual(tache.date_deadline, fields.Date.to_date("2026-12-15"))

    def test_hors_fenetre_rien(self):
        loin = self._accorde(jours=60)
        self._passer()
        self.assertFalse(self._taches(loin))
        self.assertFalse(loin.expiry_warning_for)

    def test_la_reprise_ne_retient_que_la_tache_du_travail_planifie(self):
        chemin = os.path.join(os.path.dirname(__file__), "..", "migrations", "18.0.6.2.0", "post-migrate.py")
        spec = importlib.util.spec_from_file_location("reprise_avis_expiration", chemin)
        reprise = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(reprise)
        a_la_main = self._accorde(jours=180)
        a_la_main.activity_schedule("mail.mail_activity_data_todo", summary="Appeler le client")
        notre = self._accorde(jours=10)
        notre.activity_schedule("mail.mail_activity_data_todo",
                                note=f"{NOTE}{notre.expires_at.strftime('%Y-%m-%d')}")
        perimee = self._accorde(jours=12)
        perimee.activity_schedule("mail.mail_activity_data_todo", note=f"{NOTE}2020-01-01")
        # La tâche du travail planifié déjà marquée faite avant la montée.
        faite = self._accorde(jours=8)
        faite.activity_schedule("mail.mail_activity_data_todo",
                                note=f"{NOTE}{faite.expires_at.strftime('%Y-%m-%d')}").action_feedback(feedback="vu")
        self.assertFalse(self._taches(faite))
        self.env.flush_all()
        reprise.migrate(self.env.cr, "18.0.6.1.1")
        reprise.migrate(self.env.cr, "18.0.6.1.1")  # rejouable
        self.env.invalidate_all()
        self.assertEqual(notre.expiry_warning_for, notre.expires_at)
        self.assertFalse(a_la_main.expiry_warning_for, "une tâche à la main ne vaut pas avis")
        self.assertFalse(perimee.expiry_warning_for, "une tâche pour une autre date ne vaut pas avis")
        self.assertEqual(faite.expiry_warning_for, faite.expires_at, "une tâche faite vaut avis donné")
