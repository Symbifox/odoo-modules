from odoo.tests import TransactionCase, tagged


@tagged("post_install", "-at_install")
class TestMenuHebergement(TransactionCase):

    def test_la_porte_hebergement_ouvre_l_echeancier(self):
        menu = self.env.ref("bf_echeancier_hosting.menu_echeancier_hebergement")
        self.assertEqual(menu.parent_id, self.env.ref("hosting_management.hosting_menu_maintenance"))
        self.assertEqual(menu.action, self.env.ref("bf_echeancier.action_echeancier"))
        # La première du sous-menu Maintenance : c'est la vue d'ensemble.
        freres = menu.parent_id.child_id.sorted("sequence")
        self.assertEqual(freres[:1], menu)
