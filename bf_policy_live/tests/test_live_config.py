"""Configuration publique de la clé générique (18.0.1.4.0).

La clé publiée sur le site de Blue Fox OS ne connaît aucune organisation : la
personne tape un domaine, la clé lit https://<domaine>/bfos-live.json. Ce qui
est gardé ici :

- le contrat : schéma, en-tête `x-bf-live-version`, adresses Odoo sur l'hôte
  même qui répond (la clé refuse une adresse Odoo hors du domaine tapé) ;
- 404 tant que la clé live n'est pas configurée (émetteur, client, URL
  Authentik, groupes), et une adresse en http n'est jamais servie ;
- rien de secret : ni clé de séquestre, ni jeton, ni secret de client.
"""
import json

from odoo.tests import HttpCase, TransactionCase, tagged

from .test_live_profile import _HOST, _Base

_URL = "/bfos-live.json"
_LIVE = {
    "live_oidc_client_id": "blue-fox-os-live",
    "live_oidc_issuer": "https://auth.live.example.test/application/o/blue-fox-os-live/",
    "live_allowed_groups": "Clé live, Direction",
    "live_vault_url": "https://vault.live.example.test",
    "authentik_device_url": "https://auth.live.example.test/application/o/device/",
    "authentik_token_url": "https://auth.live.example.test/application/o/token/",
    "nextcloud_url": "https://nuage.live.example.test/",
    "tenant_name": "Live Test",
    "slug": "live",
    "accent_color": "#1F5D4A",
    "locale": "en_CA.UTF-8",
    "timezone": "America/Toronto",
}


@tagged("post_install", "-at_install")
class TestLiveConfig(_Base, HttpCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls._setup_data()

    def _get(self):
        self.env.flush_all()
        return self.url_open(_URL, headers={"Host": _HOST})

    def test_configuration_servie(self):
        self.org.write(_LIVE)
        r = self._get()
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.headers.get("x-bf-live-version"), "1")
        self.assertIn("no-store", r.headers.get("Cache-Control", ""))
        d = r.json()
        self.assertEqual(d["schema"], "bfos-live/v1")
        self.assertEqual((d["organisation"], d["domaine"]), ("Live Test", _HOST))
        live = d["live"]
        self.assertEqual(live["issuer"], _LIVE["live_oidc_issuer"])
        self.assertEqual(live["client_id"], "blue-fox-os-live")
        self.assertEqual(live["allowed_groups"], ["Clé live", "Direction"])
        self.assertEqual(live["revoke_url"], "https://auth.live.example.test/application/o/revoke/")
        self.assertTrue(live["require_mfa"])
        for cle, chemin in (("policy_url", "/api/v1/policy/me"),
                            ("profile_key_url", "/api/v1/policy/live/profile-key"),
                            ("login_link_url", "/api/v1/policy/live/login-link")):
            self.assertEqual(live[cle], f"https://{_HOST}{chemin}")
        self.assertEqual((live["langue"], live["timezone"]), ("en", "America/Toronto"))
        t = d["tenant"]
        self.assertEqual(t["services"]["nextcloud"]["url"], "https://nuage.live.example.test")
        self.assertEqual(t["services"]["vaultwarden"]["url"], "https://vault.live.example.test")
        self.assertEqual(t["branding"]["palette"]["accent"], "#1F5D4A")
        self.assertEqual(t["slug"], "live")

    def test_rien_de_secret(self):
        self.org.write(_LIVE)
        texte = self._get().text.lower()
        for mot in ("secret", "key_enc", "password", "escrow", "token\""):
            self.assertNotIn(mot, texte)

    def test_404_sans_cle_live_configuree(self):
        for manque in ("live_oidc_issuer", "live_oidc_client_id", "live_allowed_groups",
                       "authentik_device_url", "authentik_token_url"):
            self.org.write(dict(_LIVE, **{manque: False}))
            r = self._get()
            self.assertEqual(r.status_code, 404, manque)
            self.assertNotIn("x-bf-live-version", r.headers)

    def test_adresse_http_jamais_servie(self):
        self.org.write(dict(_LIVE, live_oidc_issuer="http://auth.live.example.test/application/o/x/"))
        self.assertEqual(self._get().status_code, 404)
        self.org.write(dict(_LIVE, live_vault_url="http://vault.live.example.test",
                            nextcloud_url="http://nuage.live.example.test"))
        services = self._get().json()["tenant"]["services"]
        self.assertNotIn("vaultwarden", services)
        self.assertNotIn("nextcloud", services)

    def test_groupes_vides_refuses(self):
        self.org.write(dict(_LIVE, live_allowed_groups=" , "))
        self.assertEqual(self._get().status_code, 404)

    def test_json_valide_meme_avec_un_nom_accentue(self):
        self.org.write(dict(_LIVE, tenant_name="Foxy « Services »"))
        self.assertEqual(json.loads(self._get().content)["organisation"], "Foxy « Services »")

    # --- Coffre déplacé dans bf_policy (18.0.1.4.2) -----------------
    def test_coffre_lu_depuis_vault_url(self):
        self.org.write(dict(_LIVE, live_vault_url=False))
        self.org.write({"vault_url": "https://coffre.live.example.test/"})
        self.assertEqual(self.org.live_vault_url, "https://coffre.live.example.test/")
        services = self._get().json()["tenant"]["services"]
        self.assertEqual(services["vaultwarden"]["url"], "https://coffre.live.example.test")

    def test_ecrire_live_vault_url_ecrit_vault_url(self):
        self.org.write({"live_vault_url": "https://coffre2.live.example.test"})
        self.assertEqual(self.org.vault_url, "https://coffre2.live.example.test")
        self.assertFalse(self.org._fields["live_vault_url"].store)
        self.assertFalse(self.org._fields["live_vault_url"].readonly)


