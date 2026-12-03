# -*- coding: utf-8 -*-
"""Migration 18.0.1.12.1 : libellé français du menu et de l'action des gabarits."""
import importlib.util
import json
import os

from odoo.modules.module import get_module_path
from odoo.tests import TransactionCase, tagged


def _migration():
    chemin = os.path.join(
        get_module_path("bf_editorial"), "migrations", "18.0.1.12.1", "post-migrate.py"
    )
    spec = importlib.util.spec_from_file_location("bf_editorial_mig_libelles", chemin)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


MENU_AVANT = "Gabarits de contrôle"
ACTION_AVANT = "Gabarits de liste de contrôle"


@tagged("post_install", "-at_install")
class TestLibellesFinitions(TransactionCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.mig = _migration()
        cls.menu = cls.env.ref("bf_editorial.menu_editorial_checklist_tpl")
        cls.action = cls.env.ref("bf_editorial.action_editorial_checklist_template")

    def _poser(self, rec, valeur):
        self.env.cr.execute(
            f"UPDATE {rec._table} SET name = %s::jsonb WHERE id = %s",
            (json.dumps(valeur), rec.id),
        )
        rec.invalidate_recordset(["name"])

    def _lire(self, rec):
        self.env.cr.execute(f"SELECT name FROM {rec._table} WHERE id = %s", (rec.id,))
        return self.env.cr.fetchone()[0]

    def test_ancienne_traduction_remplacee(self):
        S = self.mig.SOURCE
        self._poser(self.menu, {"en_US": S, "fr_CA": MENU_AVANT})
        self._poser(self.action, {"en_US": S, "fr_CA": ACTION_AVANT})
        faits = self.mig.corriger(self.env)
        self.assertEqual(len(faits), 2)
        self.assertEqual(self._lire(self.menu)["fr_CA"], "Gabarits de finitions")
        self.assertEqual(self._lire(self.action)["fr_CA"], "Gabarits de finitions")
        self.assertEqual(self._lire(self.menu)["en_US"], self.mig.SOURCE)
        # Rejouée, elle ne change rien.
        self.assertEqual(self.mig.corriger(self.env), [])

    def test_libelle_adapte_garde(self):
        S = self.mig.SOURCE
        self._poser(self.menu, {"en_US": S, "fr_CA": "Modèles maison"})
        self._poser(self.action, {"en_US": S, "fr_CA": ACTION_AVANT})
        self.assertEqual(
            self.mig.corriger(self.env), ["bf_editorial.action_editorial_checklist_template"]
        )
        self.assertEqual(self._lire(self.menu)["fr_CA"], "Modèles maison")

    def test_sans_cle_francaise(self):
        S = self.mig.SOURCE
        self._poser(self.menu, {"en_US": S})
        self._poser(self.action, {"en_US": S})
        self.assertEqual(self.mig.corriger(self.env), [])
        self.assertNotIn("fr_CA", self._lire(self.menu))

    def test_source_autre_non_touchee(self):
        # Une source restée à l'ancien anglais : la traduction lui correspond encore.
        self._poser(self.menu, {"en_US": "Check templates", "fr_CA": MENU_AVANT})
        self._poser(self.action, {"en_US": "Checklist templates", "fr_CA": ACTION_AVANT})
        self.assertEqual(self.mig.corriger(self.env), [])
        self.assertEqual(self._lire(self.menu)["fr_CA"], MENU_AVANT)
