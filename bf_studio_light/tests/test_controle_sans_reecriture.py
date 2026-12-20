# -*- coding: utf-8 -*-
"""Le contrôle d'intégrité ne réécrit pas une vue injectée qui n'a pas changé.

``ir.ui.view.write`` vide le cache des gabarits de TOUS les workers, même quand
rien ne change. La tâche « Forge: integrity check » réécrivait chaque jour
chaque vue injectée, et chaque worker payait ensuite plus d'une seconde de plus
sur sa page suivante. Le contrôle valide toujours la vue combinée, et réécrit
dès qu'une valeur diffère.
"""
from odoo.tests.common import TransactionCase, tagged


@tagged("bf_studio_light", "post_install", "-at_install")
class TestControleSansReecriture(TransactionCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        partner_model = cls.env["ir.model"]._get("res.partner")
        cls.champ = cls.env["studio.light.field"].create({
            "label": "Signal essai",
            "name": "x_studio_signal_essai",
            "model_id": partner_model.id,
            "field_type": "char",
        })
        cls.injection = cls.env["studio.light.view.injection"].create({
            "name": "Injection essai",
            "studio_field_id": cls.champ.id,
            "model_id": partner_model.id,
            "view_type": "form",
            "target_field": "name",
            "position": "after",
        })

    def _signaux(self):
        return set(self.env.registry.cache_invalidated)

    def setUp(self):
        super().setUp()
        self.env.registry.cache_invalidated.clear()

    def test_controle_quotidien_sans_signal(self):
        self.assertTrue(self.injection.ir_view_id)
        # Levé par la création du champ en setUpClass ; le nettoyage de la
        # classe en a besoin pour recharger le registre, d'où la restauration.
        self.addCleanup(setattr, self.env.registry, "registry_invalidated", True)
        self.env.registry.registry_invalidated = False
        self.env["studio.light.field"]._ensure_all_provisioned()
        self.assertFalse(
            self._signaux(), "une vue inchangée ne doit vider aucun cache")
        self.assertFalse(self.env.registry.registry_invalidated)
        self.assertTrue(self.injection.active)
        self.assertFalse(self.injection.failed_count)

    def test_un_changement_reecrit_encore(self):
        vue = self.injection.ir_view_id
        vue.sudo().write({"priority": 42})
        self.env.registry.cache_invalidated.clear()
        self.env["studio.light.field"]._ensure_all_provisioned()
        self.assertEqual(vue.priority, 99, "l'écart doit être corrigé")
        self.assertIn("templates", self._signaux())

    def test_une_arch_retouchee_est_reposee(self):
        vue = self.injection.ir_view_id
        attendue = vue.arch_db
        vue.sudo().write({
            "arch": "<data><xpath expr=\"//field[@name='name']\" position=\"after\"/></data>"})
        self.env["studio.light.field"]._ensure_all_provisioned()
        self.assertEqual(vue.arch_db, attendue)

    def test_la_vue_combinee_est_toujours_validee(self):
        # Sans réécriture, la validation passe par _check_xml : une vue que la
        # vue parente ne peut plus porter doit encore compter un échec.
        vue = self.injection.ir_view_id
        appels = []
        origine = type(vue)._check_xml

        def espion(recs):
            appels.append(recs.ids)
            return origine(recs)

        self.patch(type(vue), "_check_xml", espion)
        self.env["studio.light.field"]._ensure_all_provisioned()
        self.assertIn([vue.id], appels)

    def test_une_vue_cassee_compte_un_echec(self):
        # La vue combinée ne se valide plus (parent modifié, par exemple) :
        # sans réécriture, l'échec doit quand même être compté.
        from odoo.exceptions import ValidationError

        def casse(recs):
            raise ValidationError("vue combinée invalide (essai de contrôle)")

        self.patch(type(self.injection.ir_view_id), "_check_xml", casse)
        self.env["studio.light.field"]._ensure_all_provisioned()
        self.assertEqual(self.injection.failed_count, 1)
        self.assertIn("essai de contrôle", self.injection.last_failure_message)


    def test_un_ecart_hors_arch_valide_encore_la_vue(self):
        # Seule la priorité diffère : l'écriture ne porte pas ``arch`` et ne
        # déclenche donc pas la contrainte ; la validation doit jouer quand même.
        from odoo.exceptions import ValidationError

        self.injection.ir_view_id.sudo().write({"priority": 42})

        def casse(recs):
            raise ValidationError("vue combinée invalide (essai de contrôle)")

        self.patch(type(self.injection.ir_view_id), "_check_xml", casse)
        self.env["studio.light.field"]._ensure_all_provisioned()
        self.assertEqual(self.injection.failed_count, 1)

@tagged("bf_studio_light", "post_install", "-at_install")
class TestSelectionsSansRechargement(TransactionCase):
    """Le contrôle ne réécrit pas les valeurs d'un champ sélection inchangé.

    Écrire une ligne de ``ir.model.fields.selection`` relance setup_models() :
    chaque worker recharge alors le registre entier.
    """

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.champ = cls.env["studio.light.field"].create({
            "label": "Palier essai",
            "name": "x_studio_palier_essai",
            "model_id": cls.env["ir.model"]._get("res.partner").id,
            "field_type": "selection",
            "selection_ids": [
                (0, 0, {"key": "or", "label": "Or", "sequence": 10}),
                (0, 0, {"key": "argent", "label": "Argent", "sequence": 20}),
            ],
        })

    def setUp(self):
        super().setUp()
        self.env.registry.registry_invalidated = False
        self.env.registry.cache_invalidated.clear()
        # Le nettoyage de la classe ne recharge le registre que si ce drapeau
        # est levé : sans lui, x_studio_palier_essai resterait déclaré sur
        # res.partner après l'annulation de sa colonne.
        self.addCleanup(setattr, self.env.registry, "registry_invalidated", True)

    def test_controle_sans_rechargement_du_registre(self):
        self.assertEqual(
            sorted(self.champ.ir_model_field_id.selection_ids.mapped("value")),
            ["argent", "or"])
        self.env["studio.light.field"]._ensure_all_provisioned()
        self.assertFalse(
            self.env.registry.registry_invalidated,
            "des valeurs inchangées ne doivent pas recharger le registre")

    def test_un_libelle_change_est_repose(self):
        ligne = self.champ.selection_ids.filtered(lambda s: s.key == "or")
        ligne.label = "Or massif"
        self.env.registry.registry_invalidated = False
        self.env["studio.light.field"]._ensure_all_provisioned()
        valeur = self.champ.ir_model_field_id.selection_ids.filtered(
            lambda s: s.value == "or")
        self.assertEqual(valeur.name, "Or massif")
        self.assertTrue(self.env.registry.registry_invalidated)

    def test_une_sequence_changee_est_reposee(self):
        ligne = self.champ.selection_ids.filtered(lambda s: s.key == "argent")
        ligne.sequence = 5
        self.env.registry.registry_invalidated = False
        self.env["studio.light.field"]._ensure_all_provisioned()
        valeur = self.champ.ir_model_field_id.selection_ids.filtered(
            lambda s: s.value == "argent")
        self.assertEqual(valeur.sequence, 5)
