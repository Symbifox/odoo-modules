"""Secrets du %post --nochroot : seulement dans la racine du systeme installe.

Mesure a l'installation : la boucle `for ROOT in /mnt/sysroot /mnt/sysimage`
deposait une 2e copie de machine.json dans la racine PHYSIQUE d'ostree
(/sysroot/etc/bluefox/machine.json une fois demarre). On execute ici la vraie
section du gabarit rendu, sur deux fausses racines, plutot que de relire le texte.
"""
import importlib.util
import os
import re
import shutil
import subprocess
import tempfile

from odoo.tests import TransactionCase, tagged

from odoo.addons.bf_zerotouch_install.controllers.main import _render_kickstart

_DEBUT = "%post --nochroot --log=/tmp/bfos-provision-copy.log"


@tagged("post_install", "-at_install")
class TestRacineSecrets(TransactionCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        company = cls.env["res.company"].create({"name": "Racine Co."})
        org = cls.env["bf.policy.org"].create({
            "company_id": company.id, "domain": "racine.example", "slug": "racine",
            "oci_image_ref": "ghcr.io/racine/blue-fox-os:latest",
            "authentik_device_url": "https://auth.racine.example/application/o/device/",
            "authentik_token_url": "https://auth.racine.example/application/o/token/",
            "oidc_client_id": "blue-fox-os",
        })
        ks = _render_kickstart(org._kickstart_vars())
        debut = ks.index(_DEBUT)
        cls.section = ks[debut + len(_DEBUT):ks.index("\n%end", debut)]

    def _jouer(self, installee, lien=False, tpm=False):
        """installee : 'sysroot', 'sysimage' ou None (aucune ne porte os-release).
        lien : os-release en lien ABSOLU (ne se resout pas hors du systeme installe).
        tpm : le bloc TPM tourne, avec un systemd-cryptenroll factice."""
        tmp = tempfile.mkdtemp(prefix="zt-racine-")
        self.addCleanup(shutil.rmtree, tmp, True)
        mnt, stage = os.path.join(tmp, "mnt"), os.path.join(tmp, "stage")
        os.makedirs(stage)
        for nom in ("sysroot", "sysimage"):
            os.makedirs(os.path.join(mnt, nom, "boot", "efi"))
            os.makedirs(os.path.join(mnt, nom, "boot", "loader", "entries"))
            with open(os.path.join(mnt, nom, "boot", "loader", "entries", "a.conf"), "w") as h:
                h.write("options rhgb vconsole.keymap= quiet\n")
            if nom == installee:
                os.makedirs(os.path.join(mnt, nom, "usr", "lib"))
                osr = os.path.join(mnt, nom, "usr", "lib", "os-release")
                if lien:
                    os.symlink("/nulle-part/os-release", osr)
                else:
                    open(osr, "w").close()
                if tpm:
                    os.makedirs(os.path.join(mnt, nom, "etc"))
                    with open(os.path.join(mnt, nom, "etc", "crypttab"), "w") as h:
                        h.write("luks-abc UUID=abc none discard\n")
        for f in ("bfos-provision.json", "bfos-machine.json", "bfos-nc-credentials.json"):
            with open(os.path.join(stage, f), "w") as h:
                h.write("{}")
        env = dict(os.environ)
        if tpm:
            with open(os.path.join(stage, "bfos-tpm-enrol"), "w"):
                pass
            with open(os.path.join(stage, "bfos-autopart.ks"), "w") as h:
                h.write("autopart --type=btrfs --encrypted --passphrase=ABCD-EFGH\n")
            bin_ = os.path.join(tmp, "bin")
            os.makedirs(os.path.join(tmp, "uuid"))
            open(os.path.join(tmp, "uuid", "abc"), "w").close()
            os.makedirs(bin_)
            faux = os.path.join(bin_, "systemd-cryptenroll")
            with open(faux, "w") as h:
                h.write("#!/bin/sh\necho \"$@\" > %s/enrole\n" % tmp)
            os.chmod(faux, 0o755)
            env["PATH"] = bin_ + os.pathsep + env.get("PATH", "")
        script = (self.section.replace("/tmp/bfos-", stage + "/bfos-")
                  .replace("/dev/disk/by-uuid/", os.path.join(tmp, "uuid") + "/")
                  .replace("/mnt/", mnt + "/"))
        r = subprocess.run(["bash", "-c", script], capture_output=True, text=True, timeout=60, env=env)
        self.assertEqual(r.returncode, 0, r.stderr)
        return mnt, r.stdout

    @staticmethod
    def _secrets(racine):
        chemins = ("etc/bluefox/machine.json",
                   "var/lib/bluefox-welcome/provisioning.json",
                   "var/lib/bluefox-welcome/nc-credentials.json")
        return [c for c in chemins if os.path.exists(os.path.join(racine, c))]

    def test_secrets_dans_la_seule_racine_installee(self):
        for installee, physique in (("sysroot", "sysimage"), ("sysimage", "sysroot")):
            mnt, sortie = self._jouer(installee)
            self.assertEqual(len(self._secrets(os.path.join(mnt, installee))), 3, installee)
            self.assertEqual(self._secrets(os.path.join(mnt, physique)), [], installee)
            # 0600 et 0700 conserves.
            mj = os.path.join(mnt, installee, "etc/bluefox/machine.json")
            self.assertEqual(os.stat(mj).st_mode & 0o777, 0o600)
            self.assertEqual(os.stat(os.path.dirname(mj)).st_mode & 0o777, 0o700)
            self.assertIn("racine du systeme installe : " + os.path.join(mnt, installee), sortie)
            # La gravure BFL4 et sa copie EFI vont toujours dans les DEUX racines.
            for nom in ("sysroot", "sysimage"):
                self.assertTrue(os.path.exists(os.path.join(
                    mnt, nom, "var/log/anaconda/bfosl4-installateur.log")), nom)
                self.assertTrue(os.path.exists(os.path.join(
                    mnt, nom, "boot/efi/bfosl4-installateur.log")), nom)
                with open(os.path.join(mnt, nom, "boot/loader/entries/a.conf")) as h:
                    # Le correctif BLS tourne toujours sur les deux racines : la cle vide est remplie.
                    self.assertNotIn("vconsole.keymap= ", h.read())

    def test_os_release_en_lien_absolu(self):
        mnt, _sortie = self._jouer("sysimage", lien=True)
        self.assertEqual(len(self._secrets(os.path.join(mnt, "sysimage"))), 3)
        self.assertEqual(self._secrets(os.path.join(mnt, "sysroot")), [])

    def test_tpm_enrole_la_racine_installee(self):
        """La racine installee en /mnt/sysimage : l'ancien ordre aurait lu le crypttab
        (absent) de /mnt/sysroot et n'aurait rien enrole."""
        mnt, _sortie = self._jouer("sysimage", tpm=True)
        tmp = os.path.dirname(mnt)
        self.assertTrue(os.path.exists(os.path.join(tmp, "enrole")))
        with open(os.path.join(mnt, "sysimage", "etc", "crypttab")) as h:
            self.assertIn("tpm2-device=auto", h.read())
        self.assertTrue(os.path.exists(os.path.join(
            mnt, "sysimage", "var/lib/bluefox-welcome/tpm-enrolled")))

    def test_disposition_inconnue_garde_les_deux_copies(self):
        mnt, _sortie = self._jouer(None)
        for nom in ("sysroot", "sysimage"):
            self.assertEqual(len(self._secrets(os.path.join(mnt, nom))), 3, nom)


@tagged("post_install", "-at_install")
class TestCompteSecoursHorsListe(TransactionCase):
    """plasma-login-manager ne liste que UID_MIN..UID_MAX : le compte de secours
    a un uid fixe au-dessus de 60000, dans le repli du gabarit comme dans la
    ligne reecrite par bfos_provision."""

    def _provision(self):
        chemin = os.path.join(os.path.dirname(os.path.dirname(__file__)), "data", "bfos_provision.py")
        spec = importlib.util.spec_from_file_location("bfos_provision_essai", chemin)
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        return mod

    def test_uid_hors_de_la_liste(self):
        p = self._provision()
        self.assertTrue(60706 <= p.UID_SECOURS <= 61183)
        with open(_render_kickstart.__globals__["_TEMPLATE_PATH"], encoding="utf-8") as f:
            repli = re.search(r"'(user --name=bfos-secours [^']*)'", f.read()).group(1)
        self.assertIn(f"--uid={p.UID_SECOURS} --gid={p.UID_SECOURS}", repli)
        d = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, d, True)
        for phrase in (None, "ABCD-EFGH-JKMN-PQRS-TVWX-YZ01"):
            ligne = open(p.write_compte(phrase, path=os.path.join(d, "c.ks"))).read()
            self.assertIn(f"--uid={p.UID_SECOURS} --gid={p.UID_SECOURS}", ligne)
