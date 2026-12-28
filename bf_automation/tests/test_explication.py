# -*- coding: utf-8 -*-
"""L'explicateur de feuille, y compris ses refus de deviner."""
from odoo.tests import TransactionCase, tagged

from odoo.addons.bf_automation.models import explication


@tagged("post_install", "-at_install")
class TestAnalyse(TransactionCase):
    """`analyser` est une fonction pure : elle se teste sans base."""

    def test_et_implicite(self):
        feuilles, et_pur = explication.analyser([("a", "=", 1), ("b", "!=", 2)])
        self.assertTrue(et_pur)
        self.assertEqual(feuilles, [("a", "=", 1), ("b", "!=", 2)])

    def test_et_explicite(self):
        feuilles, et_pur = explication.analyser(["&", ("a", "=", 1), ("b", "!=", 2)])
        self.assertTrue(et_pur, "un domaine qui ne porte que des « & » reste un ET pur")
        self.assertEqual(len(feuilles), 2)

    def test_ou_casse_le_et_pur(self):
        _feuilles, et_pur = explication.analyser(["|", ("a", "=", 1), ("b", "=", 2)])
        self.assertFalse(et_pur)

    def test_negation_casse_le_et_pur(self):
        _feuilles, et_pur = explication.analyser(["!", ("a", "=", 1)])
        self.assertFalse(et_pur)

    def test_domaine_vide(self):
        self.assertEqual(explication.analyser([]), ([], True))
        self.assertEqual(explication.analyser(None), ([], True))

    def test_forme_inattendue_refuse_le_et_pur(self):
        """Un élément qu'on ne sait pas lire interdit de désigner un coupable."""
        _feuilles, et_pur = explication.analyser([("a", "=")])
        self.assertFalse(et_pur)


@tagged("post_install", "-at_install")
class TestFeuilleFautive(TransactionCase):

    def setUp(self):
        super().setUp()
        self.partenaire = self.env["res.partner"].create({
            "name": "Sonde bf_automation",
            "ref": "SONDE",
            "active": True,
        })

    def test_designe_la_premiere_feuille_fausse(self):
        domaine = [("active", "=", True), ("ref", "=", "AUTRE"), ("name", "=", "Encore")]
        feuille = explication.premiere_fautive(domaine, self.partenaire)
        self.assertEqual(feuille, ("ref", "=", "AUTRE"),
                         "la première feuille fausse est la raison, pas la dernière")

    def test_rend_none_quand_tout_passe(self):
        domaine = [("active", "=", True), ("ref", "=", "SONDE")]
        self.assertIsNone(explication.premiere_fautive(domaine, self.partenaire))

    def test_refuse_de_deviner_sur_un_ou(self):
        """Sur une disjonction, aucune feuille n'est « la » raison."""
        domaine = ["|", ("ref", "=", "A"), ("ref", "=", "B")]
        self.assertIsNone(explication.premiere_fautive(domaine, self.partenaire))

    def test_etat_feuilles_rend_le_detail(self):
        domaine = ["|", ("ref", "=", "SONDE"), ("ref", "=", "B")]
        etats = explication.etat_feuilles(domaine, self.partenaire)
        self.assertEqual([ok for _f, ok in etats], [True, False])
