"""Formes du kickstart verifiees a la saisie.

Une fiche que le rendu refuserait (500 sur /blue-fox-install.ks devant la
machine) est refusee a l'enregistrement, par le MEME jugement que le rendu
(_variables_refusees sur _FORMES). Des valeurs courantes passent ; une fiche
d'avant n'est pas revalidee tant qu'on n'ecrit pas ses champs du kickstart.
"""

import re

from odoo.exceptions import ValidationError
from odoo.tests import TransactionCase, tagged

from odoo.addons.bf_zerotouch_install.controllers import main as ctl
from odoo.addons.bf_zerotouch_install.models import bf_policy_org as mod

COURANTES = {
    "oci_image_ref": "ghcr.io/exemple/blue-fox-os:latest",
    "locale": "fr_CA.UTF-8",
    "addsupport": "en_CA.UTF-8",
    "keymap": "ca",
    "keyboard_x": "'ca','us'",
    "timezone": "America/Montreal",
    "slug": "exemple",
    "domain": "exemple.example",
    "tenant_name": "Exemple Inc.",
    "authentik_device_url": "https://auth.exemple.example/application/o/device/",
    "authentik_token_url": "https://auth.exemple.example/application/o/token/",
    "oidc_client_id": "blue-fox-os",
}


@tagged("post_install", "-at_install")
class TestFormesASaisie(TransactionCase):

    def _org(self, nom_societe="Formes Co.", **vals):
        societe = self.env["res.company"].create({"name": nom_societe})
        donnees = dict(COURANTES, domain="formes.example", slug="formes",
                       tenant_name="Formes Inc.")
        donnees.update(vals)
        donnees["company_id"] = societe.id
        return self.env["bf.policy.org"].create(donnees)

    # ----------------------------------------------------- des valeurs courantes
    def test_valeurs_courantes_passent(self):
        org = self._org(**COURANTES)
        self.assertEqual(org._kickstart_vars()["KEYBOARD_X"], "'ca','us'")
        ctl._render_kickstart(org._kickstart_vars())
        # Variantes de clavier bien ecrites.
        for x in ("'ca'", "'ca(multix)','us'", "'us','ca(fr)'"):
            org.write({"keyboard_x": x})
        # Reecrire ses propres valeurs declenche la contrainte, qui doit les
        # accepter : une fiche deja en service ne se bloque pas elle-meme.
        org.write({c: org[c] for c in mod._CHAMPS_SURVEILLES if c != "company_id"})
        org.write({"company_id": org.company_id.id})
        ctl._render_kickstart(org._kickstart_vars())

    # ----------------------------------------------------- refus a la saisie
    def test_fiches_mal_saisies_refusees(self):
        cas = {
            "keyboard_x": ["'ca','cz (qwerty)'", "'ca' ,'us'", '"ca"', "'ca';id"],
            "timezone": ["America/Montreal ", " America/Montreal", "America/New York"],
            "domain": ["exemple.example/x", "https://exemple.example",
                       "a.example b", "a.example:99999x"],
            "tenant_name": ["Fox {{OCI_IMAGE_REF}}", "{{TENANT_SLUG}}"],
            "locale": ["fr_CA.UTF-8 "],
            "addsupport": ["en_CA.UTF-8 fr_CA"],
            "keymap": ["ca fr"],
            "slug": ["b f", 'bf"'],
            "authentik_device_url": ["http://auth.example/application/o/device/"],
            "authentik_token_url": ["https://auth.example/o/token/?x=$(id)"],
            "oidc_client_id": ["blue fox"],
        }
        libelles = self.env["bf.policy.org"]._fields
        for champ, valeurs in cas.items():
            for valeur in valeurs:
                with self.subTest(champ=champ, valeur=valeur):
                    with self.assertRaises(ValidationError) as ctx:
                        self._org(**{champ: valeur})
                    self.assertIn(libelles[champ].string, str(ctx.exception))
                    # Ce que la saisie refuse, le rendu le refusait (500).
                    org = self._org(nom_societe=f"Rendu {champ} {valeur}")
                    v = org._kickstart_vars()
                    cle = next(k for k, c in mod._CHAMP_DE.items() if c == champ)
                    v[cle] = valeur
                    if champ == "domain":
                        v["POLICY_URL"] = f"https://{valeur}/api/v1/policy/me"
                    with self.assertRaises(ValueError):
                        ctl._render_kickstart(v)

    def test_ecriture_refusee_sur_une_fiche_existante(self):
        org = self._org()
        for champ, valeur in (("keyboard_x", "'ca','cz (qwerty)'"),
                              ("timezone", "America/Montreal "),
                              ("tenant_name", "Fox {{X}}")):
            with self.subTest(champ=champ):
                with self.assertRaises(ValidationError):
                    org.write({champ: valeur})

    def test_nom_de_societe_en_repli(self):
        # Sans nom affiche, le kickstart porte le nom de la societe.
        with self.assertRaises(ValidationError):
            self._org(nom_societe="Renard {{TENANT_SLUG}}", tenant_name=False)
        org = self._org(nom_societe="Renard {accolades} simples", tenant_name=False)
        # Changer de societe revalide aussi (company_id surveille).
        autre = self.env["res.company"].create({"name": "Renard {{OCI_IMAGE_REF}}"})
        with self.assertRaises(ValidationError):
            org.write({"company_id": autre.id})

    def test_accepte_a_la_saisie_donc_rendu(self):
        # L'invariant : rien d'accepte a l'enregistrement ne fait 500 au rendu.
        candidats = {
            "keyboard_x": ["'ca','us'", "'ca(multix)'", "'ca','cz (qwerty)'", "ca,us",
                           "'ca'\n'us'", "'ca','us' ", ""],
            "timezone": ["UTC", "Etc/GMT+5", "America/Montreal\t", "America/Montréal"],
            "domain": ["a.example", "a.example:8443", "a.example/", "A.Example", "é.example"],
            "tenant_name": ["Société Renard", 'Fox "Inc"\n', "Fox {X}", "Fox {{x}}",
                            "Fox {{X}}"],
            "slug": ["a.b-c_d", "a b", ""],
        }
        acceptes = refuses = 0
        for champ, valeurs in candidats.items():
            for valeur in valeurs:
                with self.subTest(champ=champ, valeur=valeur):
                    try:
                        with self.env.cr.savepoint():
                            org = self._org(nom_societe=f"Inv {champ} {valeur!r}",
                                            **{champ: valeur})
                    except ValidationError:
                        refuses += 1
                        continue
                    acceptes += 1
                    ctl._render_kickstart(org._kickstart_vars())
        self.assertTrue(acceptes and refuses)

    # ------------------------------------------------- ne joue qu'a l'ecriture
    def test_sans_image_rien_n_est_juge_puis_l_image_revalide(self):
        org = self._org(oci_image_ref=False, timezone="America/Montreal ")
        with self.assertRaises(ValidationError):
            org.write({"oci_image_ref": COURANTES["oci_image_ref"]})

    def test_fiche_d_avant_non_revalidee_hors_de_ses_champs(self):
        # Comme une montee (-u) : la valeur est deja en base, rien ne la
        # relit tant qu'on n'ecrit pas un champ du kickstart.
        org = self._org()
        self.env.cr.execute("UPDATE bf_policy_org SET timezone = %s WHERE id = %s",
                            ("America/Montreal ", org.id))
        org.invalidate_recordset()
        org.write({"auto_lock_minutes": 5})
        with self.assertRaises(ValidationError):
            org.write({"keymap": "ca"})

    # ----------------------------------------------------------- une seule source
    def test_une_seule_source_des_formes(self):
        self.assertIs(mod._variables_refusees, ctl._variables_refusees)
        self.assertLessEqual(set(ctl._FORMES) | set(ctl._TEXTE_LIBRE), set(mod._CHAMP_DE))
        modele = self.env["bf.policy.org"]
        for champ in mod._CHAMPS_SURVEILLES:
            self.assertIn(champ, modele._fields)
        surveilles = {
            champ for meth in modele._constraint_methods
            for champ in getattr(meth, "_constrains", ())
            if getattr(meth, "__name__", "") == "_check_variables_kickstart"}
        self.assertEqual(surveilles, set(mod._CHAMPS_SURVEILLES))
        # Durcir une forme dans le controleur durcit la saisie, sans autre copie.
        org = self._org()
        ancienne = ctl._FORMES["TIMEZONE"]
        ctl._FORMES["TIMEZONE"] = re.compile(r"UTC")
        try:
            with self.assertRaises(ValidationError):
                org.write({"timezone": "America/Montreal"})
        finally:
            ctl._FORMES["TIMEZONE"] = ancienne

    def test_aide_du_clavier(self):
        aide = self.env["bf.policy.org"]._fields["keyboard_x"].help
        self.assertIn("'ca','us'", aide)
        self.assertIn("'ca(multix)'", aide)
        self.assertIn("without a space", aide)
