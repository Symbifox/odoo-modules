"""Le travail planifié RDV-001 lit l'évaluation avant d'anonymiser.

RDV-001 (pont `bf_appointment`) anonymise les réservations échues. C'est le seul travail
planifié de la maison qui anonymise, et il est en service. Ces essais tiennent ce que la
garde lui fait faire sans évaluation valide : il n'anonymise rien, ne lève pas, et réclame
l'évaluation au responsable UNE fois, à l'approche de la première échéance.

⚠ Ces essais vivent ici, et non dans `bf_appointment`, parce que le train « destruction »
ne tient dans ce pont que `models/privacy_appointment.py`. Ils se sautent d'eux-mêmes quand
le pont n'est pas installé.
"""
import datetime

import pytz
from freezegun import freeze_time

from odoo import Command, fields
from odoo.tests import tagged

from .test_destruction_preuve import SocleDestruction, evaluation_valide

MODELE = "resource.booking"
JOURNAL_PONT = "odoo.addons.bf_appointment.models.privacy_appointment"
TROIS_ANS = 3 * 365


@tagged("post_install", "-at_install", "privacy_consent", "loi25_destruction")
class TestRdv001LitLEvaluation(SocleDestruction):

    def setUp(self):
        super().setUp()
        if MODELE not in self.env or not hasattr(
                self.env[MODELE], "_cron_bf_privacy_anonymize"):
            self.skipTest("le pont vie privée de la prise de rendez-vous n'est pas installé")
        self.env = self.env(context=dict(self.env.context, tz="UTC"))
        self.Booking = self.env[MODELE]
        self.regle = self.env.ref("bf_appointment.retention_appointment_booking")
        # L'essai ne suppose ni la durée, ni l'état, ni la société de la règle en base.
        self.regle.write({"active": True, "active_retention_years": 3,
                          "semi_active_retention_years": 0,
                          "company_id": self.env.company.id})
        self.assertEqual(self.regle.total_retention_days, TROIS_ANS)
        # Aucune évaluation déjà en base ne doit couvrir les réservations.
        if "applies_to_model" in self.Assessment._fields:
            self.Assessment.sudo().search([("applies_to_model", "=", MODELE)]).write(
                {"applies_to_model": False})
        # L'avertissement du jour n'a pas encore été écrit (un par jour).
        self.env["ir.config_parameter"].sudo().set_param(
            "bf_appointment.rdv001_stopped_logged_on", False)
        # Aucune réservation de la base ne doit approcher de l'échéance : elle ferait
        # réclamer l'évaluation à la place de celle de l'essai. Le domaine est écrit ici,
        # sans rien devoir au code mesuré.
        horizon = fields.Datetime.now() - datetime.timedelta(days=TROIS_ANS - 60)
        self.assertFalse(
            self.Booking.sudo().with_context(active_test=False).search_count([
                ("bf_privacy_anonymized_at", "=", False),
                "|", ("stop", "<=", horizon),
                "&", ("stop", "=", False), ("create_date", "<=", horizon)]),
            "la base porte déjà des réservations proches de l'échéance")

        presences = [Command.create({
            "name": "j%s" % jour, "dayofweek": str(jour), "hour_from": 0.0,
            "hour_to": 24.0, "day_period": "morning"}) for jour in range(7)]
        calendrier = self.env["resource.calendar"].create({
            "name": "24/7 essai loi25d", "attendance_ids": presences, "tz": "UTC"})
        ressource = self.env["resource.resource"].create({
            "name": "Salle loi25d", "calendar_id": calendrier.id,
            "resource_type": "material", "tz": "UTC"})
        combinaison = self.env["resource.booking.combination"].create({
            "resource_ids": [Command.set([ressource.id])]})
        self.type_rdv = self.env["resource.booking.type"].create({
            "name": "Type loi25d", "duration": 1.0, "slot_duration": 1.0,
            "modifications_deadline": 0.0, "combination_assignment": "sorted",
            "resource_calendar_id": calendrier.id, "is_public": True,
            "combination_rel_ids": [
                Command.create({"sequence": 0, "combination_id": combinaison.id})]})
        self.demandeur = self.env["res.partner"].create({
            "name": "Demandeuse loi25d", "email": "demandeuse-loi25d@example.invalid"})

    # -- outils ---------------------------------------------------------------

    def _reservation(self, age_en_jours):
        debut = fields.Datetime.context_timestamp(
            self.type_rdv, fields.Datetime.now()) + datetime.timedelta(hours=1)
        creneau = self.type_rdv._bf_candidate_slots(
            debut, debut + datetime.timedelta(days=10), limit=1)[0]
        reservation = self.type_rdv._bf_create_booking(
            creneau.astimezone(pytz.utc).replace(tzinfo=None), partners=self.demandeur)
        fin = fields.Datetime.now() - datetime.timedelta(days=age_en_jours)
        debut = fin - datetime.timedelta(hours=1)
        self.env.flush_all()
        self.env.cr.execute(
            "UPDATE resource_booking SET start=%s, stop=%s WHERE id=%s",
            (debut, fin, reservation.id))
        if reservation.meeting_id:
            self.env.cr.execute(
                "UPDATE calendar_event SET start=%s, stop=%s WHERE id=%s",
                (debut, fin, reservation.meeting_id.id))
        self.env.invalidate_all()
        return reservation

    def _evaluations(self):
        if "applies_to_model" not in self.Assessment._fields:
            return self.Assessment.browse()
        return self.Assessment.search([("applies_to_model", "=", MODELE)])

    def _intacte(self, reservation):
        reservation.invalidate_recordset()
        self.assertFalse(reservation.bf_privacy_anonymized_at,
                         "la réservation est anonymisée sans évaluation valide")
        self.assertEqual(reservation.partner_ids, self.demandeur)
        self.assertFalse(self.Register.search([
            ("res_model", "=", MODELE), ("res_id", "=", reservation.id)]))

    # -- sans évaluation ------------------------------------------------------

    def test_sans_evaluation_rien_n_est_anonymise_et_le_travail_ne_leve_pas(self):
        echue = self._reservation(TROIS_ANS + 1)
        with self.assertLogs(JOURNAL_PONT, level="WARNING") as journal:
            self.assertEqual(self.Booking._cron_bf_privacy_anonymize(), 0)
        self._intacte(echue)
        self.assertTrue(any("n'anonymise rien" in ligne for ligne in journal.output))
        evaluation = self._evaluations()
        self.assertEqual(len(evaluation), 1, "l'évaluation à écrire n'est pas ouverte")
        self.assertEqual(evaluation.state, "draft")
        self.assertEqual(evaluation.retention_calendar_id, self.regle)
        self.assertEqual(evaluation.company_id, self.regle.company_id)
        tache = self._taches(evaluation)
        self.assertEqual(len(tache), 1)
        self.assertEqual(tache.user_id, self.responsable)

    def test_la_demande_ne_revient_pas_a_chaque_passage(self):
        echue = self._reservation(TROIS_ANS + 1)
        self.Booking._cron_bf_privacy_anonymize()
        evaluation = self._evaluations()
        self._taches(evaluation).action_done()
        apres_le_premier = self._envois()
        for _passage in range(3):
            self.assertEqual(self.Booking._cron_bf_privacy_anonymize(), 0)
        self._intacte(echue)
        self.assertEqual(self._evaluations(), evaluation, "une évaluation par passage")
        self.assertFalse(self._taches(evaluation), "une tâche par passage")
        self.assertEqual(self._envois(), apres_le_premier,
                         "les passages suivants envoient encore quelque chose")

    # -- Dix passes, la tâche cochée, la règle sans société ------------

    def _avertissements(self, passes):
        """Le nombre d'avertissements « n'anonymise rien » écrits par `passes` passes."""
        with self.assertLogs(JOURNAL_PONT, level="DEBUG") as journal:
            # Une ligne témoin : `assertLogs` échoue sur un journal vide.
            __import__("logging").getLogger(JOURNAL_PONT).debug("témoin loi25d")
            for _passe in range(passes):
                self.assertEqual(self.Booking._cron_bf_privacy_anonymize(), 0)
        return len([ligne for ligne in journal.output if "n'anonymise rien" in ligne])

    def test_dix_passes_le_meme_jour_un_seul_avertissement(self):
        echue = self._reservation(TROIS_ANS + 1)
        self.assertEqual(self._avertissements(10), 1,
                         "le travail avertit à chaque passe, pas une fois par jour")
        self._intacte(echue)
        self.assertEqual(len(self._evaluations()), 1)
        self.assertEqual(len(self._taches(self._evaluations())), 1)
        with freeze_time(fields.Datetime.now() + datetime.timedelta(days=1)):
            self.assertEqual(self._avertissements(3), 1,
                             "le lendemain, le travail n'avertit plus (ou avertit trois fois)")

    def test_la_tache_cochee_sans_evaluation_revient_apres_trente_jours(self):
        echue = self._reservation(TROIS_ANS + 1)
        self.Booking._cron_bf_privacy_anonymize()
        evaluation = self._evaluations()
        self._taches(evaluation).action_done()
        self.assertFalse(self._taches(evaluation))
        with freeze_time(fields.Datetime.now() + datetime.timedelta(days=29)):
            self.Booking._cron_bf_privacy_anonymize()
            self.assertFalse(self._taches(evaluation), "relancée avant trente jours")
        with freeze_time(fields.Datetime.now() + datetime.timedelta(days=31)):
            self.assertEqual(self.Booking._cron_bf_privacy_anonymize(), 0)
            relance = self._taches(evaluation)
            self.assertEqual(len(relance), 1,
                             "la tâche cochée sans évaluation ne revient jamais")
            self.assertEqual(relance.user_id, self.responsable)
            self.assertEqual(self._evaluations(), evaluation)
        self._intacte(echue)

    def test_une_regle_sans_societe_ne_prend_pas_l_evaluation_d_une_autre_societe(self):
        echue = self._reservation(TROIS_ANS + 1)
        self.regle.company_id = False
        autre_societe = self.env["res.company"].create({"name": "Autre société RDV loi25d"})
        self.responsable.sudo().write({"company_ids": [(4, autre_societe.id)]})
        evaluation_valide(self.env, MODELE, self.responsable, societe=autre_societe)
        self.assertEqual(self.Booking._cron_bf_privacy_anonymize(), 0,
                         "l'évaluation d'une autre société vaut pour une règle sans société")
        self._intacte(echue)
        # Celle de la société courante vaut.
        evaluation_valide(self.env, MODELE, self.responsable, societe=self.env.company)
        self.assertGreaterEqual(self.Booking._cron_bf_privacy_anonymize(), 1)
        echue.invalidate_recordset()
        self.assertTrue(echue.bf_privacy_anonymized_at)

    def test_l_evaluation_est_reclamee_trente_jours_avant_la_premiere_echeance(self):
        lointaine = self._reservation(TROIS_ANS - 45)
        self.assertEqual(self.Booking._cron_bf_privacy_anonymize(), 0)
        self.assertFalse(self._evaluations(), "réclamée alors que rien n'approche")
        proche = self._reservation(TROIS_ANS - 20)
        self.assertEqual(self.Booking._cron_bf_privacy_anonymize(), 0)
        self.assertEqual(len(self._evaluations()), 1,
                         "pas réclamée à vingt jours de l'échéance")
        self._intacte(lointaine)
        self._intacte(proche)

    def test_sans_responsable_le_travail_ne_leve_pas_et_redemande_plus_tard(self):
        echue = self._reservation(TROIS_ANS + 1)
        self.responsable.active = False
        self.gestionnaire.active = False
        self.assertEqual(self.Booking._cron_bf_privacy_anonymize(), 0)
        self._intacte(echue)
        self.assertFalse(self._evaluations())
        self.gestionnaire.active = True
        self.assertEqual(self.Booking._cron_bf_privacy_anonymize(), 0)
        self.assertEqual(self._taches(self._evaluations()).user_id, self.gestionnaire)

    # -- avec évaluation ------------------------------------------------------

    def test_avec_une_evaluation_valide_le_travail_anonymise(self):
        echue = self._reservation(TROIS_ANS + 1)
        recente = self._reservation(TROIS_ANS - 1)
        evaluation_valide(self.env, MODELE, self.responsable, societe=self.env.company)
        self.assertGreaterEqual(self.Booking._cron_bf_privacy_anonymize(), 1)
        echue.invalidate_recordset()
        self.assertTrue(echue.bf_privacy_anonymized_at)
        self.assertEqual(len(self.Register.search([
            ("res_model", "=", MODELE), ("res_id", "=", echue.id)])), 1)
        self._intacte(recente)

    def test_une_evaluation_incomplete_ou_d_une_autre_societe_ne_suffit_pas(self):
        echue = self._reservation(TROIS_ANS + 1)
        autre_societe = self.env["res.company"].create({"name": "Autre société RDV loi25d"})
        self.responsable.sudo().write({"company_ids": [(4, autre_societe.id)]})
        evaluation_valide(self.env, MODELE, self.responsable, societe=autre_societe)
        self.assertEqual(self.Booking._cron_bf_privacy_anonymize(), 0)
        self._intacte(echue)
        evaluation_valide(self.env, MODELE, self.responsable, societe=self.env.company,
                          correlation_risk="medium")
        self.assertEqual(self.Booking._cron_bf_privacy_anonymize(), 0)
        self._intacte(echue)

    def test_une_evaluation_echue_arrete_le_travail_et_se_redemande_une_fois(self):
        evaluation = evaluation_valide(
            self.env, MODELE, self.responsable, societe=self.env.company)
        echue = self._reservation(TROIS_ANS + 1)
        with freeze_time(fields.Datetime.now() + datetime.timedelta(days=370)):
            self.assertEqual(self.Booking._cron_bf_privacy_anonymize(), 0)
            self.assertEqual(self.Booking._cron_bf_privacy_anonymize(), 0)
            self._intacte(echue)
            self.assertEqual(self._evaluations(), evaluation,
                             "une seconde évaluation est ouverte au lieu de réévaluer")
            self.assertTrue(evaluation.job_request_date)
            self.assertEqual(len(self._taches(evaluation)), 1)

    def test_une_approbation_oublie_la_demande_pour_la_prochaine_echeance(self):
        echue = self._reservation(TROIS_ANS + 1)
        self.Booking._cron_bf_privacy_anonymize()
        brouillon = self._evaluations()
        self.assertTrue(brouillon.job_request_date)
        evaluation = evaluation_valide(
            self.env, MODELE, self.responsable, societe=self.env.company)
        self.assertFalse(brouillon.job_request_date)
        self.assertFalse(evaluation.job_request_date)
        self.assertGreaterEqual(self.Booking._cron_bf_privacy_anonymize(), 1)
        echue.invalidate_recordset()
        self.assertTrue(echue.bf_privacy_anonymized_at)
