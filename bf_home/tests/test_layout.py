# -*- coding: utf-8 -*-
"""Disposition de l'accueil par usager.

Ce que l'écran promet, et que ces essais tiennent :

* chacun range et masque ses blocs sans toucher ceux des autres ;
* un administrateur pose un défaut, qui vaut pour tout compte sans disposition
  à lui, et n'écrase jamais celle qu'un usager s'est faite ;
* un bloc que la disposition ne nomme pas (module installé depuis) apparaît,
  à sa place d'origine, après les blocs rangés ;
* une clé finit dans un sélecteur CSS : rien qui puisse en sortir n'est gardé ;
* chaque clé du catalogue existe vraiment à l'écran (sinon l'éditeur proposerait
  de ranger un bloc que rien ne porte, et le rangement ne ferait rien).
"""
import re

from odoo.exceptions import AccessError, ValidationError
from odoo.tests import TransactionCase, new_test_user, tagged

from odoo.addons.bf_home.models.bf_home_layout import MAX_BLOCKS, clean_blocks


@tagged("post_install", "-at_install")
class TestDispositionAccueil(TransactionCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.env["bf.home.layout"].sudo().search([]).unlink()
        cls.alice = new_test_user(cls.env, login="bfh_alice", groups="base.group_user")
        cls.bob = new_test_user(cls.env, login="bfh_bob", groups="base.group_user")
        cls.admin = new_test_user(cls.env, login="bfh_admin",
                                  groups="base.group_user,base.group_system")

    def home(self, user):
        return self.env["bf.home"].with_user(user)

    def keys(self, layout):
        return [b["key"] for b in layout["blocks"]]

    # ------------------------------------------------------------- lecture
    def test_sans_disposition_l_ordre_du_module(self):
        lay = self.home(self.alice).get_home_layout()
        self.assertEqual(lay["source"], "module")
        self.assertEqual(self.keys(lay), [c["key"] for c in lay["catalogue"]])
        # Rien de masqué, sauf ce que le catalogue offre sans l'imposer (les widgets).
        self.assertEqual([b["hidden"] for b in lay["blocks"]],
                         [bool(c.get("hidden")) for c in lay["catalogue"]])
        self.assertFalse(lay["can_set_default"])
        self.assertTrue(self.home(self.admin).get_home_layout()["can_set_default"])

    # ----------------------------------------------------------- écriture
    def test_chacun_sa_disposition(self):
        cat = [c["key"] for c in self.home(self.alice).get_home_layout()["catalogue"]]
        voulu = [{"key": cat[3], "hidden": False}, {"key": cat[0], "hidden": True}]
        lay = self.home(self.alice).save_home_layout(voulu)
        self.assertEqual(lay["source"], "user")
        # Les deux rangés d'abord, dans cet ordre, puis le reste du catalogue.
        self.assertEqual(self.keys(lay)[:2], [cat[3], cat[0]])
        self.assertTrue(lay["blocks"][1]["hidden"])
        self.assertCountEqual(self.keys(lay), cat)
        # Bob n'en sait rien.
        self.assertEqual(self.home(self.bob).get_home_layout()["source"], "module")

    def test_cle_inconnue_gardee(self):
        """Un bloc de satellite que l'usager ne voit pas aujourd'hui garde sa place."""
        lay = self.home(self.alice).save_home_layout(
            [{"key": "band_next", "hidden": True}, {"key": "band_today"}])
        self.assertEqual(self.keys(lay)[:2], ["band_next", "band_today"])
        self.assertTrue(lay["blocks"][0]["hidden"])

    def test_bloc_neuf_apparait_apres_les_ranges(self):
        Layout = self.env["bf.home.layout"].sudo()
        Layout.create({"user_id": self.alice.id,
                       "blocks": [{"key": "tile_revenue", "hidden": False}]})
        lay = self.home(self.alice).get_home_layout()
        self.assertEqual(self.keys(lay)[0], "tile_revenue")
        self.assertIn("band_today", self.keys(lay))

    def test_reinitialiser(self):
        self.home(self.alice).save_home_layout([{"key": "tile_revenue"}])
        lay = self.home(self.alice).reset_home_layout()
        self.assertEqual(lay["source"], "module")
        self.assertFalse(self.env["bf.home.layout"].sudo().search(
            [("user_id", "=", self.alice.id)]))

    # ------------------------------------------------------------- défaut
    def test_defaut_de_l_administrateur(self):
        self.home(self.admin).save_default_home_layout(
            [{"key": "tile_revenue"}, {"key": "band_risk", "hidden": True}])
        lay = self.home(self.bob).get_home_layout()
        self.assertEqual(lay["source"], "default")
        self.assertTrue(lay["has_default"])
        self.assertEqual(self.keys(lay)[:2], ["tile_revenue", "band_risk"])
        # La disposition d'Alice l'emporte sur le défaut, et le défaut ne l'écrase pas.
        self.home(self.alice).save_home_layout([{"key": "band_money"}])
        self.home(self.admin).save_default_home_layout([{"key": "band_them"}])
        self.assertEqual(self.keys(self.home(self.alice).get_home_layout())[0], "band_money")
        # Réinitialiser ramène Alice au défaut, pas à l'ordre du module.
        lay = self.home(self.alice).reset_home_layout()
        self.assertEqual((lay["source"], self.keys(lay)[0]), ("default", "band_them"))
        # Vide, il est retiré.
        self.home(self.admin).save_default_home_layout([])
        self.assertEqual(self.home(self.bob).get_home_layout()["source"], "module")

    def test_un_seul_defaut(self):
        self.home(self.admin).save_default_home_layout([{"key": "tile_revenue"}])
        self.home(self.admin).save_default_home_layout([{"key": "band_risk"}])
        self.assertEqual(self.env["bf.home.layout"].sudo().search_count(
            [("user_id", "=", False)]), 1)

    # --------------------------------------------------------------- droits
    def test_seul_un_administrateur_pose_le_defaut(self):
        with self.assertRaises(AccessError):
            self.home(self.alice).save_default_home_layout([{"key": "tile_revenue"}])

    def test_pas_d_ecriture_directe_chez_un_autre(self):
        """L'écriture passe par bf.home, sur la ligne de l'appelant ; l'ORM direct est fermé."""
        self.home(self.bob).save_home_layout([{"key": "band_risk"}])
        de_bob = self.env["bf.home.layout"].sudo().search([("user_id", "=", self.bob.id)])
        Layout = self.env["bf.home.layout"].with_user(self.alice)
        with self.assertRaises(AccessError):
            de_bob.with_user(self.alice).write({"blocks": []})
        with self.assertRaises(AccessError):
            Layout.create({"user_id": self.bob.id, "blocks": []})
        # Et Alice ne lit pas celle de Bob.
        self.assertFalse(Layout.search([("user_id", "=", self.bob.id)]))

    # ---------------------------------------------------------- validation
    def test_cles_hors_motif_refusees(self):
        for mauvais in ('a"]{}body{display:none', "Band", "", "x" * 65, "a b", None, 3):
            with self.subTest(cle=mauvais), self.assertRaises(ValidationError):
                clean_blocks([{"key": mauvais}])
        for forme in ("band_today", {"key": "band_today"}, [["band_today"]]):
            with self.subTest(forme=forme), self.assertRaises(ValidationError):
                clean_blocks(forme)
        with self.assertRaises(ValidationError):
            clean_blocks([{"key": "k%d" % i} for i in range(MAX_BLOCKS + 1)])

    def test_doublons_ecartes(self):
        self.assertEqual(clean_blocks([{"key": "a"}, {"key": "a", "hidden": True}]),
                         [{"key": "a", "hidden": False}])

    # ------------------------------------------------ catalogue et écran
    def test_chaque_cle_du_catalogue_existe_a_l_ecran(self):
        """Une clé que rien ne porte serait un bloc rangeable qui ne bouge jamais."""
        from odoo.modules.module import get_module_path

        base = get_module_path("bf_home")
        with open("%s/static/src/xml/bf_dashboard.xml" % base, encoding="utf-8") as fh:
            tuiles = set(re.findall(r'data-bfh-key="([a-z0-9_.-]+)"', fh.read()))
        # Les tuiles des satellites installés, posées par xpath dans le même gabarit.
        import glob

        from odoo.addons.bf_home.models.bf_home_widgets import WIDGET_MODELS
        satellites = set()
        for module in self.env["ir.module.module"].search(
                [("state", "=", "installed")]).mapped("name"):
            chemin = get_module_path(module, display_warning=False)
            if not chemin or module == "bf_home":
                continue
            for xml in glob.glob("%s/static/src/**/*.xml" % chemin, recursive=True):
                with open(xml, encoding="utf-8") as fh:
                    texte = fh.read()
                if "bf_dashboard.Dashboard" in texte:
                    satellites |= set(re.findall(r'data-bfh-key="([a-z0-9_.-]+)"', texte))
            # Les bandes que les satellites ajoutent à get_home_data (bf_echeancier).
            for py in glob.glob("%s/models/*.py" % chemin):
                with open(py, encoding="utf-8") as fh:
                    texte = fh.read()
                if '_inherit = "bf.home"' in texte:
                    satellites |= {"band_" + k for k in re.findall(r'"key": "([a-z_]+)", "title"', texte)}
                    # Les widgets qu'un satellite ajoute (bf_work_hours_home), rendus par
                    # une forme de home.xml : la clé est un littéral de son module.
                    satellites |= {k for k in re.findall(r'"(widget_[a-z_]+)"', texte)
                                   if k not in WIDGET_MODELS}
        with open("%s/static/src/xml/home.xml" % base, encoding="utf-8") as fh:
            accueil = fh.read()
        self.assertIn("t-att-data-bfh-key=\"'band_' + band.key\"", accueil)
        self.assertIn('t-att-data-bfh-key="panel.key"', accueil)
        # Les bandes et panneaux tirent leur clé des données : on lit le code
        # qui les pose plutôt qu'un rendu, qui dépend de ce que la base contient.
        with open("%s/models/bf_home.py" % base, encoding="utf-8") as fh:
            code = fh.read()
        with open("%s/models/bf_home_widgets.py" % base, encoding="utf-8") as fh:
            widgets = set(re.findall(r'"key": "(widget_[a-z_]+)"', fh.read()))
        # Un widget n'est offert que là où son modèle existe.
        self.assertEqual(widgets, set(WIDGET_MODELS))
        widgets = {k for k in widgets
                   if not WIDGET_MODELS[k] or self.env["bf.home"]._has(*WIDGET_MODELS[k])}
        self.assertIn('t-att-data-bfh-key="w.key"', accueil)
        bandes = {"band_" + k for k in re.findall(r'\{"key": "([a-z_]+)", "title"', code)}
        panneaux = set(re.findall(r'"key": "(panel_[a-z_]+)"', code))
        portees = tuiles | bandes | panneaux | satellites | widgets
        for c in self.env["bf.home"].get_home_layout()["catalogue"]:
            self.assertIn(c["key"], portees, "%s n'est porté par aucun bloc de l'écran" % c["key"])
        # Et l'inverse : un bloc de bf_home que le catalogue ne nomme pas
        # n'aurait pas de libellé traduit dans l'éditeur.
        nommees = {c["key"] for c in self.env["bf.home"]._home_catalogue()}
        self.assertEqual(portees - nommees, set())

    def test_tuiles_des_satellites_a_leur_place_d_origine(self):
        """Une tuile de satellite non rangée garde sa place, pas la fin de l'écran.

        Défaut trouvé en relecture : sans clé ni place au catalogue, les sept
        tuiles des satellites tombaient toutes sous les tableaux pleine largeur.
        """
        cles = [c["key"] for c in self.env["bf.home"]._home_catalogue()]
        installes = set(self.env["ir.module.module"].search(
            [("state", "=", "installed")]).mapped("name"))
        for module, cle, apres in (
                ("bf_cx_dashboard", "tile_cx", "tile_overdue_activities"),
                ("bf_hour_bank_dashboard", "tile_hour_bank", "tile_privacy"),
                ("bf_hosting_patch", "tile_hosting_patch", "tile_hosting"),
                ("bf_echeancier", "band_next", "band_risk")):
            if module not in installes:
                self.assertNotIn(cle, cles, "%s proposé sans son module" % cle)
                continue
            self.assertLess(cles.index(apres), cles.index(cle))
            self.assertLess(cles.index(cle), cles.index("tile_reconciliation_accounts"))
            if cle.startswith("band_"):
                self.assertLess(cles.index(cle), cles.index("panel_meetings"))

    def test_un_compte_portail_n_a_pas_de_disposition(self):
        portail = new_test_user(self.env, login="bfh_portail", groups="base.group_portal")
        with self.assertRaises(AccessError):
            self.home(portail).save_home_layout([{"key": "band_today"}])


@tagged("post_install", "-at_install")
class TestStylesCompilent(TransactionCase):
    """Une erreur Sass dans home.scss ne lève rien côté Python, et coûte tout le backend.

    Vu au banc le 2026-12-08 : ``width: min(420px, 100vw)`` est lu par libsass comme
    SA fonction ``min()``, qui refuse de comparer des px et des vw. La compilation
    du paquet ``web.assets_web`` échouait en entier ; Odoo servait l'ancienne
    feuille, et l'écran s'affichait en vrac sans une ligne d'erreur dans la suite.
    """

    def test_le_paquet_du_backend_compile(self):
        # css() rend la pièce jointe déjà bâtie pour la même version sans rien
        # compiler, et une compilation en échec en laisse une aussi : sans ce
        # ménage, une feuille cassée puis servie une fois passerait au vert.
        # Dans la transaction de l'essai, donc défait à la fin.
        self.env["ir.attachment"].sudo().search(
            [("url", "=like", "/web/assets/%/web.assets_web%")]).unlink()
        bundle = self.env["ir.qweb"]._get_asset_bundle("web.assets_web", js=False)
        bundle.css()
        # Toute erreur du paquet, d'où qu'elle vienne : le message d'Odoo liste
        # tous les fichiers SCSS, donc on ne peut pas trier par module, et une
        # erreur ailleurs casse l'accueil exactement de la même façon.
        self.assertFalse(bundle.css_errors, "\n".join(bundle.css_errors)[:2000])
