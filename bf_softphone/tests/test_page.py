"""Page Téléphone : l'action, son chemin, son menu et l'icône
que /scoped_app sert à l'application installée."""

import os

from odoo.modules.module import get_module_path
from odoo.tests import TransactionCase, tagged


@tagged("post_install", "-at_install")
class TestPageTelephone(TransactionCase):

    def test_action_sur_le_chemin_phone(self):
        action = self.env.ref("bf_softphone.phone_page_action")
        self.assertEqual(action.tag, "bf_softphone.phone_page")
        self.assertEqual(action.path, "phone")
        # Un seul porteur du chemin : un doublon ferait ouvrir l'autre.
        self.assertEqual(self.env["ir.actions.actions"].search_count([("path", "=", "phone")]), 1)

    def test_menu_reserve_aux_usagers_du_telephone(self):
        menu = self.env.ref("bf_softphone.phone_page_menu")
        self.assertEqual(menu.groups_id, self.env.ref("bf_softphone.group_softphone_user"))
        sans = self.env["res.users"].create({
            "name": "Sans téléphone", "login": "sans.tel.essai@essai.invalid",
            "groups_id": [(6, 0, [self.env.ref("base.group_user").id])]})
        visibles = self.env["ir.ui.menu"].with_user(sans)._visible_menu_ids()
        self.assertNotIn(menu.id, visibles)

    def test_icone_de_l_application(self):
        # /scoped_app prend static/description/icon.svg ; sans lui, l'appli
        # installée retombe sur l'icône d'Odoo.
        chemin = os.path.join(get_module_path("bf_softphone"), "static/description/icon.svg")
        self.assertTrue(os.path.isfile(chemin))
        with open(chemin, encoding="utf-8") as f:
            self.assertTrue(f.read(200).startswith("<svg"))

    def test_appli_hors_de_la_portee_d_odoo(self):
        # Sous /odoo, l'appli Odoo déjà installée couvre la page : Chrome
        # n'offre qu'elle. Le bouton vise /scoped_app/.
        chemin = os.path.join(get_module_path("bf_softphone"), "static/src/js/softphone_page.js")
        with open(chemin, encoding="utf-8") as f:
            source = f.read()
        self.assertIn("path=scoped_app/phone&", source)
        self.assertNotIn("path=odoo/", source)
