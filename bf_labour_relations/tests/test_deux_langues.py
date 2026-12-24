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
    MODULE = "bf_labour_relations"
    MODELES = ("bf.labour.unit", "bf.labour.dues.rule", "bf.labour.dues.remittance",
               "bf.labour.dues.remittance.line", "bf.labour.grievance", "bf.labour.agreement",
               "hr.employee")

    def test_libelle_d_un_champ(self):
        self.deux(self.libelle, "bf.labour.unit", "certificate_date",
                  en="Certification date", fr="Date d'accréditation")

    def test_etat_remise_distinct_du_nom(self):
        # « Remise » nommait à la fois le modèle et l'état : l'anglais les sépare.
        self.deux(self.choix, "bf.labour.dues.remittance", "state", "remitted",
                  en="Remitted", fr="Remise")
        self.deux(self.libelle, "bf.labour.dues.remittance.line", "remittance_id",
                  en="Remittance", fr="Remise")

    def test_nom_par_defaut_d_une_regle_de_cotisation(self):
        # Était une chaîne nue (`default="Cotisation régulière"`), la même pour tous.
        for lang, attendu in (("en_US", "Regular dues"), ("fr_CA", "Cotisation régulière")):
            self.assertEqual(
                self.lire("bf.labour.dues.rule", lang).default_get(["name"])["name"], attendu)

    def test_numero_provisoire_d_un_grief(self):
        for lang, attendu in (("en_US", "New"), ("fr_CA", "Nouveau")):
            self.assertEqual(
                self.lire("bf.labour.grievance", lang).default_get(["name"])["name"], attendu)

    def test_message_de_contrainte(self):
        from odoo.exceptions import ValidationError
        societe = self.env["res.company"].create({"name": "Société d'essai des langues"})
        syndicat = self.env["bf.labour.union"].create({"name": "Syndicat d'essai des langues"})
        for lang, debut in (("en_US", "A certified unit carries its certification date"),
                            ("fr_CA", "Une unité accréditée porte la date de son accréditation")):
            with self.assertRaises(ValidationError) as refus, self.env.cr.savepoint():
                self.lire("bf.labour.unit", lang).create({
                    "name": f"Unité {lang}", "company_id": societe.id, "union_id": syndicat.id,
                    "state": "certified",
                })
            self.assertTrue(str(refus.exception).startswith(debut), str(refus.exception))

    def test_titres_d_action_ecrits_en_python(self):
        # Relecture adverse 1 : ces titres étaient des chaînes nues, anglaises pour tous.
        societe = self.env["res.company"].create({"name": "Société d'essai des titres"})
        syndicat = self.env["bf.labour.union"].create({"name": "Syndicat d'essai des titres"})
        unite = self.env["bf.labour.unit"].create({
            "name": "Unité d'essai des titres", "company_id": societe.id, "union_id": syndicat.id,
        })
        for lang, griefs, personnes, unites in (
                ("en_US", "Grievances", "People in the unit", "Bargaining units"),
                ("fr_CA", "Griefs", "Personnes rattachées", "Unités de négociation")):
            u = unite.with_context(lang=lang)
            self.assertEqual(u.action_open_grievances()["name"], griefs)
            self.assertEqual(u.action_open_memberships()["name"], personnes)
            self.assertEqual(syndicat.with_context(lang=lang).action_open_units()["name"], unites)
        employe = self.env["hr.employee"].create({"name": "Employé d'essai des titres"})
        self.assertEqual(employe.with_context(lang="fr_CA").action_open_labour_memberships()["name"],
                         "Appartenances syndicales")
        # Relecture adverse 2 : le compteur ne porte pas le libellé de la liste.
        self.deux(self.libelle, "hr.employee", "labour_membership_count",
                  en="Unit membership count", fr="Appartenances")
        self.deux(self.libelle, "hr.employee", "labour_membership_ids",
                  en="Unit memberships", fr="Appartenances syndicales")

    def test_fin_d_une_convention_et_lien_a_l_unite(self):
        self.deux(self.libelle, "bf.labour.agreement", "date_end", en="Expiry date", fr="Échéance")
        self.deux(self.libelle, "bf.labour.dues.remittance.line", "membership_id",
                  en="Unit membership", fr="Appartenance")
