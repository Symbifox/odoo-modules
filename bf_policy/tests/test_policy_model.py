"""Core bf.policy.org behaviour that shipped in v1 without tests.

Covers authorization modes, the hostname pattern, and the merged
get_policy_json payload shape (org defaults + per-user overrides)."""

from types import SimpleNamespace

from odoo.tests import TransactionCase, tagged


@tagged("post_install", "-at_install")
class TestPolicyModel(TransactionCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.company = cls.env["res.company"].create({
            "name": "Foxy Inc.", "website": "https://foxy.example",
        })
        cls.org = cls.env["bf.policy.org"].create({
            "company_id": cls.company.id, "domain": "foxy.example",
            "accent_color": "#112233", "wallpaper_url": "https://foxy.example/w.png",
        })
        cls.user = cls.env["res.users"].create({
            "name": "Riley", "login": "riley@foxy.example",
            "company_id": cls.company.id, "company_ids": [(4, cls.company.id)],
        })

    # --- authorization modes -------------------------------------------------
    def test_authorized_any(self):
        self.org.provision_mode = "any"
        self.assertTrue(self.org.is_user_authorized(self.user))

    def test_authorized_group(self):
        grp = self.env["res.groups"].create({"name": "BFOS Provisioners"})
        self.org.write({"provision_mode": "group",
                        "provision_group_ids": [(6, 0, [grp.id])]})
        self.assertFalse(self.org.is_user_authorized(self.user))
        self.user.groups_id = [(4, grp.id)]
        self.assertTrue(self.org.is_user_authorized(self.user))

    def test_authorized_allowlist(self):
        self.org.write({"provision_mode": "allowlist",
                        "provision_user_ids": [(6, 0, [])]})
        self.assertFalse(self.org.is_user_authorized(self.user))
        self.org.provision_user_ids = [(4, self.user.id)]
        self.assertTrue(self.org.is_user_authorized(self.user))

    # --- hostname pattern ----------------------------------------------------
    def test_hostname_local_part(self):
        # {username} is the login local part (e-mail stripped at '@').
        self.assertEqual(self.org._hostname_for(self.user), "bf-riley")

    def test_hostname_is_one_dns_label(self):
        # `j.roe` donnait `bf-j.roe`, lu `bf-j` par systemd.
        cas = {
            "j.roe@example.test": "bf-j-roe",
            "Élise.Côté": "bf-elise-cote",
            "a__b..c": "bf-a-b-c",
            "x" * 80: "bf-" + "x" * 60,
        }
        for login, attendu in cas.items():
            nom = self.org._hostname_for(SimpleNamespace(login=login))
            self.assertEqual(nom, attendu, login)
            self.assertRegex(nom, r"^[a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?$")

    def test_hostname_pattern_is_sanitized_too(self):
        self.user.login = "riley"
        self.org.hostname_pattern = " Poste {username}.Bureau "
        self.assertEqual(self.org._hostname_for(self.user), "poste-riley-bureau")
        self.org.hostname_pattern = "...---"
        self.assertEqual(self.org._hostname_for(self.user), "blue-fox-os")
        # 62 caracteres puis un tiret : la coupe ne laisse pas de tiret final.
        self.org.hostname_pattern = "a" * 62 + "-{username}"
        self.assertEqual(self.org._hostname_for(self.user), "a" * 62)

    # --- merged payload ------------------------------------------------------
    def test_policy_json_shape_and_merge(self):
        # Org-owned mount + an extra user-owned mount that should merge in.
        self.env["bf.policy.mount"].create({
            "name": "Org NC", "org_id": self.org.id,
            "remote_path": "/remote.php/dav/files/", "mount_point": "~/Nextcloud"})
        override = self.env["bf.policy.user"].create({
            "user_id": self.user.id, "company_id": self.company.id,
            "accent_color": "#ABCDEF"})
        self.env["bf.policy.pwa"].create({
            "name": "Talk", "url": "https://talk.foxy.example",
            "pinned": True, "user_id": override.id})

        payload = self.org.get_policy_json(self.user)

        self.assertEqual(payload["schema"], "bf-policy/v2")
        # Explicit routing domain wins over the website-derived one.
        self.assertEqual(payload["org"]["domain"], "foxy.example")
        self.assertEqual(payload["user"]["login"], "riley@foxy.example")
        self.assertEqual(payload["install"]["hostname"], "bf-riley")
        # User override beats the org accent; wallpaper falls back to org.
        self.assertEqual(payload["session"]["accent_color"], "#ABCDEF")
        self.assertEqual(payload["session"]["wallpaper_url"],
                         "https://foxy.example/w.png")
        # Org mount + user PWA both present in the merged session.
        self.assertEqual([m["name"] for m in payload["session"]["mounts"]],
                         ["Org NC"])
        self.assertIn("Talk", [p["name"] for p in payload["session"]["pwas"]])

    # --- install block: locale / keyboard / timezone --------------------------
    def _install(self, user=None):
        return self.org.get_policy_json(user or self.user)["install"]

    def test_install_defaults_come_from_org(self):
        self.org.write({"locale": "fr_CA.UTF-8", "keymap": "ca",
                        "timezone": "America/Montreal", "x_layout": "ca",
                        "x_variant": "multix",
                        "x_options": "grp:alt_shift_toggle"})
        self.user.tz = False
        block = self._install()
        self.assertEqual(block["locale"], "fr_CA.UTF-8")
        self.assertEqual(block["keymap"], "ca")
        self.assertEqual(block["timezone"], "America/Montreal")
        self.assertEqual(block["x_layout"], "ca")
        self.assertEqual(block["x_variant"], "multix")
        self.assertEqual(block["x_options"], "grp:alt_shift_toggle")

    def test_timezone_follows_the_user_odoo_preference(self):
        """The tz the person already maintains in Odoo wins over the org."""
        self.org.timezone = "America/Montreal"
        self.user.tz = "Pacific/Auckland"
        self.assertEqual(self._install()["timezone"], "Pacific/Auckland")

    def test_explicit_override_beats_the_odoo_preference(self):
        """Pinning a shared machine must survive its operator's own tz."""
        self.org.timezone = "America/Montreal"
        self.user.tz = "Pacific/Auckland"
        self.env["bf.policy.user"].create({
            "user_id": self.user.id, "company_id": self.company.id,
            "timezone": "UTC"})
        self.assertEqual(self._install()["timezone"], "UTC")

    def test_blank_user_override_falls_back(self):
        """An override row that exists but is empty must change nothing."""
        self.org.write({"keymap": "ca", "x_layout": "ca", "x_variant": "multix"})
        self.user.tz = "America/Toronto"
        self.env["bf.policy.user"].create({
            "user_id": self.user.id, "company_id": self.company.id,
            "accent_color": "#ABCDEF"})
        block = self._install()
        self.assertEqual(block["keymap"], "ca")
        self.assertEqual(block["x_variant"], "multix")
        self.assertEqual(block["timezone"], "America/Toronto")

    def test_keyboard_override_per_user(self):
        self.org.write({"keymap": "ca", "x_layout": "ca", "x_variant": "multix"})
        self.env["bf.policy.user"].create({
            "user_id": self.user.id, "company_id": self.company.id,
            "keymap": "us", "x_layout": "us", "x_variant": ""})
        block = self._install()
        self.assertEqual(block["keymap"], "us")
        self.assertEqual(block["x_layout"], "us")
        # A blank override cannot clear an org value — same rule as accent.
        self.assertEqual(block["x_variant"], "multix")

    def test_install_block_validates_against_the_schema(self):
        """The new keys must not break the published policy.v2 contract."""
        import json
        import pathlib
        try:
            import jsonschema
        except ImportError:
            self.skipTest("jsonschema not installed")
        schema_path = (pathlib.Path(__file__).resolve().parent.parent
                       / "static/schema/policy.v2.json")
        jsonschema.validate(self.org.get_policy_json(self.user),
                            json.loads(schema_path.read_text()))

    # ------------------------------------------------------------------
    # Applications Flatpak (catalogue + selection org/usager)
    # ------------------------------------------------------------------
    def _apps(self):
        return self.org.get_policy_json(self.user)["apps"]

    def _app(self, fid, **kw):
        # 🔴 Reprendre la ligne qui existe deja, au lieu d'en creer une deuxieme.
        # `flatpak_id` est UNIQUE : sur une base qui porte deja un catalogue, une
        # creation seche leve la contrainte et toute la classe tombe. L'ecriture reste
        # dans la transaction de l'essai, donc elle est defaite a la fin.
        existante = self.env["bf.policy.app"].with_context(active_test=False).search(
            [("flatpak_id", "=", fid)], limit=1)
        if existante:
            if kw:
                existante.write(kw)
            return existante
        return self.env["bf.policy.app"].create({"flatpak_id": fid, **kw})

    def test_apps_block_is_empty_by_default(self):
        """Une politique sans selection ne change rien : la machine garde la base
        bakee dans l'image."""
        self.assertEqual(self._apps(), {"install": [], "remove": []})

    def test_org_apps_are_served(self):
        self.org.app_ids = [(4, self._app("org.libreoffice.LibreOffice").id)]
        self.assertEqual(self._apps()["install"], ["org.libreoffice.LibreOffice"])

    def test_user_apps_extend_org_apps(self):
        self.org.app_ids = [(4, self._app("org.libreoffice.LibreOffice").id)]
        self.env["bf.policy.user"].create({
            "user_id": self.user.id, "company_id": self.company.id,
            "app_ids": [(4, self._app("com.spotify.Client").id)]})
        self.assertEqual(self._apps()["install"],
                         ["org.libreoffice.LibreOffice", "com.spotify.Client"])

    def test_removal_wins_over_install(self):
        """Regle de conflit explicite : sans elle, le resultat dependrait de
        l'ordre de lecture des deux fichiers par system-flatpak-setup."""
        app = self._app("org.gnome.Boxes")
        self.org.app_ids = [(4, app.id)]
        self.env["bf.policy.user"].create({
            "user_id": self.user.id, "company_id": self.company.id,
            "app_remove_ids": [(4, app.id)]})
        block = self._apps()
        self.assertEqual(block["install"], [])
        self.assertEqual(block["remove"], ["org.gnome.Boxes"])

    def test_duplicates_are_collapsed(self):
        app = self._app("com.brave.Browser")
        self.org.app_ids = [(4, app.id)]
        self.env["bf.policy.user"].create({
            "user_id": self.user.id, "company_id": self.company.id,
            "app_ids": [(4, app.id)]})
        self.assertEqual(self._apps()["install"], ["com.brave.Browser"])

    def test_flatpak_id_shape_is_enforced(self):
        """Une coquille dans un ID ne se verrait qu'au premier demarrage d'une
        machine, sous forme d'application silencieusement absente."""
        from odoo.exceptions import ValidationError
        # « com.brave » (2 labels) est VALIDE : Flathub en contient, et le
        # controle ne sert qu'a attraper une coquille sans point.
        for bad in ("brave", "com brave Browser", "", ".com.brave", "com..brave"):
            with self.assertRaises(ValidationError, msg=f"accepte a tort : {bad!r}"):
                self._app(bad)

    def test_display_name_shows_name_and_id(self):
        app = self._app("com.brave.Browser", name="Brave")
        self.assertEqual(app.display_name, "Brave (com.brave.Browser)")
        # Sans nom (creation rapide en tapant l'ID), l'ID sert d'etiquette.
        # ⚠️ Un identifiant que personne n'a au catalogue : avec une application connue,
        # une base qui la porte deja AVEC son nom faisait mesurer a l'essai le contraire
        # de ce qu'il affirme.
        self.assertEqual(self._app("com.exemple.AppSansNom").display_name,
                         "com.exemple.AppSansNom")

    def test_appstream_parsing(self):
        """Lecture du catalogue Flathub, sans reseau."""
        import gzip
        xml = b"""<?xml version="1.0"?>
        <components>
          <component type="desktop-application">
            <id>com.brave.Browser</id><name>Brave</name>
            <summary>Fast Internet</summary>
            <categories><category>Network</category><category>WebBrowser</category></categories>
          </component>
          <component type="desktop">
            <id>org.gnome.Boxes.desktop</id><name>Boxes</name>
          </component>
          <component type="runtime"><id>org.freedesktop.Platform</id></component>
          <component type="desktop-application"><id>com.brave.Browser</id></component>
        </components>"""
        entries = self.env["bf.policy.app"]._parse_appstream(gzip.compress(xml))
        ids = [e["flatpak_id"] for e in entries]
        # Le runtime est ignore et le doublon ecarte. Le suffixe .desktop est
        # CONSERVE : c'est l'id Flatpak reel de certaines applications.
        self.assertEqual(ids, ["com.brave.Browser", "org.gnome.Boxes.desktop"])
        self.assertEqual(entries[0]["categories"], "Network,WebBrowser")

    def test_sync_preserves_the_curated_flag(self):
        """Une synchronisation ne doit pas effacer la courte liste approuvee."""
        app = self._app("com.brave.Browser", recommended=True)
        self.env["bf.policy.app"]._upsert_catalogue(
            [{"flatpak_id": "com.brave.Browser", "name": "Brave",
              "summary": "Fast", "categories": "Network"}])
        self.assertTrue(app.recommended)
        self.assertEqual(app.name, "Brave")

    def test_real_flathub_ids_are_accepted(self):
        """Cas vecu : le suffixe .desktop fait partie de l'id de certaines
        applications (app.organicmaps.desktop). Le retirer fabriquait un id
        inexistant, rejete ensuite par la contrainte de forme."""
        for good in ("app.organicmaps.desktop", "com.brave.Browser",
                     "org.kde.kate", "io.github.some_app.Name",
                     # Label commencant par « _ » : convention Flatpak quand le
                     # segment de domaine commence par un chiffre. 14 id reels
                     # de Flathub en dependent.
                     "ca._0ldsk00l.Nestopia",
                     "com.github._4lex4.ScanTailor-Advanced"):
            self.assertTrue(self._app(good).id, f"refuse a tort : {good}")

    def test_parsing_keeps_the_desktop_suffix(self):
        import gzip
        xml = (b'<components><component type="desktop-application">'
               b'<id>app.organicmaps.desktop</id><name>Organic Maps</name>'
               b'</component></components>')
        entries = self.env["bf.policy.app"]._parse_appstream(gzip.compress(xml))
        self.assertEqual([e["flatpak_id"] for e in entries], ["app.organicmaps.desktop"])


@tagged("post_install", "-at_install")
class TestTenantServices(TransactionCase):
    """Bloc `services` et `org.name` (18.0.2.15.1).

    Contrat lu par l'agent du poste : quatre services toujours presents, une
    cle `url` toujours chaine, https sans barre finale, "" si absente ou pas en
    https (le poste garde alors l'adresse de son image). Une adresse servie ici
    recoit un mot de passe d'application ou un jeton : jamais de http.
    """

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.company = cls.env["res.company"].create({
            "name": "Foxy Inc.", "website": "https://www.foxy.example"})
        cls.org = cls.env["bf.policy.org"].create({
            "company_id": cls.company.id, "domain": "foxy.example",
            "tenant_name": "Foxy Services",
            "nextcloud_url": "https://nuage.foxy.example/",
            "nextcloud_oidc_client_id": " nc-client ",
            "vault_url": "https://coffre.foxy.example",
            "authentik_device_url": "https://auth.foxy.example/application/o/device/",
        })
        cls.user = cls.env["res.users"].create({
            "name": "Riley", "login": "riley@foxy.example",
            "company_id": cls.company.id, "company_ids": [(4, cls.company.id)],
        })

    def _services(self):
        return self.org.get_policy_json(self.user)["services"]

    def test_the_four_services_are_served(self):
        self.assertEqual(self._services(), {
            "nextcloud": {"url": "https://nuage.foxy.example",
                          "oidc_client_id": "nc-client"},
            "vaultwarden": {"url": "https://coffre.foxy.example"},
            "authentik": {"url": "https://auth.foxy.example"},
            "odoo": {"url": "https://foxy.example"},
        })

    def test_org_name_and_company(self):
        org = self.org.get_policy_json(self.user)["org"]
        self.assertEqual(org["name"], "Foxy Services")
        self.assertEqual(org["company"], "Foxy Inc.")
        self.org.tenant_name = False
        self.assertEqual(self.org.get_policy_json(self.user)["org"]["name"], "Foxy Inc.")

    def test_blank_values_are_empty_strings_never_missing(self):
        self.org.write({"nextcloud_url": False, "nextcloud_oidc_client_id": False,
                        "vault_url": False, "authentik_device_url": False,
                        "domain": False})
        self.company.website = False
        services = self._services()
        self.assertEqual(set(services), {"nextcloud", "vaultwarden", "authentik", "odoo"})
        for name, block in services.items():
            self.assertEqual(block["url"], "", name)
        self.assertEqual(services["nextcloud"]["oidc_client_id"], "")

    def test_non_https_addresses_are_served_empty(self):
        bad = ("http://nuage.foxy.example", "nuage.foxy.example", "ftp://x.example",
               "https://", "https:// nuage.foxy.example", "https://u:p@nuage.foxy.example",
               "javascript:alert(1)", "HTTP://nuage.foxy.example",
               "https://nuage.foxy.example/a b")
        for url in bad:
            self.org.write({"nextcloud_url": url, "vault_url": url,
                            "authentik_device_url": url})
            services = self._services()
            self.assertEqual(services["nextcloud"]["url"], "", url)
            self.assertEqual(services["vaultwarden"]["url"], "", url)
            self.assertEqual(services["authentik"]["url"], "", url)

    def test_https_is_case_insensitive_and_keeps_port_and_path(self):
        self.org.write({"nextcloud_url": "HTTPS://nuage.foxy.example:8443/nc/",
                        "authentik_device_url": "https://auth.foxy.example:9443/application/o/device/"})
        services = self._services()
        self.assertEqual(services["nextcloud"]["url"], "https://nuage.foxy.example:8443/nc")
        self.assertEqual(services["authentik"]["url"], "https://auth.foxy.example:9443")

    def test_control_characters_port_query_fragment_are_refused(self):
        # Odoo servait ce que
        # le poste refuse ensuite (`_url_https` de provisioning.py).
        bad = ("https://nuage.foxy.example/a\x00b", "https://nuage.foxy.example/\x7f",
               "https://nuage.foxy.example/\x1b[31m", "https://nuage.foxy.example:0",
               "https://nuage.foxy.example:65536", "https://nuage.foxy.example:99999",
               "https://nuage.foxy.example:/", "https://nuage.foxy.example/?a=1",
               "https://nuage.foxy.example?", "https://nuage.foxy.example/#x",
               "https://nuage.foxy.example#", "https://[::1]/",
               "https://nuage.foxy.example\u2028/x")
        for url in bad:
            self.org.write({"nextcloud_url": url, "vault_url": url,
                            "authentik_device_url": url})
            services = self._services()
            self.assertEqual(services["nextcloud"]["url"], "", repr(url))
            self.assertEqual(services["vaultwarden"]["url"], "", repr(url))
            self.assertEqual(services["authentik"]["url"], "", repr(url))

    def test_port_bounds_are_kept(self):
        for port in ("1", "443", "65535"):
            self.org.write({"nextcloud_url": f"https://nuage.foxy.example:{port}/nc/"})
            self.assertEqual(self._services()["nextcloud"]["url"],
                             f"https://nuage.foxy.example:{port}/nc")

    def test_served_urls_pass_the_machine_filter(self):
        # Copie du contrat du poste (agent d'accueil du poste,
        # `_url_https`) : toute adresse non vide servie ici doit y passer
        # telle quelle, sinon le poste la jette en silence.
        from urllib.parse import urlsplit

        def poste(valeur):
            if any(c.isspace() or ord(c) < 0x20 or ord(c) == 0x7F for c in valeur):
                return ""
            try:
                parts = urlsplit(valeur)
                parts.port  # noqa: B018
            except ValueError:
                return ""
            if parts.scheme.lower() != "https" or not parts.hostname:
                return ""
            return valeur.rstrip("/")

        corpus = ("https://nuage.foxy.example", "HTTPS://nuage.foxy.example:8443/nc/",
                  " https://nuage.foxy.example/ ", "https://nuage.foxy.example/é",
                  "https://nuage.foxy.example/%41", "https://nuage.foxy.example:1",
                  "https://nuage.foxy.example:0", "https://nuage.foxy.example/a\tb",
                  "https://nuage.foxy.example/\x00", "https://a.example?x",
                  "https://u@a.example", "https://a.example:abc")
        for url in corpus:
            self.org.write({"nextcloud_url": url})
            servie = self._services()["nextcloud"]["url"]
            if servie:
                self.assertEqual(poste(servie), servie, repr(url))

    def test_odoo_url_port_is_bounded(self):
        for domain in ("foxy.example:0", "foxy.example:70000"):
            self.org.domain = domain
            self.assertEqual(self._services()["odoo"]["url"], "", domain)
        self.org.domain = "foxy.example:8443"
        self.assertEqual(self._services()["odoo"]["url"], "https://foxy.example:8443")

    def test_odoo_follows_the_routing_domain(self):
        # Sans domaine explicite : le site de la societe, www. retire.
        self.org.domain = False
        self.assertEqual(self._services()["odoo"]["url"], "https://foxy.example")
        self.org.domain = "autre.example/chemin"
        self.assertEqual(self._services()["odoo"]["url"], "")

    def test_services_validate_against_the_schema(self):
        import json
        import pathlib
        schema = json.loads((pathlib.Path(__file__).resolve().parent.parent
                             / "static/schema/policy.v2.json").read_text())
        block = schema["properties"]["services"]
        self.assertEqual(set(block["required"]),
                         {"nextcloud", "vaultwarden", "authentik", "odoo"})
        for name, sub in block["properties"].items():
            self.assertIn("url", sub["required"], name)
        self.assertIn("name", schema["properties"]["org"]["properties"])
        try:
            import jsonschema
        except ImportError:
            return
        jsonschema.validate(self.org.get_policy_json(self.user), schema)


@tagged("post_install", "-at_install")
class TestAutoLockBounds(TransactionCase):
    """Verrouillage automatique : 0 (non impose) a 1440 minutes."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.company = cls.env["res.company"].create({"name": "Lock Inc."})
        cls.org = cls.env["bf.policy.org"].create({"company_id": cls.company.id})

    def test_default_is_fifteen(self):
        self.assertEqual(self.org.auto_lock_minutes, 15)

    def test_bounds_are_accepted(self):
        for value in (0, 1, 1440):
            self.org.auto_lock_minutes = value
            self.org.flush_recordset()
            self.assertEqual(self.org.auto_lock_minutes, value)

    def test_out_of_bounds_is_refused(self):
        from odoo.exceptions import ValidationError
        for value in (-1, 1441, 100000):
            with self.assertRaises(ValidationError, msg=value):
                with self.env.cr.savepoint():
                    self.org.auto_lock_minutes = value
                    self.org.flush_recordset()

    def test_the_field_says_zero_is_not_enforced(self):
        self.assertIn("0 = not enforced",
                      self.org._fields["auto_lock_minutes"].help)
        self.assertIn("enrol", self.org._fields["mfa_required"].string)


@tagged("post_install", "-at_install")
class TestOciImageRef(TransactionCase):
    """La reference d'image part telle quelle dans le shell root du %pre
    : forme fermee."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.company = cls.env["res.company"].create({"name": "Image Inc."})
        cls.org = cls.env["bf.policy.org"].create({"company_id": cls.company.id})

    def test_valid_references_are_accepted(self):
        digest = "@sha256:" + "0123456789abcdef" * 4
        for ref in ("ghcr.io/acme/blue-fox-os-acme:latest",
                    "ghcr.io/acme/blue-fox-os-acme",
                    "ghcr.io/acme/blue-fox-os-acme" + digest,
                    "ghcr.io/acme/blue-fox-os-acme:v1.1.0" + digest,
                    "ghcr.io/acme/blue-fox-os-acme:latest",
                    "quay.io/org/sub_dir/image:Tag_1.2-rc"):
            self.org.oci_image_ref = ref
            self.org.flush_recordset()
            self.assertEqual(self.org.oci_image_ref, ref)
        self.org.oci_image_ref = False
        self.org.flush_recordset()

    def test_shell_and_heredoc_breakers_are_refused(self):
        from odoo.exceptions import ValidationError
        base = "ghcr.io/acme/blue-fox-os-acme:latest"
        for ref in (base + '"', base + "$(id)", base + "`id`", base + "\nBFOSIMAGEEOF",
                    base + "\nreboot", base + " --no-signature-verification",
                    base + ";id", base + "'", base + "\\", "GHCR.io/x/y:latest",
                    "-ghcr.io/x/y", base + "@sha256:abc", base + ":", base + "\t",
                    "ghcr.io/x/ÿ:latest", " " + base,
                    # Dans le depot, pas seulement apres le tag (le tag seul
                    # les refusait ; le depot doit les refuser aussi).
                    'ghcr.io/x"$(id)"/y:latest', "ghcr.io/$(id)/y", "ghcr.io/x`id`/y",
                    "ghcr.io/x;id/y", "ghcr.io/x y/z", "ghcr.io/x\ny/z", "ghcr.io/x'/y"):
            with self.assertRaises(ValidationError, msg=repr(ref)):
                with self.env.cr.savepoint():
                    self.org.oci_image_ref = ref
                    self.org.flush_recordset()
