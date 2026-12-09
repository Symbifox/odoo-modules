"""Tests for the zero-touch kickstart rendered from bf.policy.org.

Since 18.0.4.0.0 this module owns no model: per-tenant config lives in
bf.policy.org and the controller renders the kickstart from org._kickstart_vars().
These tests exercise that helper + the host routing + the full template render.
"""

from odoo.tests import TransactionCase, tagged

from odoo.addons.bf_zerotouch_install.controllers.main import (
    _PLACEHOLDER_RE,
    _render_kickstart,
)

# Placeholders the controller injects at render time, not from the org.
_CONTROLLER_INJECTED = {"GENERATED_AT", "PROVISION_SCRIPT", "APPLY_SCRIPT"}


@tagged("post_install", "-at_install")
class TestKickstart(TransactionCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.Org = cls.env["bf.policy.org"]
        # A second tenant in its own company, fully configured for zero-touch.
        cls.acme_company = cls.env["res.company"].create({"name": "Acme Co."})
        cls.acme = cls.Org.create({
            "company_id": cls.acme_company.id,
            "domain": "acme.example",
            "slug": "acme",
            "oci_image_ref": "ghcr.io/acme/blue-fox-os-acme:latest",
            "addsupport": "en_US.UTF-8",
            "keyboard_x": "'us'",
            "authentik_device_url": "https://auth.acme.example/application/o/device/",
            "authentik_token_url": "https://auth.acme.example/application/o/token/",
            "oidc_client_id": "blue-fox-os",
        })
        # "Several tenants" made explicit: the routing tests used to lean on an org
        # already present in the database (Blue Fox's own) and failed on a fresh one,
        # where a single org is served to any host by design.
        other_company = cls.env["res.company"].create({"name": "Other Tenant Co."})
        cls.other = cls.Org.create({"company_id": other_company.id, "domain": "other.example"})

    # ----------------------------------------------------------------- helpers
    def test_kickstart_vars_complete(self):
        v = self.acme._kickstart_vars()
        # Every placeholder the template needs (minus controller-injected ones)
        # must be produced by the org.
        with open(
            _render_kickstart.__globals__["_TEMPLATE_PATH"], encoding="utf-8"
        ) as f:
            needed = set(_PLACEHOLDER_RE.findall(f.read())) - _CONTROLLER_INJECTED
        self.assertTrue(needed.issubset(set(v)),
                        f"missing kickstart vars: {needed - set(v)}")
        self.assertEqual(v["TENANT_SLUG"], "acme")
        self.assertEqual(v["OCI_IMAGE_REF"], "ghcr.io/acme/blue-fox-os-acme:latest")

    def test_policy_url_derived_from_domain(self):
        self.assertEqual(self.acme._policy_url(),
                         "https://acme.example/api/v1/policy/me")

    def test_policy_url_strips_www(self):
        self.acme.domain = "www.acme.example"
        self.assertEqual(self.acme._policy_url(),
                         "https://acme.example/api/v1/policy/me")

    def test_slug_falls_back_to_domain_label(self):
        self.acme.slug = False
        self.assertEqual(self.acme._kickstart_vars()["TENANT_SLUG"], "acme")

    def test_blank_image_disables(self):
        # No image => the var is empty; the controller turns this into a 404.
        self.acme.oci_image_ref = False
        self.assertEqual(self.acme._kickstart_vars()["OCI_IMAGE_REF"], "")

    # ----------------------------------------------------------------- routing
    def test_select_exact_host(self):
        org, status = self.Org._select_for_host("acme.example")
        self.assertEqual(org, self.acme)
        self.assertIsNone(status)

    def test_select_case_and_port(self):
        org, status = self.Org._select_for_host("Acme.Example:443")
        self.assertEqual(org, self.acme)

    def test_select_forwarded_chain(self):
        org, _ = self.Org._select_for_host("acme.example, proxy.internal")
        self.assertEqual(org, self.acme)

    def test_select_unknown_host_refused(self):
        # With several orgs present, an unmatched host must NOT leak another
        # tenant — it is refused (404) rather than falling back.
        # ⚠️ "Several" is made here, not assumed: a tenant database already
        # holds its own org next to acme, a fresh one (CI) holds acme alone,
        # and a single org is served whatever the host (back-compat). The
        # test then proved the fallback instead of the refusal.
        if self.Org.search_count([]) < 2:
            self.Org.create({
                "company_id": self.env["res.company"].create(
                    {"name": "Beta Co."}).id,
                "domain": "beta.example",
                "slug": "beta",
            })
        org, status = self.Org._select_for_host("nope.example")
        self.assertFalse(org)
        self.assertEqual(status, 404)

    # ----------------------------------------------------------------- render
    def test_render_no_leftover_placeholders(self):
        ks = _render_kickstart(self.acme._kickstart_vars())
        self.assertFalse(_PLACEHOLDER_RE.findall(ks),
                         "kickstart still has unresolved {{PLACEHOLDERS}}")
        self.assertIn("ghcr.io/acme/blue-fox-os-acme:latest", ks)
        self.assertIn("acme.example", ks)
        # The publisher's own domain must not bleed into a tenant's render.
        self.assertNotIn("bluefoxconsultant.com", ks)


@tagged("post_install", "-at_install")
class TestKickstartShellTools(TransactionCase):
    """L'installateur v1.0.0 n'a pas `install` : la copie de la politique
    echouait en silence et aucune politique n'etait appliquee. Aucun appel a `install` dans le gabarit, sous quelque forme."""

    def _gabarit(self):
        with open(_render_kickstart.__globals__["_TEMPLATE_PATH"], encoding="utf-8") as f:
            return f.read()

    def test_no_install_command(self):
        import re
        lignes = [l for l in self._gabarit().splitlines() if not l.lstrip().startswith("#")]
        motif = re.compile(r"(^|[;&|(]|\$\(|\bthen\b|\bdo\b|\belse\b)\s*install\b")
        self.assertFalse([l for l in lignes if motif.search(l.strip())])
        # Le motif attrape bien les formes d'avant et les variantes.
        for forme in ("install -m 600 a b", "then install a b", "x=$(install a b)", "true; install a b"):
            self.assertTrue(motif.search(forme), forme)

    def test_policy_copied_then_locked(self):
        g = self._gabarit()
        cp = g.index('cp /tmp/bfos-provision.json "$ROOT/var/lib/bluefox-welcome/provisioning.json"')
        chmod = g.index('chmod 600 "$ROOT/var/lib/bluefox-welcome/provisioning.json"')
        self.assertLess(cp, chmod)


@tagged("post_install", "-at_install")
class TestLigneImageVerifiee(TransactionCase):
    """18.0.4.2.0 : la ligne `ostreecontainer` vient de
    /tmp/bfos-image.ks, que le %pre depose (filet non verifie) et que
    bfos_provision.py remplace par la forme verifiee."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        company = cls.env["res.company"].create({"name": "Signee Co."})
        org = cls.env["bf.policy.org"].create({
            "company_id": company.id, "domain": "signee.example", "slug": "signee",
            "oci_image_ref": "ghcr.io/signee/blue-fox-os-signee:latest",
            "authentik_device_url": "https://auth.signee.example/application/o/device/",
            "authentik_token_url": "https://auth.signee.example/application/o/token/",
            "oidc_client_id": "blue-fox-os",
        })
        cls.ks = _render_kickstart(org._kickstart_vars())
        debut = cls.ks.index("%pre --interpreter=/bin/bash")
        cls.pre = cls.ks[debut:cls.ks.index("\n%end", debut)]

    def test_ligne_incluse_et_aucune_en_dur(self):
        import re
        self.assertRegex(self.ks, r"(?m)^%include /tmp/bfos-image\.ks$")
        hors_pre = self.ks.replace(self.pre, "")
        self.assertFalse(re.search(r"(?m)^ostreecontainer\s", hors_pre))

    def test_filet_avant_le_python_avec_la_reference_de_l_org(self):
        filet = ("cat > /tmp/bfos-image.ks <<'BFOSIMAGEEOF'\n"
                 "ostreecontainer --url=ghcr.io/signee/blue-fox-os-signee:latest "
                 "--transport=registry --no-signature-verification\n"
                 "BFOSIMAGEEOF\n")
        self.assertIn(filet, self.pre)
        python = self.pre.index("python3 /tmp/bfos_provision.py")
        self.assertLess(self.pre.index(filet), python)
        self.assertLess(self.pre.index(
            'export BFOS_IMAGE_REF="ghcr.io/signee/blue-fox-os-signee:latest"'), python)

    def test_les_iso_gravees_reconnaissent_encore_le_kickstart(self):
        """L'amorce des ISO en service (install/bfos_amorce.py,
        `verifier_kickstart`) exige une ligne qui COMMENCE par
        `ostreecontainer` : le filet en document en ligne la porte."""
        import re
        self.assertTrue(re.compile(r"^ostreecontainer\s", re.M).search(self.ks))

    def test_script_embarque_arme_la_verification(self):
        self.assertIn('"signedIdentity": {"type": "matchRepository"}', self.ks)
        self.assertNotIn('{"type": "matchRepoDigestOrExact"}', self.ks)
        self.assertIn('REGISTRIES_D = "/etc/containers/registries.d"', self.ks)
        main = self.ks.index("def main(argv=None):")
        self.assertLess(self.ks.index("armer_verification_image(image_ref, exiger=False", main),
                        self.ks.index("policy = run(out=out,", main))

    def test_armer_pose_politique_registries_et_ligne_verifiee(self):
        """La vraie fonction du script servi, sur des chemins jetables."""
        import importlib.util
        import json
        import os
        import shutil
        import tempfile
        chemin = _render_kickstart.__globals__["_PROVISION_SCRIPT_PATH"]
        spec = importlib.util.spec_from_file_location("bfos_provision_essai", chemin)
        bp = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(bp)
        tmp = tempfile.mkdtemp(prefix="zt-essai-")
        self.addCleanup(shutil.rmtree, tmp, True)
        url = "ghcr.io/signee/blue-fox-os-signee:latest"
        c = {"policy_path": os.path.join(tmp, "policy.json"),
             "cle_path": os.path.join(tmp, "k.pub"),
             "include_path": os.path.join(tmp, "image.ks"),
             "registries_d": os.path.join(tmp, "containers", "registries.d"),
             "cle_secours_path": os.path.join(tmp, "secours.pub")}
        self.assertTrue(bp.armer_verification_image(
            url, chemin_iso=os.path.join(tmp, "absente.pub"), **c))
        with open(c["include_path"]) as fh:
            self.assertEqual(fh.read(), f"ostreecontainer --url={url} --transport=registry\n")
        with open(c["policy_path"]) as fh:
            regle = json.load(fh)["transports"]["docker"]["ghcr.io/signee"][0]
        self.assertEqual(regle["signedIdentity"], {"type": "matchRepository"})
        self.assertEqual(regle["keyPaths"], [c["cle_path"], c["cle_secours_path"]])
        self.assertNotIn("keyPath", regle)
        with open(os.path.join(c["registries_d"], "bfos-image.yaml")) as fh:
            self.assertEqual(fh.read(), "docker:\n  ghcr.io/signee:\n"
                                        "    use-sigstore-attachments: true\n")


def _charger_provision(nom):
    import importlib.util
    chemin = _render_kickstart.__globals__["_PROVISION_SCRIPT_PATH"]
    spec = importlib.util.spec_from_file_location(nom, chemin)
    bp = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(bp)
    return bp


@tagged("post_install", "-at_install")
class TestVariablesSures(TransactionCase):
    """Aucune variable de l'organisation
    n'entre brute dans le shell root du %pre, une commande kickstart ou le
    JSON du %post. Refus au RENDU, meme si la fiche a echappe a la contrainte
    de bf_policy (donnee d'avant, ecriture SQL)."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        company = cls.env["res.company"].create({"name": "Sure Co."})
        cls.org = cls.env["bf.policy.org"].create({
            "company_id": company.id, "domain": "sure.example", "slug": "sure",
            "oci_image_ref": "ghcr.io/sure/blue-fox-os-sure:latest",
            "authentik_device_url": "https://auth.sure.example/application/o/device/",
            "authentik_token_url": "https://auth.sure.example/application/o/token/",
            "oidc_client_id": "blue-fox-os",
        })

    def _vars(self, **kw):
        v = self.org._kickstart_vars()
        v.update(kw)
        return v

    def test_valeurs_de_production_et_des_essais_passent(self):
        orgs = self.env["bf.policy.org"].search([("oci_image_ref", "!=", False)])
        self.assertTrue(orgs)
        for org in orgs:
            if org.oci_image_ref:
                _render_kickstart(org._kickstart_vars())
        digest = "@sha256:" + "ab" * 32
        _render_kickstart(self._vars(OCI_IMAGE_REF="ghcr.io/sure/os:v1.1.0" + digest))

    def test_injections_refusees_au_rendu(self):
        cas = {
            "OCI_IMAGE_REF": ['ghcr.io/x/y:latest"; reboot; "', "ghcr.io/x/y:$(id)",
                              "ghcr.io/x/y:latest\nBFOSIMAGEEOF\nreboot",
                              "ghcr.io/x/y:latest --no-signature-verification",
                              "ghcr.io/x/y`id`", 'ghcr.io/x"$(id)"/y:latest',
                              "ghcr.io/$(id)/y", "ghcr.io/x y/z", "ghcr.io/x'/y", ""],
            "POLICY_URL": ['https://a.example/"$(id)"', "https://a.example/$HOME",
                           "https://a.example/\nreboot", "http://a.example/x",
                           "https://a.example/a b", "https://a.example/`id`"],
            "AUTHENTIK_DEVICE_URL": ['https://a.example/"', "https://a.example/\\"],
            "AUTHENTIK_TOKEN_URL": ["https://a.example/$(id)"],
            "OIDC_CLIENT_ID": ['blue"fox', "a b", "a$(id)"],
            "LANG": ['fr_CA.UTF-8"; id; "', "fr_CA.UTF-8 --x"],
            "ADDSUPPORT": ["en_CA.UTF-8\nreboot"],
            "KEYBOARD_VC": ["ca'; id; '", 'ca"', "ca x"],
            "KEYBOARD_X": ["'ca'\nreboot", "'ca' --x", '"$(id)"'],
            "TIMEZONE": ['America/Montreal"$(id)"', "UTC\n%end"],
            "TENANT_SLUG": ['bf",\n"x', "bf\nreboot"],
            "TENANT_DOMAIN": ['a.example", "image_ref": "x', "a.example/x"],
        }
        for cle, valeurs in cas.items():
            for valeur in valeurs:
                if cle == "OCI_IMAGE_REF" and valeur == "":
                    continue  # vide : le controleur sert 404 avant le rendu
                with self.assertRaises(ValueError, msg=f"{cle}={valeur!r}"):
                    _render_kickstart(self._vars(**{cle: valeur}))

    def test_nom_affiche_echappe_dans_le_commentaire_et_le_json(self):
        import json
        import re
        nom = 'Fox "Inc"\\\nJSON\nreboot %end\x85é'
        ks = _render_kickstart(self._vars(TENANT_NAME=nom))
        bloc = re.search(r"<<'JSON'\n(.*?)\nJSON\n", ks, re.S).group(1)
        self.assertEqual(json.loads(bloc)["tenant_name"], nom)
        self.assertEqual(json.loads(bloc)["image_ref"],
                         "ghcr.io/sure/blue-fox-os-sure:latest")
        ligne = [l for l in ks.splitlines() if l.startswith("# Tenant: ")]
        self.assertEqual(len(ligne), 1)
        self.assertFalse(re.search(r"(?m)^reboot$", ks))
        for sep in (" ", " ", "\x85"):
            self.assertNotIn(sep, ks)
        # Un nom ordinaire, accents compris, sort tel quel.
        ks = _render_kickstart(self._vars(TENANT_NAME="Société Renard Inc."))
        self.assertIn("# Tenant: Société Renard Inc.\n", ks)
        self.assertIn('"tenant_name": "Société Renard Inc.",', ks)

    def test_fiche_hors_contrainte_refusee_par_le_controleur(self):
        # Ecriture SQL : la contrainte de bf_policy ne joue pas.
        self.env.cr.execute(
            "UPDATE bf_policy_org SET oci_image_ref = %s WHERE id = %s",
            ('ghcr.io/sure/os:latest"; reboot; "', self.org.id))
        self.org.invalidate_recordset()
        with self.assertRaises(ValueError):
            _render_kickstart(self.org._kickstart_vars())


@tagged("post_install", "-at_install")
class TestMfaRefuseeEnClair(TransactionCase):
    """Un 403 « second factor required » se dit en clair sur la console
    de l'installateur, et le repli (poste autonome) reste."""

    def _erreur(self, code, corps):
        import io
        import urllib.error
        return urllib.error.HTTPError("https://x/api/v1/policy/me", code, "x", {},
                                      io.BytesIO(corps))

    def _essai(self, code, corps):
        bp = self.bp = _charger_provision("bfos_provision_m6")
        # Messages et pauses dans UN fil, pour en juger l'ordre.
        self.fil = fil = []

        def get(url, token):
            raise self._erreur(code, corps)
        with self.assertRaises(bp.ProvisionError) as ctx:
            bp.fetch_policy("https://x/api/v1/policy/me", "t", get=get,
                            sleep=lambda s: fil.append(("pause", s)),
                            out=lambda m: fil.append(("dit", m)))
        return str(ctx.exception), "".join(m for k, m in fil if k == "dit")

    def test_second_facteur_dit_en_clair(self):
        erreur, dit = self._essai(403, b'{"error": "second factor required"}')
        self.assertIn("Double authentification requise : activez-la dans Authentik puis", dit)
        self.assertIn("recommencez", dit)
        self.assertIn("403", erreur)
        self.assertIn("second factor required", erreur)

    def test_second_facteur_laisse_le_temps_de_lire(self):
        # Le message, PUIS la meme pause que pour une
        # image non signee, avant qu'Anaconda ne reprenne l'ecran.
        self._essai(403, b'{"error": "second factor required"}')
        self.assertEqual(self.fil, [("dit", self.bp.MESSAGE_MFA_REQUISE),
                                    ("pause", self.bp.PAUSE_IMAGE_NON_SIGNEE)])
        self.assertEqual(self.bp.PAUSE_MFA_REQUISE, self.bp.PAUSE_IMAGE_NON_SIGNEE)
        self.assertGreaterEqual(self.bp.PAUSE_MFA_REQUISE, 10)

    def test_autres_refus_inchanges(self):
        for code, corps in ((403, b'{"error": "not authorized"}'), (403, b"pas du json"),
                            (401, b'{"error": "second factor required"}'), (500, b"")):
            erreur, dit = self._essai(code, corps)
            self.assertEqual(erreur, f"policy fetch HTTP {code}")
            self.assertEqual(self.fil, [])


class _Res:
    def __init__(self, rc, stderr="", stdout=""):
        self.returncode, self.stderr, self.stdout = rc, stderr, stdout


@tagged("post_install", "-at_install")
class TestSignaturePrealable(TransactionCase):
    """Sonde legere et non bloquante de la signature, au meme juge que
    le telechargement (skopeo + notre politique), sans tirer l'image."""

    URL = "ghcr.io/signee/blue-fox-os-signee:latest"
    REJET = ('time="x" level=fatal msg="copying system image from manifest list: '
             'Source image rejected: A signature was required, but no signature exists"')
    ACCEPTE = ('time="x" level=fatal msg="trying to reuse blob sha256:68fe at destination: '
               'pinging container registry 127.0.0.1:1: dial tcp 127.0.0.1:1: '
               'connect: connection refused"')

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.bp = _charger_provision("bfos_provision_m1")

    def _sonde(self, res=None, exc=None, skopeo="/usr/bin/skopeo"):
        vus = []

        def run(cmd, delai):
            vus.append((cmd, delai))
            if exc:
                raise exc
            return res
        etat = self.bp.sonder_signature_image(
            self.URL, run=run, which=lambda n: skopeo,
            policy_path="/p/policy.json", registries_d="/p/registries.d")
        return etat, vus

    def test_commande_juge_sans_tirer_l_image(self):
        (etat, _d), vus = self._sonde(_Res(1, self.ACCEPTE))
        self.assertEqual(etat, "signee")
        cmd, delai = vus[0]
        self.assertEqual(cmd[:5], ["/usr/bin/skopeo", "--policy", "/p/policy.json",
                                   "--registries.d", "/p/registries.d"])
        self.assertIn("copy", cmd)
        self.assertEqual(cmd[-2], "docker://" + self.URL)
        self.assertEqual(cmd[-1], "docker://127.0.0.1:1/bfos-verification-prealable:essai")
        self.assertLessEqual(delai, 120)

    def test_verdicts(self):
        self.assertEqual(self._sonde(_Res(1, self.REJET))[0][0], "refusee")
        self.assertEqual(self._sonde(_Res(1, self.REJET.replace(
            "A signature was required, but no signature exists",
            "cryptographic signature verification failed: invalid signature")))[0][0],
            "refusee")
        self.assertEqual(self._sonde(_Res(0))[0][0], "signee")
        self.assertEqual(self._sonde(_Res(2, "manifest unknown"))[0][0], "inconnue")
        self.assertEqual(self._sonde(_Res(1, ""))[0][0], "inconnue")
        self.assertEqual(self._sonde(exc=OSError("timeout"))[0][0], "inconnue")
        etat, vus = self._sonde(skopeo=None)
        self.assertEqual(etat[0], "inconnue")
        self.assertEqual(vus, [])

    def test_refus_seulement_sur_un_verdict(self):
        # skopeo range sous « Source image rejected »
        # aussi une panne de LECTURE des signatures. Ce n'est pas un refus.
        rejet = 'time="x" level=fatal msg="Source image rejected: %s"'
        # Un seul verdict par motif, pour que chacun compte.
        refus = (
            "A signature was required, but no signature exists",
            "invalid signature when validating ASN.1 encoded signature",
            "Signature verification failed",
            "Signature for identity ghcr.io/x/y is not accepted",
            "Invalid signature format",  # casse : le verdict se lit en minuscules
        )
        for motif in refus:
            (etat, detail), _v = self._sonde(_Res(1, rejet % motif))
            self.assertEqual(etat, "refusee", motif)
            self.assertIn(motif, detail)
        pannes = (
            "reading signatures: downloading signatures for sha256:ab from "
            "ghcr.io/x/y: received unexpected HTTP status: 500 Internal Server Error",
            "reading signatures: received unexpected HTTP status: 503 Service Unavailable",
            "reading signatures: toomanyrequests: retry-after: 2s, 429 Too Many Requests",
            "reading signatures: dial tcp 140.82.1.1:443: i/o timeout",
        )
        for motif in pannes:
            (etat, detail), _v = self._sonde(_Res(1, rejet % motif))
            self.assertEqual(etat, "inconnue", motif)
            self.assertIn(motif[:30], detail)
        # Un verdict sans « Source image rejected » n'en est pas un (TLS du
        # manifeste, par exemple) : inconnue, comme avant.
        self.assertEqual(self._sonde(_Res(1, 'msg="pinging container registry ghcr.io: '
                                              'x509: certificate verification failed"'))[0][0],
                         "inconnue")

    def test_message_clair_quand_refusee(self):
        dit = []
        etat = self.bp.annoncer_signature(self.URL, dit.append,
                                          sonde=lambda u: ("refusee", "no signature exists"))
        self.assertEqual(etat, "refusee")
        texte = "".join(dit)
        self.assertIn("L'image du systeme n'est pas encore signee : reessayez dans quelques", texte)
        self.assertIn("minutes ou contactez votre administrateur.", texte)
        self.assertIn("no signature exists", texte)
        self.assertNotIn("pas reconnue", texte)
        dit = []
        self.bp.annoncer_signature(self.URL, dit.append, sonde=lambda u: ("signee", ""))
        self.assertNotIn("pas encore signee", "".join(dit))
        dit = []
        self.bp.annoncer_signature(self.URL, dit.append, sonde=lambda u: ("inconnue", "x"))
        self.assertIn("impossible", "".join(dit))

    def test_signature_presente_mais_non_reconnue(self):
        # Une mauvaise cle ou identite n'est pas « pas encore
        # signee » (attendre ne sert a rien). Message distinct, en ASCII.
        self.assertTrue(self.bp.MESSAGE_SIGNATURE_NON_RECONNUE.isascii())
        for detail in ("Source image rejected: invalid signature when validating",
                       "Source image rejected: Signature verification failed",
                       "Source image rejected: Signature for identity x is not accepted",
                       "Source image rejected: cryptographic signature verification failed"):
            for fonction in ("annoncer_signature", "rappeler_signature"):
                dit = []
                kw = {"sleep": lambda s: None} if fonction == "rappeler_signature" else {}
                getattr(self.bp, fonction)(self.URL, dit.append,
                                           sonde=lambda u, d=detail: ("refusee", d), **kw)
                texte = "".join(dit)
                self.assertIn("La signature de l'image du systeme n'est pas reconnue", texte,
                              (fonction, detail))
                self.assertIn("contactez", texte)
                self.assertNotIn("pas encore signee", texte, (fonction, detail))
        self.assertIs(self.bp.message_de_refus("A signature was required, but NO SIGNATURE "
                                               "EXISTS"), self.bp.MESSAGE_IMAGE_NON_SIGNEE)

    def test_detail_est_la_ligne_du_verdict(self):
        sortie = ('time="x" level=fatal msg="Source image rejected: A signature was '
                  'required, but no signature exists"\ntime="x" level=debug msg="fin"')
        etat, detail = self.bp.sonder_signature_image(
            self.URL, run=lambda c, t: _Res(1, sortie), which=lambda n: "/usr/bin/skopeo",
            policy_path="/p", registries_d="/r")
        self.assertEqual(etat, "refusee")
        self.assertIn("no signature exists", detail)
        self.assertIs(self.bp.message_de_refus(detail), self.bp.MESSAGE_IMAGE_NON_SIGNEE)

    def test_rappel_resonde_et_laisse_lire(self):
        pauses, dit = [], []
        self.assertEqual(self.bp.rappeler_signature(
            self.URL, dit.append, sonde=lambda u: ("refusee", "no signature exists"),
            sleep=pauses.append), "refusee")
        self.assertEqual(pauses, [self.bp.PAUSE_IMAGE_NON_SIGNEE])
        self.assertIn("pas encore signee", "".join(dit))
        pauses, dit = [], []
        self.bp.rappeler_signature(self.URL, dit.append,
                                   sonde=lambda u: ("signee", ""), sleep=pauses.append)
        self.assertEqual(pauses, [])
        self.assertIn("maintenant publiee", "".join(dit))

    def _main(self, verdicts):
        """main() du script servi, sur des chemins jetables, sans reseau."""
        import os
        import shutil
        import tempfile
        bp = _charger_provision("bfos_provision_m1_main")
        tmp = tempfile.mkdtemp(prefix="zt-")
        self.addCleanup(shutil.rmtree, tmp, True)
        include = os.path.join(tmp, "image.ks")
        with open(include, "w") as fh:
            fh.write("ostreecontainer --url=x --transport=registry --no-signature-verification\n")
        reel = bp.armer_verification_image

        def armer(url, exiger=False, out=None):
            return reel(url, exiger=exiger, out=out,
                        chemin_iso=os.path.join(tmp, "absente.pub"),
                        policy_path=os.path.join(tmp, "policy.json"),
                        cle_path=os.path.join(tmp, "k.pub"), include_path=include,
                        registries_d=os.path.join(tmp, "registries.d"),
                        cle_secours_path=os.path.join(tmp, "secours.pub"))
        sondes, dit, pauses = list(verdicts), [], []
        bp.armer_verification_image = armer
        bp.sonder_signature_image = lambda url: sondes.pop(0)
        bp._console_writer = lambda: dit.append
        self.flux, self.poses, self.plans = [], [], []

        def run(**kw):
            self.flux.append(kw)  # flux d'appareil, puis inscription (after_policy)
            raise bp.ProvisionError("hors ligne")
        bp.run = run
        bp.write_private = lambda chemin, texte, *a, **k: self.poses.append(texte)
        bp.assurer_plan_de_partitionnement = lambda **kw: self.plans.append(kw)
        reel_rappel = bp.rappeler_signature
        bp.rappeler_signature = lambda url, out: reel_rappel(url, out, sleep=pauses.append)
        os.environ["BFOS_IMAGE_REF"] = self.URL
        self.addCleanup(os.environ.pop, "BFOS_IMAGE_REF", None)
        self.assertEqual(bp.main(), 0)
        with open(include) as fh:
            return fh.read(), "".join(dit), pauses, sondes

    def test_main_refusee_garde_la_ligne_verifiee(self):
        ligne, dit, pauses, reste = self._main([("refusee", "no signature exists"),
                                                ("refusee", "no signature exists")])
        self.assertEqual(ligne, f"ostreecontainer --url={self.URL} --transport=registry\n")
        self.assertNotIn("--no-signature-verification", ligne)
        self.assertEqual(dit.count("pas encore signee"), 2)
        self.assertEqual(len(pauses), 1)
        self.assertEqual(reste, [])
        # Ni flux d'appareil ni inscription pour une
        # installation qui ne peut pas aboutir ; politique de repli posee.
        self.assertEqual(self.flux, [])
        self.assertNotIn("using org fallback defaults", dit)
        self.assertIn("ni connexion ni inscription de cette machine", dit)
        import json
        self.assertEqual(json.loads(self.poses[0])["user"]["login"], "")
        self.assertEqual(len(self.plans), 1)

    def test_main_signature_non_reconnue_meme_garde(self):
        _l, dit, _p, _r = self._main([("refusee", "invalid signature"),
                                      ("refusee", "invalid signature")])
        self.assertEqual(self.flux, [])
        self.assertEqual(dit.count("n'est pas reconnue"), 2)
        self.assertNotIn("pas encore signee", dit)

    def test_main_inconnue_garde_le_flux(self):
        # La sonde n'a rien juge : on authentifie et on inscrit comme avant.
        ligne, dit, pauses, reste = self._main([("inconnue", "500 Internal Server Error")])
        self.assertEqual(len(self.flux), 1)
        self.assertIn("after_policy", self.flux[0])
        self.assertIn("using org fallback defaults", dit)
        self.assertNotIn("ni connexion ni inscription", dit)
        self.assertNotIn("--no-signature-verification", ligne)
        self.assertEqual(pauses, [])

    def test_main_signee_ne_rappelle_rien(self):
        ligne, dit, pauses, reste = self._main([("signee", "")])
        self.assertEqual(len(self.flux), 1)
        self.assertNotIn("SANS la politique", dit)
        self.assertNotIn("--no-signature-verification", ligne)
        self.assertNotIn("pas encore signee", dit)
        self.assertEqual(pauses, [])

    def test_main_signature_arrivee_avant_la_fin(self):
        ligne, dit, pauses, reste = self._main([("refusee", "no signature exists"),
                                                ("signee", "")])
        self.assertEqual(dit.count("pas encore signee"), 1)
        self.assertIn("maintenant publiee", dit)
        # Aucun flux n'a tourne : l'operateur le sait.
        self.assertEqual(self.flux, [])
        self.assertIn("SANS la politique de l'organisation", dit)
        self.assertEqual(pauses, [])
        self.assertNotIn("--no-signature-verification", ligne)


@tagged("post_install", "-at_install")
class TestCleDeSecours(TransactionCase):
    """Cle de secours : la
    politique de l'installateur accepte la cle de publication OU la cle de
    secours, comme celle des postes (keyPaths)."""

    # sha256 de files/usr/share/bluefox/keys/cosign-images-secours.pub
    # (depot de l'image) et de cosign-images.pub.
    SECOURS_SHA256 = "448dc741d3979d96cc62e468c8d8a2b473f5f1302f8272f8fb9d7bed52b21709"
    PUBLICATION_SHA256 = "433f6ed287138e76dead0fdc7ffbc6483a3ca9d0823ef46623843d8efcf010f5"

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.bp = _charger_provision("bfos_provision_secours")

    def _armer(self, iso=None):
        import json
        import os
        import shutil
        import tempfile
        tmp = tempfile.mkdtemp(prefix="zt-secours-")
        self.addCleanup(shutil.rmtree, tmp, True)
        chemin_iso = os.path.join(tmp, "iso.pub")
        if iso:
            with open(chemin_iso, "w") as fh:
                fh.write(iso)
        c = {"policy_path": os.path.join(tmp, "policy.json"),
             "cle_path": os.path.join(tmp, "k.pub"),
             "cle_secours_path": os.path.join(tmp, "secours.pub"),
             "include_path": os.path.join(tmp, "image.ks"),
             "registries_d": os.path.join(tmp, "registries.d")}
        self.assertTrue(self.bp.armer_verification_image(
            "ghcr.io/acme/blue-fox-os-acme:latest",
            chemin_iso=chemin_iso, **c))
        with open(c["policy_path"]) as fh:
            regle = json.load(fh)["transports"]["docker"]["ghcr.io/acme"][0]
        lire = lambda p: open(p, encoding="utf-8").read()
        return regle, lire(c["cle_path"]), lire(c["cle_secours_path"]), c

    def test_constantes_sont_les_cles_de_l_image(self):
        import hashlib
        self.assertEqual(hashlib.sha256(self.bp.CLE_SECOURS_EMBARQUEE.encode()).hexdigest(),
                         self.SECOURS_SHA256)
        self.assertEqual(hashlib.sha256(self.bp.CLE_EMBARQUEE.encode()).hexdigest(),
                         self.PUBLICATION_SHA256)
        self.assertNotIn("PRIVATE", self.bp.CLE_SECOURS_EMBARQUEE)

    def test_deux_cles_dans_keypaths(self):
        regle, publication, secours, c = self._armer()
        self.assertEqual(regle["type"], "sigstoreSigned")
        self.assertEqual(regle["keyPaths"], [c["cle_path"], c["cle_secours_path"]])
        self.assertNotIn("keyPath", regle)
        self.assertEqual(publication, self.bp.CLE_EMBARQUEE)
        self.assertEqual(secours, self.bp.CLE_SECOURS_EMBARQUEE)

    def test_cle_d_iso_remplace_la_seule_publication(self):
        iso = "-----BEGIN PUBLIC KEY-----\nISO\n-----END PUBLIC KEY-----"
        regle, publication, secours, c = self._armer(iso=iso)
        self.assertIn("ISO", publication)
        self.assertEqual(secours, self.bp.CLE_SECOURS_EMBARQUEE)
        self.assertEqual(len(regle["keyPaths"]), 2)

    def test_chemins_par_defaut(self):
        import json
        pol = json.loads(self.bp.render_containers_policy(
            "ghcr.io/acme/blue-fox-os-acme:latest"))
        regle = pol["transports"]["docker"]["ghcr.io/acme"][0]
        self.assertEqual(regle["keyPaths"], ["/etc/pki/bfos-cosign.pub",
                                             "/etc/pki/bfos-cosign-secours.pub"])
