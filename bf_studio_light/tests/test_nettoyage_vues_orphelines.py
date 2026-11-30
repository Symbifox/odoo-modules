# -*- coding: utf-8 -*-
"""Le nettoyage des vues orphelines ne touche que les vues GÉNÉRÉES par une injection.

Il cherchait les vues par `name =like 'studio_light.%'`. En SQL, `_` est un joker
d'un caractère : le motif attrapait aussi les vues du module lui-même
(« studio.light.field.form », « studio.light.wizard.form »…), qu'aucune injection
ne réclame, et les effaçait. Chaque passe de la tâche « Forge: integrity check »
défaisait ainsi les écrans de Forge, qui s'ouvraient en formulaire générique.
"""
from odoo.tests import TransactionCase, tagged


@tagged("post_install", "-at_install", "bf_studio_light")
class TestNettoyageVuesOrphelines(TransactionCase):

    def _vues_du_module(self):
        return self.env["ir.model.data"].sudo().search(
            [("module", "=", "bf_studio_light"), ("model", "=", "ir.ui.view")])

    def test_les_vues_du_module_survivent_au_nettoyage(self):
        ids = self._vues_du_module().mapped("res_id")
        self.assertTrue(ids, "le module doit porter ses propres vues")
        # Témoin : une vue générée que plus aucune injection ne réclame, la seule
        # que le nettoyage a le droit de retirer.
        orpheline = self.env["ir.ui.view"].sudo().create({
            "name": "studio_light.res.partner.form.999999",
            "model": "res.partner",
            "type": "form",
            "inherit_id": self.env.ref("base.view_partner_form").id,
            "arch": "<xpath expr=\"//field[@name='name']\" position=\"attributes\"/>",
        })
        self.env["studio.light.view.injection"]._cleanup_orphan_views()
        self.assertFalse(orpheline.exists(), "la vue générée orpheline doit partir")
        restes = self.env["ir.ui.view"].sudo().browse(ids).exists()
        self.assertEqual(len(restes), len(ids), "aucune vue du module ne doit être effacée")

    def test_une_vue_reclamee_reste(self):
        champ = self.env["ir.model.fields"].sudo().search(
            [("model", "=", "res.partner"), ("name", "=", "name")], limit=1)
        self.assertTrue(champ)
        Inj = self.env["studio.light.view.injection"].sudo()
        avant = Inj.search([]).mapped("ir_view_id")
        self.env["studio.light.view.injection"]._cleanup_orphan_views()
        self.assertEqual(avant.exists(), avant, "une vue réclamée par une injection reste")
