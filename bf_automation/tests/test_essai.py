# -*- coding: utf-8 -*-
"""L'essai à blanc : il décide, il n'exécute pas, et il ne bluffe pas."""
from datetime import timedelta

from odoo import fields
from odoo.tests import tagged

from .common import SocleAutomation


@tagged("post_install", "-at_install")
class TestEssai(SocleAutomation):

    def setUp(self):
        super().setUp()
        self.partenaire = self.env["res.partner"].create({
            "name": "Dossier d'essai", "ref": "SONDE",
        })

    def _essai(self, regle, res_id=None):
        return self.env["bf.automation.essai"].create({
            "automation_id": regle.id,
            "res_id": self.partenaire.id if res_id is None else res_id,
        })

    def test_conditions_satisfaites(self):
        essai = self._essai(self.creer_regle(filter_domain="[('ref', '=', 'SONDE')]"))
        self.assertEqual(essai.verdict, "declencherait")

    def test_condition_non_satisfaite_nomme_la_feuille(self):
        essai = self._essai(self.creer_regle(filter_domain="[('ref', '=', 'AUTRE')]"))
        self.assertEqual(essai.verdict, "ecartee")
        self.assertIn("ref", essai.resume)
        self.assertIn("AUTRE", essai.resume)

    def test_regle_archivee(self):
        regle = self.creer_regle()
        regle.active = False
        essai = self._essai(regle)
        self.assertEqual(essai.verdict, "jamais")
        self.assertIn("archiv", essai.resume.lower())

    def test_regle_sans_action(self):
        """Le défaut trouvé en prod : elle filtre, puis n'exécute rien."""
        essai = self._essai(self.creer_regle(avec_action=False))
        self.assertEqual(essai.verdict, "jamais")
        self.assertIn("action", essai.resume.lower())

    def test_dossier_inexistant(self):
        essai = self._essai(self.creer_regle(), res_id=99999999)
        self.assertEqual(essai.verdict, "indetermine")

    def test_sans_dossier(self):
        essai = self._essai(self.creer_regle(), res_id=0)
        self.assertEqual(essai.verdict, "indetermine")

    def test_portes_3_et_4_annoncees_indeterminees(self):
        """L'essai dit ce qu'il ne peut pas savoir, plutôt que de l'inventer."""
        essai = self._essai(self.creer_regle(filter_domain="[('ref', '=', 'SONDE')]"))
        _v, _r, etapes = essai._analyser()
        indetermines = {e[0] for e in etapes if e[2] == "inconnu"}
        self.assertEqual(
            indetermines, {3, 4},
            "seules les portes 3 et 4 sont hors de portée d'un essai",
        )

    def test_n_execute_aucune_action(self):
        regle = self.creer_regle(
            filter_domain="[('ref', '=', 'SONDE')]",
            code="record.write({'comment': 'EXECUTE'})",
        )
        essai = self._essai(regle)
        self.assertEqual(essai.verdict, "declencherait")
        self.assertNotEqual(
            self.partenaire.comment, "EXECUTE",
            "l'essai s'arrête sur la décision, il n'exécute rien",
        )

    def test_detail_echappe_le_contenu(self):
        """Le détail est du HTML : rien de ce qui vient des données n'y passe brut."""
        regle = self.creer_regle(filter_domain="[('ref', '=', '<script>x</script>')]")
        essai = self._essai(regle)
        self.assertNotIn("<script>", essai.detail or "")

    def test_porte_1_avant_ecriture_evaluee(self):
        regle = self.creer_regle(filter_pre_domain="[('ref', '=', 'AUTRE-CHOSE')]")
        essai = self._essai(regle)
        self.assertEqual(essai.verdict, "ecartee")
        self.assertIn("AUTRE-CHOSE", essai.resume)


@tagged("post_install", "-at_install")
class TestEssaiTemporel(SocleAutomation):
    """Les portes 6 et 7, que le journal ne voit jamais.

    ⚠️ Il faut ici un champ date **stocké, écrivable et facultatif**, et sur un
    modèle disponible sans dépendance supplémentaire. `res.partner` n'en offre
    aucun : ses seuls datetime sont `create_date` et `write_date`, que l'ORM
    ignore en écriture (essayé : la valeur revient inchangée), et
    `activity_date_deadline`, qui est calculé. `calendar_last_notif_ack`, qu'on
    avait d'abord pris, appartient au module `calendar` : les tests passaient
    sur un banc chargé et tombaient sur une installation minimale.

    On utilise donc le journal du module lui-même, qui est toujours là. Le
    modèle visé n'a aucune importance pour ce qu'on mesure : les portes 6 et 7
    ne lisent qu'un champ date et le dernier passage du cron.
    """

    def setUp(self):
        super().setUp()
        self.modele_journal = self.env["ir.model"]._get("bf.automation.run")
        self.champ_date = self.env["ir.model.fields"]._get(
            "bf.automation.run", "date"
        )
        self.dossier = self.env["bf.automation.run"].create({
            "automation_nom": "Dossier daté", "model_name": "res.partner",
        })

    def _regle_temporelle(self, jours=3):
        return self.creer_regle(
            name="Sonde : rappel avant échéance",
            model_id=self.modele_journal.id,
            trigger="on_time",
            trg_date_id=self.champ_date.id,
            trg_date_range=jours,
            trg_date_range_type="day",
        )

    def _essai(self, regle):
        return self.env["bf.automation.essai"].create({
            "automation_id": regle.id, "res_id": self.dossier.id,
        })

    def test_porte_6_champ_date_vide(self):
        self.dossier.date = False
        essai = self._essai(self._regle_temporelle())
        self.assertEqual(essai.verdict, "jamais")
        self.assertIn("vide", essai.resume.lower())

    def test_porte_7_fenetre_passee(self):
        """La plus cruelle : l'échéance est derrière le dernier passage du cron."""
        regle = self._regle_temporelle()
        self.dossier.date = (
            fields.Datetime.now() - timedelta(days=60)
        )
        regle.last_run = fields.Datetime.now() - timedelta(days=1)
        essai = self._essai(regle)
        self.assertEqual(essai.verdict, "jamais")
        self.assertIn("fenêtre", essai.resume.lower())

    def test_fenetre_a_venir(self):
        regle = self._regle_temporelle()
        self.dossier.date = (
            fields.Datetime.now() + timedelta(days=30)
        )
        regle.last_run = fields.Datetime.now() - timedelta(days=1)
        essai = self._essai(regle)
        self.assertEqual(essai.verdict, "declencherait")

    def test_echeance_atteinte_mais_fenetre_encore_ouverte(self):
        regle = self._regle_temporelle()
        self.dossier.date = (
            fields.Datetime.now() - timedelta(days=2)
        )
        regle.last_run = fields.Datetime.now() - timedelta(days=10)
        essai = self._essai(regle)
        self.assertEqual(
            essai.verdict, "declencherait",
            "l'échéance est passée mais le cron n'a pas encore couru dessus",
        )
