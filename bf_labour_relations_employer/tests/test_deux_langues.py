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
    MODULE = "bf_labour_relations_employer"
    MODELES = ("bf.labour.posting", "bf.labour.committee", "bf.labour.obligation",
               "bf.labour.seniority.list")

    def test_libelle_d_un_champ(self):
        self.deux(self.libelle, "bf.labour.obligation", "legal_basis",
                  en="Legal basis", fr="Fondement")

    def test_etat_annule_d_un_affichage(self):
        # « Annulé » (affichage) et « Annulée » (rencontre) tombent sur « Cancelled » : le
        # catalogue garde le masculin de l'affichage.
        self.deux(self.choix, "bf.labour.posting", "state", "cancelled",
                  en="Cancelled", fr="Annulé")

    def test_nom_par_defaut_d_un_comite(self):
        # Était une chaîne nue, la même pour tous.
        for lang, attendu in (("en_US", "Labour relations committee"),
                              ("fr_CA", "Comité de relations de travail")):
            self.assertEqual(
                self.lire("bf.labour.committee", lang).default_get(["name"])["name"], attendu)

    def test_nom_du_traitement_planifie(self):
        cron = self.env.ref("bf_labour_relations_employer.cron_obligation_reminders")
        self.assertEqual(cron.with_context(lang="en_US").name,
                         "Labour Relations: obligation reminders")
        self.assertEqual(cron.with_context(lang="fr_CA").name,
                         "Relations de travail : rappels d'obligations")
