# -*- coding: utf-8 -*-
"""Le pont téléphone n'a pas de code serveur non plus.

⚠️ Même raison qu'au pont SMS : un patron dont l'ancêtre a disparu fait tomber
le paquet d'actifs sans qu'aucun essai Python ne s'en aperçoive.
"""

from odoo.tests import TransactionCase, tagged


@tagged("post_install", "-at_install", "bf_absence")
class TestPontTelephone(TransactionCase):

    def test_le_module_est_installe(self):
        module = self.env["ir.module.module"].search(
            [("name", "=", "bf_contact_absence_phone")], limit=1)
        self.assertEqual(module.state, "installed")

    def test_la_porte_appelee_par_le_patron_existe(self):
        modele = self.env["bf.partner.absence"]
        self.assertTrue(hasattr(modele, "hint_for_thread"))
        charge = modele.hint_for_thread("res.partner", self.env.user.partner_id.id)
        self.assertIn("lines", charge)
