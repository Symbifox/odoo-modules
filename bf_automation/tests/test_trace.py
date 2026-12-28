# -*- coding: utf-8 -*-
"""Les sessions de trace : bornées dans le temps, exactes malgré le cache."""
from datetime import timedelta

from odoo import fields
from odoo.exceptions import ValidationError
from odoo.tests import tagged

from .common import SocleAutomation


@tagged("post_install", "-at_install")
class TestTrace(SocleAutomation):

    def setUp(self):
        super().setUp()
        self.regle = self.creer_regle(name="Sonde de trace")

    def _creer(self, **valeurs):
        base = {
            "name": "Trace",
            "automation_id": self.regle.id,
            "date_debut": fields.Datetime.now(),
            "date_fin": fields.Datetime.now() + timedelta(hours=1),
        }
        base.update(valeurs)
        return self.env["bf.automation.trace"].create(base)

    def test_fenetre_inversee_refusee(self):
        with self.assertRaises(ValidationError), self.env.cr.savepoint():
            self._creer(date_fin=fields.Datetime.now() - timedelta(hours=1))
            self.env.flush_all()

    def test_duree_plafonnee(self):
        """Au-delà d'un jour, ce n'est plus un diagnostic."""
        with self.assertRaises(ValidationError), self.env.cr.savepoint():
            self._creer(date_fin=fields.Datetime.now() + timedelta(days=3))
            self.env.flush_all()

    def test_regle_tracee_pendant_la_fenetre(self):
        self._creer()
        self.assertTrue(self.regle._bfa_tracee())

    def test_regle_non_tracee_avant_la_fenetre(self):
        self._creer(
            date_debut=fields.Datetime.now() + timedelta(minutes=30),
            date_fin=fields.Datetime.now() + timedelta(minutes=90),
        )
        self.assertFalse(self.regle._bfa_tracee())

    def test_fenetre_expiree_ne_trace_plus_malgre_le_cache(self):
        """Le cache porte les fenêtres, jamais « maintenant ».

        Une trace figée dans le cache avec l'heure courante resterait ouverte
        pour toujours : c'est exactement ce que ce test interdit.
        """
        trace = self._creer()
        self.assertTrue(self.regle._bfa_tracee())
        trace.write({
            "date_debut": fields.Datetime.now() - timedelta(hours=2),
            "date_fin": fields.Datetime.now() - timedelta(hours=1),
        })
        self.assertFalse(self.regle._bfa_tracee())

    def test_trace_sur_modele_couvre_toutes_les_regles(self):
        autre = self.creer_regle(name="Autre règle du même modèle")
        self._creer(automation_id=False, model_id=self.modele_partenaire.id)
        self.assertTrue(autre._bfa_tracee())

    def test_trace_sur_une_regle_ne_couvre_pas_une_autre(self):
        """Trou trouvé par mutation le 2026-08-29 : retirer le filtre par règle
        de `_bfa_tracee` laissait la suite au vert. Une trace ouverte sur UNE
        règle journalisait alors les évaluations de tout le parc, ce qui est à
        la fois un problème de volume et une surface de lecture élargie.
        """
        autre = self.creer_regle(name="Règle hors périmètre")
        self._creer()  # trace liée à self.regle seulement
        self.assertTrue(self.regle._bfa_tracee())
        self.assertFalse(
            autre._bfa_tracee(),
            "une trace liée à une règle ne doit pas en tracer une autre",
        )

    def test_trace_sur_un_autre_modele_ne_couvre_pas(self):
        self._creer(
            automation_id=False,
            model_id=self.env["ir.model"]._get("res.users").id,
        )
        self.assertFalse(self.regle._bfa_tracee())

    def test_arreter_referme_la_fenetre(self):
        trace = self._creer()
        trace.action_arreter()
        self.assertFalse(self.regle._bfa_tracee())

    def test_prolonger_repousse_la_fin(self):
        trace = self._creer()
        avant = trace.date_fin
        trace.action_prolonger()
        self.assertEqual(trace.date_fin, avant + timedelta(minutes=30))

    def test_purge_supprime_les_vieilles(self):
        vieille = self._creer()
        vieille.write({
            "date_debut": fields.Datetime.now() - timedelta(days=200),
            "date_fin": fields.Datetime.now() - timedelta(days=199),
        })
        self.env["bf.automation.trace"]._purger(jours=90)
        self.assertFalse(vieille.exists())

    def test_purge_epargne_les_recentes(self):
        recente = self._creer()
        self.env["bf.automation.trace"]._purger(jours=90)
        self.assertTrue(recente.exists())


@tagged("post_install", "-at_install")
class TestRetention(SocleAutomation):
    """La rétention est un réglage, pas une constante du code."""

    def test_parametre_illisible_retombe_sur_le_defaut(self):
        self.env["ir.config_parameter"].sudo().set_param(
            "bf_automation.retention_jours", "n'importe quoi"
        )
        # ne doit pas lever, et doit purger avec la valeur de repli
        self.env["bf.automation.run"]._purger_selon_parametre()

    def test_parametre_respecte(self):
        regle = self.creer_regle(name="Sonde de rétention")
        run = self.env["bf.automation.run"].create({
            "automation_id": regle.id,
            "automation_nom": regle.name,
            "date": fields.Datetime.now() - timedelta(days=10),
        })
        self.env["ir.config_parameter"].sudo().set_param(
            "bf_automation.retention_jours", "5"
        )
        self.env["bf.automation.run"]._purger_selon_parametre()
        self.assertFalse(run.exists(), "10 jours dépasse une rétention à 5 jours")
