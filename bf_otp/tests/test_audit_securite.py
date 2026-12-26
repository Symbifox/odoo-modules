"""Audit de sécurité du coffre de tokens.

Chaque essai fige un constat de l'audit, le geste passait encore en
18.0.12.3.2 ; il est refusé ici. A et B : internes, non
administrateurs, tous deux dans `group_otp_user`.
"""
from datetime import timedelta

from odoo import fields
from odoo.exceptions import AccessError, UserError, ValidationError
from odoo.tests import TransactionCase, new_test_user, tagged

from ..models.bf_otp_token import ressemble_a_une_graine

CHIFFRE = "vhpN7+X+ut2MHTsYL6BUA7A5F5Rf/aa="
IV = "aXYxMjM0NTY3ODkw"
SEL = "c2VsMTIzNDU2Nzg5MDEy"


@tagged("post_install", "-at_install", "audit_securite")
class TestAuditSecurite(TransactionCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        g = "base.group_user,bf_otp.group_otp_user"
        cls.a = new_test_user(cls.env, login="audit_otp_a", groups=g)
        cls.b = new_test_user(cls.env, login="audit_otp_b", groups=g)
        for u in (cls.a, cls.b):
            cls.env["bf.otp.vault"].with_user(u).create_my_vault(SEL, 600000, CHIFFRE, IV)

    def _en(self, user, model):
        self.env.invalidate_all()
        return self.env[model].with_user(user)

    def _token(self, user, **kw):
        vals = {"name": f"compte-{user.login}@exemple.invalid", "issuer": "Fictif",
                "secret_cipher": CHIFFRE, "secret_iv": IV, **kw}
        return self.env["bf.otp.token"].browse(
            self._en(user, "bf.otp.token").save_token(vals))

    # -- 1. Le propriétaire ne s'écrit pas à la main -----------------------------

    def test_a_ne_glisse_pas_son_token_dans_la_liste_de_b(self):
        t = self._token(self.a)
        with self.assertRaises(AccessError):
            self._en(self.a, "bf.otp.token").browse(t.id).write({"user_id": self.b.id})
        self.assertEqual(t.user_id, self.a)
        noms = [x["name"] for x in self._en(self.b, "bf.otp.token").load_my_tokens()]
        self.assertNotIn(t.name, noms)

    def test_a_ne_glisse_pas_sa_cle_ni_son_code_chez_b(self):
        V = self._en(self.a, "bf.otp.vault")
        cid = V.add_credential("clé", "cred-a", "c2Vs", CHIFFRE, IV)
        rid = V.add_recovery("enveloppe", "c2Vs", 600000, CHIFFRE, IV)
        for modele, i in (("bf.otp.credential", cid), ("bf.otp.recovery", rid)):
            with self.subTest(modele=modele):
                with self.assertRaises(AccessError):
                    self._en(self.a, modele).browse(i).write({"user_id": self.b.id})
                self.assertFalse(self._en(self.b, modele).search([("id", "=", i)]))

    def test_le_proprietaire_se_lit_toujours_sur_le_coffre(self):
        """Le geste ordinaire ne passe jamais par `user_id` : il continue de marcher."""
        t = self._token(self.a)
        self._en(self.a, "bf.otp.token").save_token({"issuer": "Renommé"}, token_id=t.id)
        self.assertEqual(t.issuer, "Renommé")
        self.assertEqual(t.user_id, self.a)

    # -- 2. Un appareil révoqué ne se rallume pas par RPC --------------------------

    def _appareil(self, user):
        return self.env["bf.otp.device"].sudo().create({
            "user_id": user.id, "name": "Téléphone fictif", "token_hash": "e" * 64})

    def test_le_proprietaire_ne_rallume_pas_un_appareil_revoque(self):
        dev = self._appareil(self.a)
        dev.write({"active": False})
        D = self._en(self.a, "bf.otp.device").with_context(active_test=False)
        with self.assertRaises(AccessError):
            D.browse(dev.id).write({"active": True})
        self.assertFalse(dev.active)

    def test_le_proprietaire_ne_repousse_pas_la_peremption(self):
        dev = self._appareil(self.a)
        with self.assertRaises(AccessError):
            self._en(self.a, "bf.otp.device").browse(dev.id).write(
                {"last_seen": fields.Datetime.now() + timedelta(days=3650)})

    def test_eteindre_reste_permis_au_proprietaire(self):
        """La page portail révoque sous l'identité de la personne : ça reste permis."""
        dev = self._appareil(self.a)
        self._en(self.a, "bf.otp.device").browse(dev.id).write({"active": False})
        self.assertFalse(dev.active)

    # -- 3. On ne rattache qu'à ce qu'on peut lire -------------------------------

    def _projet_prive(self):
        return self.env["project.project"].sudo().create({
            "name": "Projet confidentiel d'audit", "privacy_visibility": "followers",
            "user_id": False})

    def test_rattacher_a_un_projet_illisible_ne_revele_pas_son_nom(self):
        p = self._projet_prive()
        self.assertFalse(self._en(self.a, "project.project").search([("id", "=", p.id)]),
                         "prémisse : A ne lit pas ce projet")
        t = self._token(self.a)
        with self.assertRaises(AccessError):
            self._en(self.a, "bf.otp.token").save_token({"project_id": p.id}, token_id=t.id)
        with self.assertRaises(AccessError):
            self._token(self.a, name="neuf@exemple.invalid", project_id=p.id)
        with self.assertRaises(AccessError):
            self._en(self.a, "bf.otp.token").import_tokens([{
                "name": "importe@exemple.invalid", "project_id": p.id,
                "secret_cipher": CHIFFRE, "secret_iv": IV}])

    def test_un_rattachement_devenu_illisible_n_empeche_pas_de_modifier(self):
        """Le coffre renvoie `project_id` inchangé à chaque
        enregistrement. Un projet devenu illisible ne doit pas figer le token."""
        p = self._projet_prive()
        t = self.env["bf.otp.token"].browse(self._token(self.a).id)
        t.sudo().project_id = p
        self._en(self.a, "bf.otp.token").save_token(
            {"issuer": "Renommé", "project_id": p.id}, token_id=t.id)
        self.assertEqual(t.issuer, "Renommé")
        self.assertEqual(t.project_id, p)

    def test_rattacher_a_un_projet_lisible_marche_encore(self):
        p = self.env["project.project"].sudo().create({
            "name": "Projet ouvert d'audit", "privacy_visibility": "employees"})
        t = self._token(self.a, project_id=p.id)
        lu = [x for x in self._en(self.a, "bf.otp.token").load_my_tokens() if x["id"] == t.id]
        self.assertEqual(lu[0]["project_id"][0], p.id)

    # -- 4. Le plancher de PBKDF2 se tient au serveur -----------------------------

    def test_un_coffre_a_une_iteration_est_refuse(self):
        c = new_test_user(self.env, login="audit_otp_c",
                          groups="base.group_user,bf_otp.group_otp_user")
        with self.assertRaises(ValidationError):
            self._en(c, "bf.otp.vault").create_my_vault(SEL, 1, CHIFFRE, IV)

    def test_un_code_de_releve_a_une_iteration_est_refuse(self):
        with self.assertRaises(ValidationError):
            self._en(self.a, "bf.otp.vault").add_recovery("env", "c2Vs", 1000, CHIFFRE, IV)

    # -- 5. Supprimer le coffre ne vide pas la corbeille en silence ----------------

    def test_un_coffre_dont_tout_est_a_la_corbeille_ne_se_supprime_pas(self):
        t = self._token(self.a)
        self._en(self.a, "bf.otp.token").delete_token(t.id)
        coffre = self._en(self.a, "bf.otp.vault").search([("user_id", "=", self.a.id)])
        with self.assertRaises(UserError):
            coffre.unlink()
        self.assertTrue(t.exists())

    # -- 6. La recherche de rattachement est bornée -------------------------------

    def test_la_recherche_de_rattachement_est_bornee(self):
        for i in range(60):
            self.env["res.partner"].create({"name": f"Client d'audit {i:02d}"})
        rendus = self._en(self.a, "bf.otp.token").name_search_targets(
            "res.partner", "Client d'audit", 10 ** 6)
        self.assertEqual(len(rendus), 50)

    # -- 7. Le garde reconnaît une graine en minuscules ou par paquets ------------

    def test_le_garde_reconnait_les_graines_ecrites_autrement(self):
        for graine in ("JBSWY3DPEHPK3PXP", "jbswy3dpehpk3pxp",
                       "JBSW Y3DP EHPK 3PXP", "jbsw-y3dp-ehpk-3pxp",
                       "otpauth://totp/X?secret=JBSWY3DPEHPK3PXP"):
            with self.subTest(graine=graine):
                self.assertTrue(ressemble_a_une_graine(graine))
                with self.assertRaises(ValidationError):
                    self._token(self.a, name=f"g-{graine[:8]}", secret_cipher=graine)

    def test_le_garde_laisse_passer_du_vrai_chiffre(self):
        import base64
        import os
        for _ in range(200):
            chiffre = base64.b64encode(os.urandom(40)).decode()
            self.assertFalse(ressemble_a_une_graine(chiffre), chiffre)
