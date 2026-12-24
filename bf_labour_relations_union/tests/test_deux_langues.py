# -*- coding: utf-8 -*-
"""Le module se lit dans les deux langues.

🔴 Les autres essais ne prouvent que la SOURCE anglaise : un `fr_CA.po` vide ou
abîmé les laisserait tous passer. Ceux-ci effacent le fr_CA que la montée a posé
sur les libellés du module, rechargent le catalogue LIVRÉ, puis lisent chaque
texte en en_US et en fr_CA.
"""

from odoo.tests import TransactionCase, tagged


class DeuxLanguesCase(TransactionCase):
    MODULE = None
    MODELES = ()

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        # ⚠️ Jamais de `lang` posé sur `cls.env` : chaque essai lit avec `with_context`.
        cls.env["res.lang"]._activate_lang("fr_CA")
        cls.env["res.lang"]._activate_lang("en_US")
        cr = cls.env.cr
        cr.execute("UPDATE ir_model_fields SET field_description = field_description - 'fr_CA',"
                   " help = help - 'fr_CA' WHERE model = ANY(%s)", [list(cls.MODELES)])
        cr.execute("UPDATE ir_model_fields_selection s SET name = s.name - 'fr_CA'"
                   " FROM ir_model_fields f WHERE f.id = s.field_id AND f.model = ANY(%s)",
                   [list(cls.MODELES)])
        cls.env.invalidate_all()
        cls.env["ir.module.module"]._load_module_terms([cls.MODULE], ["fr_CA"], overwrite=True)
        cls.env.invalidate_all()
        cls.env.registry.clear_cache()

    def lire(self, modele, lang):
        return self.env[modele].with_context(lang=lang)

    def libelle(self, modele, champ, lang):
        m = self.lire(modele, lang)
        return m._fields[champ]._description_string(m.env)

    def aide(self, modele, champ, lang):
        m = self.lire(modele, lang)
        return m._fields[champ]._description_help(m.env)

    def choix(self, modele, champ, cle, lang):
        m = self.lire(modele, lang)
        return dict(m._fields[champ]._description_selection(m.env))[cle]

    def deux(self, fonction, *args, en, fr):
        self.assertEqual(fonction(*args, "en_US"), en)
        self.assertEqual(fonction(*args, "fr_CA"), fr)


@tagged("post_install", "-at_install")
class TestDeuxLangues(DeuxLanguesCase):
    MODULE = "bf_labour_relations_union"
    MODELES = ("bf.labour.assembly", "bf.labour.assembly.vote", "bf.labour.card",
               "bf.labour.delegate")

    def test_libelle_d_un_champ(self):
        self.deux(self.libelle, "bf.labour.assembly.vote", "majority_required",
                  en="Required majority (%)", fr="Majorité exigée (%)")

    def test_aide_corrigee_a_la_relecture(self):
        self.assertTrue(self.aide("bf.labour.assembly.vote", "majority_required", "en_US")
                        .endswith("the module does not hard-code it."))
        self.assertTrue(self.aide("bf.labour.assembly.vote", "majority_required", "fr_CA")
                        .endswith("pas dans le code."))

    def test_etat_annule_d_une_assemblee(self):
        self.deux(self.choix, "bf.labour.assembly", "state", "cancelled",
                  en="Cancelled", fr="Annulée")
