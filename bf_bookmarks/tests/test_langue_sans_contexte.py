"""Un dossier racine créé par un appel sans langue (l'extension, en XML-RPC par clé) porte le nom
de la langue de la société, plus l'anglais de la source."""
from odoo.tests import TransactionCase, tagged

from odoo.addons.bf_bookmarks.models.bookmark_folder import browser_root_name


@tagged("post_install", "-at_install")
class TestLangueSansContexte(TransactionCase):

    def test_le_nom_d_une_racine_suit_la_langue_de_la_societe(self):
        self.env["res.lang"]._activate_lang("fr_CA")
        self.env["ir.module.module"]._load_module_terms(["bf_bookmarks"], ["fr_CA"], overwrite=True)
        self.env.company.partner_id.lang = "fr_CA"
        self.assertEqual(browser_root_name(self.env(context={}), "toolbar"), "Barre de favoris")
        self.assertEqual(browser_root_name(self.env(context={"lang": "fr_CA"}), "toolbar"), "Barre de favoris")
