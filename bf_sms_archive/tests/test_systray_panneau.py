"""Le bouton SMS de la barre système : panneau ou pleine page.

Trois étages se vérifient séparément, parce qu'ils peuvent mentir chacun de
leur côté : ce que le serveur rend au bouton, ce que le formulaire de réglages
AFFICHE, et ce que le paquet d'actifs CHARGE.
"""

import inspect
import os
import re

from odoo.modules.module import get_module_path
from odoo.tests import TransactionCase, new_test_user, tagged


@tagged("post_install", "-at_install")
class TestSmsSystrayConfig(TransactionCase):

    def _icp(self):
        return self.env["ir.config_parameter"].sudo()

    def _cfg(self, env=None):
        return (env or self.env)["sms.archive.thread"].systray_config()

    # ------------------------------------------------------------------
    # Ce que le serveur rend au bouton
    # ------------------------------------------------------------------

    def test_defaults_when_nothing_is_configured(self):
        """Une base qui n'a jamais ouvert les réglages ouvre en panneau."""
        self._icp().search(
            [("key", "=like", "bf_sms_archive.systray_%")]).unlink()
        self.assertEqual(self._cfg(),
                         {"mode": "panneau", "width_pct": 85, "height_pct": 85})

    def test_a_stored_choice_is_returned(self):
        self._icp().set_param("bf_sms_archive.systray_mode", "page")
        self._icp().set_param("bf_sms_archive.systray_width_pct", "60")
        self._icp().set_param("bf_sms_archive.systray_height_pct", "70")
        self.assertEqual(self._cfg(),
                         {"mode": "page", "width_pct": 60, "height_pct": 70})

    def test_an_impossible_mode_falls_back_instead_of_breaking(self):
        # Une valeur écrite à la main ne doit pas rendre le bouton inerte :
        # le JS ne connaît que deux modes.
        self._icp().set_param("bf_sms_archive.systray_mode", "plein-ecran")
        self.assertEqual(self._cfg()["mode"], "panneau")

    def test_sizes_are_clamped_both_ways(self):
        for stored, expected in (("5", 40), ("400", 100), ("", 85), ("0", 85),
                                 ("quatre-vingts", 85), ("40", 40),
                                 ("100", 100), ("70", 70)):
            self._icp().set_param("bf_sms_archive.systray_width_pct", stored)
            self._icp().set_param("bf_sms_archive.systray_height_pct", stored)
            cfg = self._cfg()
            self.assertEqual(cfg["width_pct"], expected,
                             f"largeur stockée {stored!r}")
            self.assertEqual(cfg["height_pct"], expected,
                             f"hauteur stockée {stored!r}")

    def test_the_email_settings_are_not_read(self):
        """Les deux boutons se règlent à part : régler celui des courriels ne
        change rien à celui des SMS."""
        self._icp().search(
            [("key", "=like", "bf_sms_archive.systray_%")]).unlink()
        self._icp().set_param("bf_email_systray.mode", "page")
        self._icp().set_param("bf_email_systray.width_pct", "50")
        self.assertEqual(self._cfg(),
                         {"mode": "panneau", "width_pct": 85, "height_pct": 85})

    def test_a_plain_sms_user_can_read_it(self):
        """Le bouton l'appelle au nom de l'usager : un usager SMS sans aucun
        droit sur les paramètres doit le lire."""
        self._icp().set_param("bf_sms_archive.systray_mode", "page")
        sms_user = new_test_user(
            self.env, login="sms_systray_essai",
            groups="base.group_user,bf_sms_archive.group_sms_user")
        self.assertEqual(self._cfg(self.env(user=sms_user))["mode"], "page")

    # ------------------------------------------------------------------
    # L'aller-retour par le formulaire de réglages
    # ------------------------------------------------------------------

    def test_set_values_saves_the_systray_choice(self):
        """``set_values`` du module appelle l'écriture du bouton. Lu dans la
        source : jouer ``set_values()`` réveillerait les réglages de tous les
        modules installés, et rien ne les isole de façon fiable."""
        from odoo.addons.bf_sms_archive.models.res_config_settings import (
            ResConfigSettings,
        )
        source = inspect.getsource(ResConfigSettings.set_values)
        self.assertIn("super().set_values()", source)
        self.assertIn("self._bf_sms_systray_save()", source)

    def test_settings_round_trip(self):
        settings = self.env["res.config.settings"].create({
            "bf_sms_systray_mode": "page",
            "bf_sms_systray_width_pct": 55,
            "bf_sms_systray_height_pct": 90,
        })
        settings._bf_sms_systray_save()
        self.assertEqual(self._cfg(),
                         {"mode": "page", "width_pct": 55, "height_pct": 90})
        values = self.env["res.config.settings"].get_values()
        self.assertEqual(values["bf_sms_systray_mode"], "page")
        self.assertEqual(values["bf_sms_systray_width_pct"], 55)
        self.assertEqual(values["bf_sms_systray_height_pct"], 90)

    def test_an_absurd_size_is_bounded_at_write_time(self):
        """Borner à la lecture ne suffit pas : le formulaire réafficherait la
        valeur aberrante telle quelle."""
        settings = self.env["res.config.settings"].create({
            "bf_sms_systray_mode": "panneau",
            "bf_sms_systray_width_pct": 5,
            "bf_sms_systray_height_pct": 999,
        })
        settings._bf_sms_systray_save()
        self.assertEqual(
            self._icp().get_param("bf_sms_archive.systray_width_pct"), "40")
        self.assertEqual(
            self._icp().get_param("bf_sms_archive.systray_height_pct"), "100")

    def test_saving_other_sms_settings_keeps_the_systray_choice(self):
        """Le formulaire se crée avec les valeurs lues : enregistrer les
        identifiants VoIP.ms ne remet pas le bouton à son défaut."""
        self._icp().set_param("bf_sms_archive.systray_mode", "page")
        self._icp().set_param("bf_sms_archive.systray_width_pct", "60")
        values = self.env["res.config.settings"].default_get(
            list(self.env["res.config.settings"]._fields))
        values["bf_sms_public_base_url"] = "https://exemple.invalid"
        self.env["res.config.settings"].create(values)._bf_sms_systray_save()
        cfg = self._cfg()
        self.assertEqual(cfg["mode"], "page")
        self.assertEqual(cfg["width_pct"], 60)

    # ------------------------------------------------------------------
    # Ce que l'écran montre vraiment
    # ------------------------------------------------------------------

    def test_the_settings_form_actually_shows_the_fields(self):
        # Le bloc SMS est réservé aux gestionnaires SMS : lu par le
        # superutilisateur des essais, il serait retiré de l'arch.
        manager = new_test_user(
            self.env, login="sms_settings_essai",
            groups="base.group_user,base.group_system,"
                   "bf_sms_archive.group_sms_manager")
        arch = self.env["res.config.settings"].with_user(manager).get_view(
            self.env.ref("base.res_config_settings_view_form").id,
            "form")["arch"]
        for field in ("bf_sms_systray_mode",
                      "bf_sms_systray_width_pct",
                      "bf_sms_systray_height_pct"):
            self.assertIn(f'name="{field}"', arch,
                          f"{field} absent du formulaire de réglages")

    def test_the_asset_bundle_carries_the_panel(self):
        bundle = self.env["ir.qweb"]._get_asset_bundle(
            "web.assets_backend", assets_params={})
        urls = [f.url for f in bundle.javascripts]
        for path in ("bf_sms_archive/static/src/systray/sms_panel.js",
                     "bf_sms_archive/static/src/systray/sms_systray.js"):
            self.assertTrue(any(path in u for u in urls),
                            f"{path} absent du paquet d'actifs")
        self.assertTrue(
            any("bf_sms_archive/static/src/systray/sms_systray.scss" in f.url
                for f in bundle.stylesheets),
            "la feuille du panneau n'est pas dans le paquet d'actifs")

    # ------------------------------------------------------------------
    # Ce que le fichier JS doit garder
    # ------------------------------------------------------------------

    def _js(self, *parts):
        path = os.path.join(get_module_path("bf_sms_archive"),
                            "static", "src", *parts)
        with open(path, encoding="utf-8") as fh:
            return fh.read()

    def test_the_button_still_awaits_nothing_at_start(self):
        """Un `await` dans le onWillStart du bouton retiendrait tout
        le client web le temps d'un aller-retour (sur un lien lent, des
        secondes)."""
        src = self._js("systray", "sms_systray.js")
        body = re.search(r"onWillStart\((.*?)\n        \}\);", src, re.DOTALL)
        self.assertTrue(body, "onWillStart introuvable dans sms_systray.js")
        self.assertNotIn("await", body.group(1))
        self.assertNotIn("async", body.group(1))

    def test_the_panel_keys_are_its_own_and_per_user(self):
        """Une préférence partagée avec le bouton Courriels réglerait l'un
        en réglant l'autre ; une préférence sans l'usager passerait d'une
        personne à l'autre sur un poste partagé."""
        blob = self._js("systray", "sms_panel.js") + \
            self._js("systray", "sms_systray.js")
        self.assertIn("`bf_sms_systray_panel:${user.userId}`", blob)
        self.assertIn("`bf_sms_systray_mode:${user.userId}`", blob)
        self.assertNotIn("bf_email_systray", re.sub(r"//.*", "", blob))

    def test_drafts_are_per_user_and_old_ones_purged(self):
        """Sur un poste partagé, le texto non envoyé d'une personne ne
        s'affiche pas à la suivante, et les brouillons d'avant, qui ne disent
        pas à qui ils sont, sont retirés."""
        src = self._js("messenger", "messenger.js")
        self.assertIn("`bf_sms_draft_${user.userId}_${id}`", src)
        self.assertNotIn('"bf_sms_draft_" + id', src)
        self.assertIn("this._purgeUnscopedDrafts();", src)
        self.assertIn(r"/^bf_sms_draft_\d+$/", src)

    def test_the_draft_is_saved_while_typing(self):
        """Le brouillon d'un fil se garde à chaque frappe : c'est ce qui rend
        la fermeture du panneau sans perte. `onComposeInput` existait en
        double, la seconde écrasait la première : le brouillon ne se gardait
        qu'en changeant de fil. Il se range sous le fil affiché, jamais pendant
        le chargement d'un autre."""
        src = self._js("messenger", "messenger.js")
        defs = re.findall(r"^    onComposeInput\(ev\) \{(.*?)^    \}", src,
                          re.DOTALL | re.MULTILINE)
        self.assertEqual(len(defs), 1, "onComposeInput est défini plusieurs fois")
        self.assertIn("this._saveDraft(this.state.activeThread?.id", defs[0])
        self.assertIn("if (this.state.loadingConv)", defs[0])
        xml = self._js("messenger", "messenger.xml")
        self.assertRegex(xml, r'o_sms_input"[^>]*t-on-input="onComposeInput"')
        self.assertIn("this.state.composeBody = ev.target.value", defs[0])
