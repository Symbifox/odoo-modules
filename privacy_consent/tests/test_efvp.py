"""Registre des évaluations des facteurs relatifs à la vie privée,
communication hors du territoire sur une finalité, délégation écrite du responsable.

Les essais Odoo tournent en compte système, qui lève les gardes : tout ce qui éprouve une
garde passe par `with_user`.
"""
from odoo import fields
from odoo.exceptions import UserError
from odoo.tests import TransactionCase, tagged


@tagged("post_install", "-at_install", "privacy_consent")
class TestEfvp(TransactionCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        Users = cls.env["res.users"].with_context(no_reset_password=True)
        ref = cls.env.ref
        cls.gestionnaire = Users.create({
            "name": "Gestionnaire EFVP loi25", "login": "gestion-efvp-loi25@example.invalid",
            "email": "gestion-efvp-loi25@example.invalid",
            "groups_id": [(6, 0, [ref("base.group_user").id,
                                  ref("privacy_consent.group_privacy_manager").id])],
        })
        cls.responsable = Users.create({
            "name": "Responsable EFVP loi25", "login": "rprp-efvp-loi25@example.invalid",
            "email": "rprp-efvp-loi25@example.invalid",
            "groups_id": [(6, 0, [ref("base.group_user").id,
                                  ref("privacy_consent.group_privacy_officer").id])],
        })
        cls.Efvp = cls.env["privacy.impact.assessment"]
        cls.finalite = cls.env["privacy.purpose"].create({
            "code": "EFVP_loi25", "name": "Sauvegardes d'essai hors du territoire",
            "plain_language_summary": "Copies de sauvegarde.",
        })

    def _efvp(self, usager=None, **extra):
        vals = {"name": "Hébergement des sauvegardes d'essai", "trigger": "system"}
        vals.update(extra)
        return self.Efvp.with_user(usager or self.gestionnaire).create(vals)

    def _complete(self, efvp, **extra):
        vals = {"conclusion": "Risque faible, mesures retenues.",
                "officer_consulted_on": fields.Date.today()}
        vals.update(extra)
        efvp.write(vals)
        efvp.action_complete()
        return efvp

    # --- achever --------------------------------------------------------------------------

    def test_une_evaluation_nait_en_cours(self):
        efvp = self._efvp()
        self.assertEqual(efvp.state, "draft")
        self.assertFalse(efvp.completed_on)
        with self.assertRaises(UserError):
            self._efvp(state="done")
        with self.assertRaises(UserError):
            self._efvp(completed_on=fields.Date.today())

    def test_achever_exige_la_conclusion_meme_avec_la_consultation(self):
        for conclusion in (False, "", "   "):
            efvp = self._efvp(officer_consulted_on=fields.Date.today(), conclusion=conclusion)
            with self.assertRaises(UserError, msg=repr(conclusion)):
                efvp.action_complete()
            self.assertEqual(efvp.state, "draft")

    def test_une_evaluation_achevee_ne_s_acheve_pas_deux_fois(self):
        """Mutant Z13 : achever de nouveau réécrirait la date et l'auteur de l'achèvement."""
        efvp = self._complete(self._efvp())
        le, par = efvp.completed_on, efvp.completed_by
        for usager in (self.gestionnaire, self.responsable):
            with self.assertRaises(UserError):
                efvp.with_user(usager).action_complete()
        self.assertEqual((efvp.completed_on, efvp.completed_by), (le, par))

    def test_hors_du_territoire_chaque_element_est_exige_seul(self):
        commun = {"trigger": "cross_border", "conclusion": "Protection adéquate.",
                  "officer_consulted_on": fields.Date.today()}
        sans_destination = self._efvp(adequate_protection="yes", **commun)
        with self.assertRaises(UserError):
            sans_destination.action_complete()
        sans_constat = self._efvp(destination="Ontario", **commun)
        with self.assertRaises(UserError):
            sans_constat.action_complete()

    def test_achever_exige_la_conclusion_et_la_consultation(self):
        efvp = self._efvp()
        with self.assertRaises(UserError):
            efvp.action_complete()
        efvp.write({"conclusion": "Risque faible."})
        with self.assertRaises(UserError):
            efvp.action_complete()
        efvp.write({"officer_consulted_on": fields.Date.today()})
        efvp.action_complete()
        self.assertEqual(efvp.state, "done")
        self.assertEqual(efvp.completed_on, fields.Date.context_today(efvp))
        self.assertEqual(efvp.completed_by, self.gestionnaire)

    def test_hors_du_territoire_exige_la_destination_et_le_constat(self):
        efvp = self._efvp(trigger="cross_border", conclusion="Protection adéquate.",
                          officer_consulted_on=fields.Date.today())
        with self.assertRaises(UserError):
            efvp.action_complete()
        efvp.write({"destination": "Ontario"})
        with self.assertRaises(UserError):
            efvp.action_complete()
        efvp.write({"adequate_protection": "yes"})
        efvp.action_complete()
        self.assertEqual(efvp.state, "done")

    def test_l_etat_ne_s_ecrit_pas_a_la_main(self):
        efvp = self._efvp()
        with self.assertRaises(UserError):
            efvp.write({"state": "done"})
        self.assertEqual(efvp.state, "draft")

    # --- une évaluation achevée ne se réécrit pas ------------------------------------------

    def test_une_evaluation_achevee_ne_se_reecrit_pas(self):
        efvp = self._complete(self._efvp())
        for vals in ({"conclusion": "Aucun risque."}, {"name": "Autre projet"},
                     {"completed_on": "2020-01-01"}, {"officer_consulted_on": "2020-01-01"},
                     {"state": "draft"}, {"purpose_ids": [(4, self.finalite.id)]}):
            for usager in (self.gestionnaire, self.responsable):
                with self.assertRaises(UserError, msg=str(vals)):
                    efvp.with_user(usager).write(vals)
        with self.assertRaises(UserError):
            efvp.with_user(self.responsable).with_context(
                privacy_bypass=True, force=True, install_mode=True).write({"conclusion": "x"})
        self.assertEqual(efvp.conclusion, "Risque faible, mesures retenues.")
        efvp.with_user(self.gestionnaire).write({"review_date": "2028-01-01"})
        self.assertEqual(fields.Date.to_string(efvp.review_date), "2028-01-01")

    def test_seule_la_personne_responsable_rouvre_et_c_est_consigne(self):
        efvp = self._complete(self._efvp())
        with self.assertRaises(UserError):
            efvp.with_user(self.gestionnaire).action_reopen()
        self.assertEqual(efvp.state, "done")
        avant = len(efvp.message_ids)
        efvp.with_user(self.responsable).action_reopen()
        self.assertEqual(efvp.state, "draft")
        self.assertFalse(efvp.completed_on)
        self.assertTrue(any(self.responsable.name in (m.body or "")
                            for m in efvp.message_ids[:len(efvp.message_ids) - avant]))
        efvp.with_user(self.gestionnaire).write({"conclusion": "Revu."})

    def test_remplacer_garde_l_ancienne(self):
        efvp = self._complete(self._efvp())
        action = efvp.with_user(self.gestionnaire).action_supersede()
        nouvelle = self.Efvp.browse(action["res_id"])
        self.assertEqual(efvp.state, "superseded")
        self.assertEqual(efvp.superseded_by_id, nouvelle)
        self.assertEqual(nouvelle.state, "draft")
        self.assertFalse(nouvelle.completed_on)
        with self.assertRaises(UserError):
            efvp.with_user(self.responsable).write({"conclusion": "Réécrite."})

    def test_une_evaluation_achevee_ne_se_supprime_pas(self):
        efvp = self._complete(self._efvp(usager=self.responsable))
        with self.assertRaises(UserError):
            efvp.with_user(self.responsable).unlink()
        self.assertTrue(efvp.exists())
        brouillon = self._efvp(usager=self.responsable)
        brouillon.unlink()
        self.assertFalse(brouillon.exists())

    # --- la finalité communiquée hors du territoire ---------------------------------------

    def test_une_finalite_hors_du_territoire_sans_evaluation_se_voit(self):
        Purpose = self.env["privacy.purpose"]
        self.assertFalse(self.finalite.impact_assessment_missing)
        self.finalite.write({"cross_border": True, "cross_border_details": "Ontario, sauvegardes"})
        self.assertTrue(self.finalite.impact_assessment_missing)
        self.assertIn(self.finalite, Purpose.search([("impact_assessment_missing", "=", True)]))
        en_cours = self._efvp(trigger="cross_border", purpose_ids=[(6, 0, self.finalite.ids)],
                              destination="Ontario", adequate_protection="yes")
        self.finalite.invalidate_recordset()
        self.assertTrue(self.finalite.impact_assessment_missing, "une évaluation en cours ne suffit pas")
        # Même avec une destination et un constat « adéquat » (mutant Z16) : une évaluation
        # faite pour un système n'est pas celle de la communication hors du territoire.
        autre_motif = self._complete(self._efvp(
            purpose_ids=[(6, 0, self.finalite.ids)], destination="Ontario",
            adequate_protection="yes"))
        self.finalite.invalidate_recordset()
        self.assertTrue(self.finalite.impact_assessment_missing,
                        "une évaluation de système n'est pas celle de la communication")
        self.assertTrue(autre_motif)
        self._complete(en_cours)
        self.finalite.invalidate_recordset()
        self.assertFalse(self.finalite.impact_assessment_missing)
        self.assertNotIn(self.finalite, Purpose.search([("impact_assessment_missing", "=", True)]))
        self.assertIn(self.finalite, Purpose.search([("impact_assessment_missing", "=", False)]))

    def test_un_constat_de_protection_inadequate_ne_couvre_pas(self):
        self.finalite.write({"cross_border": True})
        self._complete(self._efvp(trigger="cross_border", purpose_ids=[(6, 0, self.finalite.ids)],
                                  destination="Ailleurs", adequate_protection="no"))
        self.finalite.invalidate_recordset()
        self.assertTrue(self.finalite.impact_assessment_missing)

    # --- la délégation écrite du responsable ----------------------------------------------

    def test_les_libelles_neufs_sortent_en_francais(self):
        """Mesure ce qu'Odoo LIT du catalogue : un terme absent du gabarit `.pot` reste en
        anglais, et un essai qui accepte les deux langues ne le voit pas."""
        if not self.env["res.lang"].search([("code", "=", "fr_CA")]):
            self.skipTest("fr_CA n'est pas actif sur cette base")
        fr = self.env(context=dict(self.env.context, lang="fr_CA"))

        def libelle(modele, champ):
            return fr[modele].fields_get([champ])[champ]["string"]

        self.assertEqual(libelle("privacy.purpose", "commercial_messages"),
                         "Couvre les messages commerciaux")
        self.assertEqual(libelle("privacy.consent", "consent_form"), "Forme du consentement")
        self.assertEqual(libelle("privacy.contact.preference", "marketing_choice_at"),
                         "Choix marketing fait le")
        self.assertEqual(fr["ir.model"]._get("privacy.impact.assessment").name,
                         "Évaluation des facteurs relatifs à la vie privée")
        self.assertEqual(fr._("The address was added to the mailing blacklist."),
                         "L'adresse a été ajoutée à la liste noire des envois.")
        action = fr.ref("privacy_consent.action_privacy_impact_assessment")
        self.assertIn("Une évaluation se fait avant un projet", action.help)

    def test_la_delegation_ecrite_se_consigne_sur_la_societe(self):
        societe = self.env.company
        societe.write({"privacy_officer_delegation_date": "2026-01-15"})
        self.assertEqual(fields.Date.to_string(societe.partner_id.privacy_officer_delegation_date),
                         "2026-01-15", "un seul stockage, sur le partenaire de la société")
