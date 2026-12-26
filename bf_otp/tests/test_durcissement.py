"""Durcissements laissés ouverts par l'audit de sécurité du coffre, 18.0.12.4.1.

B : les cinq règles « own only » sont globales. C (presse-papiers) vit dans le JS.
D : la sonde publique n'annonce plus la version exacte du module.
"""
import importlib.util
import json
import pathlib

from odoo.tests import HttpCase, TransactionCase, new_test_user, tagged

CHIFFRE = "vhpN7+X+ut2MHTsYL6BUA7A5F5Rf/aa="
IV = "aXYxMjM0NTY3ODkw"
SEL = "c2VsMTIzNDU2Nzg5MDEy"

REGLES = (
    "bf_otp.rule_otp_vault_own",
    "bf_otp.rule_otp_token_own",
    "bf_otp.rule_otp_credential_own",
    "bf_otp.rule_otp_recovery_own",
    "bf_otp.rule_otp_device_own",
)
MODELES = ("bf.otp.vault", "bf.otp.token", "bf.otp.credential", "bf.otp.recovery", "bf.otp.device")


def _migration():
    chemin = pathlib.Path(__file__).parent.parent / "migrations" / "18.0.12.4.1" / "post-migrate.py"
    spec = importlib.util.spec_from_file_location("bf_otp_mig_12_4_1", chemin)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@tagged("post_install", "-at_install", "audit_securite")
class TestReglesGlobales(TransactionCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.a = new_test_user(cls.env, login="durci_otp_a",
                              groups="base.group_user,bf_otp.group_otp_user")
        V = cls.env["bf.otp.vault"].with_user(cls.a)
        V.create_my_vault(SEL, 600000, CHIFFRE, IV)
        V.add_credential("clé", "cred-durci-a", "c2Vs", CHIFFRE, IV)
        V.add_recovery("enveloppe", "c2Vs", 600000, CHIFFRE, IV)
        cls.env["bf.otp.token"].with_user(cls.a).save_token({
            "name": "compte@exemple.invalid", "issuer": "Fictif",
            "secret_cipher": CHIFFRE, "secret_iv": IV})
        cls.env["bf.otp.device"].sudo().create({
            "user_id": cls.a.id, "name": "Téléphone fictif", "token_hash": "d" * 64})
        # C n'est PAS dans le groupe du coffre : un autre groupe lui donne la
        # lecture des cinq modèles, comme une ACL ajoutée à la main.
        cls.autre = cls.env["res.groups"].create({"name": "Lecture des coffres (essai)"})
        for modele in MODELES:
            cls.env["ir.model.access"].create({
                "name": f"essai {modele}", "group_id": cls.autre.id, "perm_read": True,
                "model_id": cls.env["ir.model"]._get_id(modele)})
        cls.c = new_test_user(cls.env, login="durci_otp_c", groups="base.group_user")
        cls.c.groups_id = [(4, cls.autre.id)]

    def test_les_cinq_regles_sont_globales(self):
        for xmlid in REGLES:
            with self.subTest(regle=xmlid):
                regle = self.env.ref(xmlid)
                self.assertFalse(regle.groups)
                self.assertTrue(regle["global"])

    def test_un_acces_par_un_autre_groupe_ne_voit_aucun_coffre(self):
        self.env.invalidate_all()
        for modele in MODELES:
            with self.subTest(modele=modele):
                # Le témoin : la donnée existe bien, sinon « rien vu » ne prouverait rien.
                self.assertTrue(self.env[modele].sudo().with_context(active_test=False)
                                .search_count([("user_id", "=", self.a.id)]))
                self.assertFalse(self.env[modele].with_user(self.c).search([]))

    def test_le_proprietaire_voit_toujours_les_siens(self):
        self.env.invalidate_all()
        for modele in MODELES:
            with self.subTest(modele=modele):
                self.assertTrue(self.env[modele].with_user(self.a).search([]))

    def test_la_migration_ne_retire_que_le_groupe_livre(self):
        groupe = self.env.ref("bf_otp.group_otp_user")
        livree, retouchee = (self.env.ref(x) for x in REGLES[:2])
        livree.groups = [(6, 0, groupe.ids)]
        retouchee.groups = [(6, 0, self.autre.ids)]
        _migration().migrate(self.env.cr, "18.0.12.4.0")
        self.env.invalidate_all()
        self.assertFalse(livree.groups)
        self.assertEqual(retouchee.groups, self.autre)

    def test_la_migration_ne_fait_rien_a_l_installation(self):
        regle = self.env.ref(REGLES[0])
        regle.groups = [(6, 0, self.env.ref("bf_otp.group_otp_user").ids)]
        _migration().migrate(self.env.cr, None)
        self.assertTrue(regle.groups)


@tagged("post_install", "-at_install", "audit_securite")
class TestPingSansVersion(HttpCase):

    def test_la_sonde_publique_ne_dit_plus_la_version(self):
        rep = self.url_open("/bf_otp/mobile/v1/ping")
        self.assertEqual(rep.status_code, 200)
        corps = json.loads(rep.content)
        self.assertNotIn("version", corps)
        # Le contrat, lui, reste annoncé, et l'app en a besoin.
        for cle in ("api", "rp_id", "pkce", "wipe_after_days"):
            self.assertIn(cle, corps)
