# -*- coding: utf-8 -*-
"""Le module se lit dans les deux langues.

🔴 Les autres essais ne prouvent que la SOURCE anglaise : un `fr_CA.po` vide ou
abîmé les laisserait tous passer. Celui-ci lit le libellé français rendu par la
base, après avoir effacé le fr_CA posé par la montée et rechargé le
catalogue LIVRÉ.
"""

from odoo.tests import TransactionCase, tagged


@tagged("post_install", "-at_install", "bf_org_chart", "bf_org_chart_people")
class TestDeuxLangues(TransactionCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        # ⚠️ Jamais de `lang` posé sur `cls.env` : chaque essai lit avec `with_context`.
        cls.env["res.lang"]._activate_lang("fr_CA")
        cls.env["res.lang"]._activate_lang("en_US")
        cls.env.cr.execute(
            "UPDATE ir_model_fields SET field_description = field_description - 'fr_CA'"
            " WHERE model IN ('res.partner', 'res.users') AND name = 'manager_id'")
        cls.env.invalidate_all()
        cls.env["ir.module.module"]._load_module_terms(["bf_org_chart_people"], ["fr_CA"], overwrite=True)
        cls.env.invalidate_all()
        cls.env.registry.clear_cache()

    def test_le_libelle_du_superieur_se_lit_dans_les_deux_langues(self):
        champ = self.env["res.partner"]._fields["manager_id"]
        fr = self.env["res.partner"].with_context(lang="fr_CA").env
        en = self.env["res.partner"].with_context(lang="en_US").env
        self.assertEqual(champ._description_string(fr), "Supérieur immédiat")
        self.assertEqual(champ._description_string(en), "Reports to")
