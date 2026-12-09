"""Langue de la fiche Policy et des profils de clé live (18.0.1.4.1).

La source était française et le module n'avait aucun catalogue : un usager réglé
en anglais lisait « Client OIDC de la clé live ». La source est maintenant
anglaise et le français vit dans `i18n/fr_CA.po`.
"""

from odoo.exceptions import AccessError
from odoo.tests import TransactionCase, tagged


@tagged("post_install", "-at_install")
class TestLangue(TransactionCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.env["res.lang"]._activate_lang("fr_CA")
        cls.env["ir.module.module"]._load_module_terms(["bf_policy_live"], ["fr_CA"], overwrite=True)

    def _libelle(self, lang, modele, champ):
        return self.env["ir.model.fields"].with_context(lang=lang)._get(modele, champ).field_description

    def test_libelles_de_la_fiche_policy(self):
        attendus = {
            "live_oidc_client_id": ("Live key OIDC client", "Client OIDC de la clé live"),
            "live_oidc_issuer": ("Live key OIDC issuer", "Émetteur OIDC de la clé live"),
            "live_allowed_groups": ("Groups allowed on the live key", "Groupes admis sur la clé live"),
            "live_vault_url": ("Vault (Vaultwarden)", "Coffre (Vaultwarden)"),
        }
        for champ, (en, fr) in attendus.items():
            self.assertEqual(self._libelle("en_US", "bf.policy.org", champ), en)
            self.assertEqual(self._libelle("fr_CA", "bf.policy.org", champ), fr)

    def test_menu_et_vue(self):
        menu = self.env.ref("bf_policy_live.menu_bf_policy_live_profile")
        self.assertEqual(menu.with_context(lang="en_US").name, "Live key profiles")
        self.assertEqual(menu.with_context(lang="fr_CA").name, "Profils de clé live")
        vue = self.env.ref("bf_policy_live.view_bf_policy_live_profile_form")
        self.assertIn("Re-pin the account", vue.with_context(lang="en_US").arch_db)
        self.assertIn("Réépingler le compte", vue.with_context(lang="fr_CA").arch_db)
        self.assertNotIn("Réépingler", vue.with_context(lang="en_US").arch_db)

    def test_message_dans_la_langue_de_qui_lit(self):
        for lang, attendu in (("en_US", "can only be created by the live key"),
                              ("fr_CA", "ne se crée que par la clé live")):
            with self.assertRaisesRegex(AccessError, attendu):
                # Administrateur et non superutilisateur : la garde vise `env.su`.
                self.env["bf.policy.live.profile"].with_user(
                    self.env.ref("base.user_admin")).with_context(lang=lang).create(
                    {"user_id": self.env.user.id})