_MIGRATION = "18.0.1.4.2/pre-migrate.py"


def _migration():
    import importlib.util
    import pathlib
    path = pathlib.Path(__file__).resolve().parent.parent / "migrations" / _MIGRATION
    spec = importlib.util.spec_from_file_location("bf_policy_live_mig_1_4_2", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@tagged("post_install", "-at_install")
class TestVaultMigration(TransactionCase):
    """pre-migrate 18.0.1.4.2 : live_vault_url (ancienne colonne) vers vault_url.

    La base d'essai a peut-être déjà l'ancienne colonne (base montée depuis
    18.0.1.4.1) ou non (base neuve) : chaque essai la crée au besoin, dans la
    transaction de l'essai, annulée à la fin.
    """

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.company = cls.env["res.company"].create({"name": "Mig Co."})
        cls.org = cls.env["bf.policy.org"].create({"company_id": cls.company.id})
        cls.autre = cls.env["bf.policy.org"].create({
            "company_id": cls.env["res.company"].create({"name": "Mig Deux"}).id})

    def setUp(self):
        super().setUp()
        self.env.flush_all()
        self.cr = self.env.cr
        self.cr.execute("ALTER TABLE bf_policy_org ADD COLUMN IF NOT EXISTS live_vault_url varchar")

    def _poser(self, org, ancienne, neuve):
        self.cr.execute("UPDATE bf_policy_org SET live_vault_url = %s, vault_url = %s WHERE id = %s",
                        (ancienne, neuve, org.id))

    def _vault(self, org):
        self.cr.execute("SELECT vault_url FROM bf_policy_org WHERE id = %s", (org.id,))
        return self.cr.fetchone()[0]

    def test_recopie_vers_un_coffre_vide(self):
        self._poser(self.org, " https://vault.mig.example ", None)
        self._poser(self.autre, "https://vault.deux.example", "")
        _migration().migrate(self.cr, "18.0.1.4.1")
        self.assertEqual(self._vault(self.org), "https://vault.mig.example")
        self.assertEqual(self._vault(self.autre), "https://vault.deux.example")

    def test_ne_remplace_pas_un_coffre_deja_pose(self):
        self._poser(self.org, "https://ancien.mig.example", "https://neuf.mig.example")
        _migration().migrate(self.cr, "18.0.1.4.1")
        self.assertEqual(self._vault(self.org), "https://neuf.mig.example")

    def test_idempotente(self):
        self._poser(self.org, "https://vault.mig.example", None)
        mig = _migration()
        mig.migrate(self.cr, "18.0.1.4.1")
        self._poser(self.org, "https://autre.mig.example", "https://vault.mig.example")
        mig.migrate(self.cr, "18.0.1.4.1")
        self.assertEqual(self._vault(self.org), "https://vault.mig.example")

    def test_ancienne_valeur_vide_ne_touche_rien(self):
        self._poser(self.org, "  ", None)
        _migration().migrate(self.cr, "18.0.1.4.1")
        self.assertIsNone(self._vault(self.org))

    def test_sans_ancienne_colonne_rien_ne_casse(self):
        self.cr.execute("ALTER TABLE bf_policy_org DROP COLUMN live_vault_url")
        _migration().migrate(self.cr, "18.0.1.4.1")
        _migration().migrate(self.cr, None)

    def test_cree_vault_url_si_bf_policy_ne_l_a_pas_encore(self):
        self._poser(self.org, "https://vault.mig.example", None)
        self.cr.execute("ALTER TABLE bf_policy_org DROP COLUMN vault_url")
        _migration().migrate(self.cr, "18.0.1.4.1")
        self.assertEqual(self._vault(self.org), "https://vault.mig.example")

    def test_installation_neuve_ne_fait_rien(self):
        self._poser(self.org, "https://vault.mig.example", None)
        _migration().migrate(self.cr, None)
        self.assertIsNone(self._vault(self.org))
