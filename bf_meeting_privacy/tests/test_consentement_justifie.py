"""Le consentement à l'enregistrement reste tant qu'un compte rendu
tiré de la captation existe.

Le pont répond à `privacy.consent._privacy_still_justifies()`. Ces essais tiennent ce qui
retient (un compte rendu capté, avec la personne, pendant le consentement) et, un cas à la
fois, ce qui ne retient pas. Ils créent leurs fiches : la recherche part de la personne
d'essai, donc aucun compte rendu de la base ne peut y entrer.
"""
from datetime import timedelta

from odoo import fields
from odoo.exceptions import UserError
from odoo.tests import TransactionCase, tagged


@tagged("post_install", "-at_install", "bf_meeting_privacy", "loi25_destruction")
class TestConsentementJustifie(TransactionCase):

    def setUp(self):
        super().setUp()
        self.Consent = self.env["privacy.consent"]
        self.Request = self.env["privacy.destruction.request"]
        self.Meeting = self.env["meeting.record"]
        self.maintenant = fields.Datetime.now().replace(microsecond=0)
        self.octroi = self.maintenant - timedelta(days=400)
        self.fin = self.maintenant - timedelta(days=200)
        self.personne = self.env["res.partner"].create({
            "name": "Personne captée loi25d", "email": "captee-loi25d@example.invalid"})
        self.finalite = self._finalite("transcription")
        self.politique = self.env["privacy.retention.policy"].search([
            ("purpose_id", "=", self.finalite.id),
            ("company_id", "=", self.env.company.id)], limit=1)
        valeurs = {"retention_days": 30, "trigger_on": "both",
                   "destruction_method": "delete", "active": True}
        if self.politique:
            self.politique.write(valeurs)
        else:
            self.politique = self.env["privacy.retention.policy"].create(
                dict(valeurs, purpose_id=self.finalite.id))
        self.consentement = self._consentement()

        groupes = [(6, 0, [
            self.env.ref("base.group_user").id,
            self.env.ref("base.group_partner_manager").id,
            self.env.ref("privacy_consent.group_privacy_officer").id])]
        self.responsable = self.env["res.users"].with_context(no_reset_password=True).create({
            "name": "Responsable rencontres loi25d",
            "login": "responsable-rencontres-loi25d@example.invalid",
            "email": "responsable-rencontres-loi25d@example.invalid",
            "groups_id": groupes})

    # -- outils ---------------------------------------------------------------

    def _finalite(self, code):
        Purpose = self.env["privacy.purpose"]
        finalite = Purpose.search([
            ("code", "=", code), ("company_id", "in", [self.env.company.id, False])], limit=1)
        return finalite or Purpose.create({
            "code": code, "name": "Finalité %s loi25d" % code,
            "plain_language_summary": "Essai loi25d."})

    def _consentement(self, finalite=None, **extra):
        vals = {
            "subject_partner_id": self.personne.id,
            "purpose_id": (finalite or self.finalite).id,
            "status": "expired",
            "granted_at": self.octroi,
            "expires_at": self.fin,
        }
        vals.update(extra)
        return self.Consent.create(vals)

    def _rencontre(self, jours_avant_la_fin=100, personne=None, presence=True, **extra):
        vals = {
            "name": "Rencontre loi25d",
            "date": self.fin - timedelta(days=jours_avant_la_fin),
            "source_type": "audio",
            "verbatim": "Transcription d'essai loi25d.",
        }
        vals.update(extra)
        rencontre = self.Meeting.create(vals)
        if presence:
            self.env["meeting.attendance"].create({
                "meeting_id": rencontre.id, "partner_id": (personne or self.personne).id})
        return rencontre

    def _justifie(self, consentement=None):
        consentement = consentement or self.consentement
        consentement.invalidate_recordset()
        return [j for j in consentement._privacy_still_justifies()
                if j["model"] == "meeting.record"]

    # -- ce qui retient -------------------------------------------------------

    def test_un_compte_rendu_capte_sous_le_consentement_le_retient(self):
        self.assertEqual(self._justifie(), [])
        self._rencontre()
        self._rencontre(jours_avant_la_fin=50)
        justifie = self._justifie()
        self.assertEqual(len(justifie), 1)
        self.assertEqual(justifie[0]["count"], 2)
        resume = self.consentement._privacy_justification_summary()
        self.assertIn("2 compte(s) rendu(s) de rencontre", resume)

    def test_ce_qui_retient_encore(self):
        cas = {
            "archivé": {"active": False},
            "matière première purgée": {"verbatim": False},
            "texte avec transcription": {"source_type": "text"},
            "enregistrement Talk sans transcription": {
                "source_type": "talk_recording", "verbatim": False},
            "sans société": {"company_id": False},
        }
        for nom, extra in cas.items():
            with self.subTest(cas=nom):
                rencontre = self._rencontre(**extra)
                self.assertEqual(len(self._justifie()), 1, nom)
                rencontre.unlink()
                self.assertEqual(self._justifie(), [])

    def test_la_personne_inscrite_comme_participante_compte(self):
        self._rencontre(presence=False, participant_ids=[(6, 0, self.personne.ids)])
        self.assertEqual(len(self._justifie()), 1)

    def test_une_rencontre_tenue_juste_avant_la_reponse_compte(self):
        """La réponse arrive souvent pendant la rencontre, après son heure de début."""
        self._rencontre(date=self.octroi - timedelta(hours=2))
        self.assertEqual(len(self._justifie()), 1)

    # -- La fenêtre sans borne, fixée telle qu'elle est ---------

    def _sans(self, consentement, *colonnes):
        """Vide ces dates en base, sans rien devoir à ce que `write` en ferait."""
        self.env.flush_all()
        for colonne in colonnes:
            self.assertIn(colonne, ("granted_at", "withdrawn_at", "expires_at"))
            self.env.cr.execute(
                "UPDATE privacy_consent SET %s = NULL WHERE id = %%s" % colonne,
                (consentement.id,))
        consentement.invalidate_recordset()
        return consentement

    def test_un_retrait_sans_date_retient_meme_une_rencontre_tenue_apres(self):
        """VOULU, et fixé ici : sans `withdrawn_at` ni `expires_at`, la fenêtre n'a pas de
        fin, et le consentement est retenu pour une rencontre tenue après son retrait.
        Retenir trop une preuve est le côté prudent ; ce qui changerait cela doit le dire."""
        retire = self._sans(
            self._consentement(finalite=self._finalite("recording"), status="withdrawn"),
            "withdrawn_at", "expires_at")
        self.assertFalse(retire.withdrawn_at or retire.expires_at)
        self.assertEqual(self._justifie(retire), [])
        self._rencontre(date=self.maintenant - timedelta(days=5))
        self.assertEqual(len(self._justifie(retire)), 1,
                         "la fenêtre sans fin a changé : le commentaire du pont le dit-il ?")

    def test_un_consentement_sans_date_d_octroi_retient_toute_rencontre_anterieure(self):
        """VOULU, et fixé ici : sans `granted_at`, la fenêtre n'a pas de début."""
        sans_octroi = self._sans(
            self._consentement(finalite=self._finalite("recording")), "granted_at")
        self.assertFalse(sans_octroi.granted_at)
        self.assertEqual(sans_octroi.status, "expired")
        self._rencontre(date=self.octroi - timedelta(days=900))
        self.assertEqual(len(self._justifie(sans_octroi)), 1,
                         "la fenêtre sans début a changé : le commentaire du pont le dit-il ?")
        # La fin, elle, borne toujours.
        apres = self._sans(
            self._consentement(finalite=self._finalite("recording_audio")), "granted_at")
        self.Meeting.search([("name", "=", "Rencontre loi25d")]).unlink()
        self._rencontre(date=self.fin + timedelta(days=1))
        self.assertEqual(self._justifie(apres), [])

    def test_vingt_trois_heures_avant_l_octroi_retient_vingt_cinq_non(self):
        self.assertEqual(self.Consent._BF_MEETING_GRANT_SLACK_HOURS, 24)
        rencontre = self._rencontre(date=self.octroi - timedelta(hours=25))
        self.assertEqual(self._justifie(), [])
        rencontre.unlink()
        self._rencontre(date=self.octroi - timedelta(hours=23))
        self.assertEqual(len(self._justifie()), 1)

    # -- ce qui ne retient pas ------------------------------------------------

    def test_ce_qui_ne_retient_pas(self):
        autre = self.env["res.partner"].create({
            "name": "Autre personne loi25d", "email": "autre-captee-loi25d@example.invalid"})
        autre_societe = self.env["res.company"].create({"name": "Autre société loi25d"})
        cas = {
            "après la fin du consentement": {"date": self.fin + timedelta(days=1)},
            "avant l'octroi": {"date": self.octroi - timedelta(days=2)},
            "sans captation": {"source_type": "text", "verbatim": False},
            "sans source ni transcription": {"source_type": False, "verbatim": False},
            "une autre personne": {"personne": autre},
            "une autre société": {"company_id": autre_societe.id},
        }
        for nom, extra in cas.items():
            with self.subTest(cas=nom):
                self._rencontre(**extra)
                self.assertEqual(self._justifie(), [], nom)

    def test_un_retrait_borne_ce_que_le_consentement_justifie(self):
        retire = self._consentement(
            finalite=self._finalite("recording"), status="withdrawn",
            withdrawn_at=self.fin - timedelta(days=150))
        apres_le_retrait = self._rencontre(jours_avant_la_fin=100)
        self.assertEqual(self._justifie(retire), [],
                         "une captation faite après le retrait n'est pas couverte")
        self.assertEqual(len(self._justifie()), 1)
        apres_le_retrait.unlink()
        self._rencontre(jours_avant_la_fin=180)
        self.assertEqual(len(self._justifie(retire)), 1)

    def test_une_finalite_sans_captation_ne_retient_rien(self):
        self._rencontre()
        infolettre = self.env["privacy.purpose"].create({
            "code": "Tloi25DNL", "name": "Infolettre loi25d",
            "plain_language_summary": "Essai loi25d."})
        self.assertEqual(self._justifie(self._consentement(finalite=infolettre)), [])
        for code in ("recording", "recording_audio", "transcription"):
            with self.subTest(code=code):
                finalite = self._finalite(code)
                consentement = self.consentement if finalite == self.finalite else (
                    self._consentement(finalite=finalite))
                self.assertEqual(len(self._justifie(consentement)), 1)

    def test_un_consentement_jamais_donne_ne_retient_rien(self):
        self._rencontre()
        refuse = self._consentement(
            finalite=self._finalite("recording"), status="refused", granted_at=False)
        self.assertEqual(self._justifie(refuse), [])

    # -- de bout en bout ------------------------------------------------------

    def test_la_creation_ne_propose_pas_le_consentement_d_une_rencontre_gardee(self):
        rencontre = self._rencontre()
        self.Request.cron_create_destruction_requests()
        self.assertFalse(self.Request.search([("consent_id", "=", self.consentement.id)]),
                         "la preuve d'une captation gardée est proposée à la destruction")
        rencontre.unlink()
        self.Request.cron_create_destruction_requests()
        self.assertEqual(
            len(self.Request.search([("consent_id", "=", self.consentement.id)])), 1)

    def test_une_demande_deja_la_est_refusee_puis_passe_quand_la_rencontre_part(self):
        rencontre = self._rencontre()
        demande = self.Request.create({
            "consent_id": self.consentement.id, "policy_id": self.politique.id,
            "trigger_date": self.fin,
            "scheduled_date": fields.Date.today() - timedelta(days=1)})
        with self.assertRaises(UserError) as refus:
            demande.with_user(self.responsable).action_approve()
        self.assertIn("1 compte(s) rendu(s) de rencontre", str(refus.exception))
        self.Request.cron_process_scheduled_destructions()
        self.assertEqual(demande.state, "pending")
        # La retenue avise la personne responsable par une tâche, qui n'est
        # pas une demande d'approbation.
        taches = self.env["mail.activity"].search([
            ("res_model", "=", demande._name), ("res_id", "=", demande.id)])
        self.assertFalse(taches - demande.hold_activity_id,
                         "une approbation est réclamée pour une demande retenue")
        self.assertTrue(self.consentement.exists())
        # La preuve tient au plus bas, même sous `sudo()`.
        with self.assertRaises(UserError) as garde:
            self.consentement.sudo().unlink()
        self.assertIn("1 compte(s) rendu(s) de rencontre", str(garde.exception))
        self.assertTrue(self.consentement.exists())

        rencontre.unlink()
        demande.with_user(self.responsable).action_approve()
        self.assertFalse(demande.hold_activity_id,
                         "la tâche de retenue reste après l'approbation")
        demande.with_user(self.responsable).action_execute()
        self.assertEqual(demande.state, "executed")
        self.assertFalse(self.consentement.exists())
