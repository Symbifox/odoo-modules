"""A consent request never brings an archived account back.

Before 18.0.6.3.0, `_ensure_portal_access` looked the contact's account up with
the default `active_test`: an ARCHIVED account was not found, and the method
went on to create one. With the archived account's login equal to the contact's
address, the creation failed on the unique login and the request email never
left; with another login, the contact got a second, ACTIVE portal account.
Either way, an account someone archived on purpose was not left alone.
"""

from odoo.tests.common import TransactionCase, tagged


@tagged("post_install", "-at_install")
class TestCompteArchive(TransactionCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.portal = cls.env.ref("base.group_portal")
        cls.Users = cls.env["res.users"].with_context(no_reset_password=True)

    def _contact(self, email):
        return self.env["res.partner"].create({"name": "Essai archive " + email, "email": email})

    def _comptes(self, partner):
        return self.env["res.users"].with_context(active_test=False).search(
            [("partner_id", "=", partner.id)])

    def _consentement(self, partner):
        return self.env["privacy.consent"].create({"subject_partner_id": partner.id})

    def _archive(self, partner, login):
        user = self.Users.create({
            "name": partner.name, "login": login, "partner_id": partner.id,
            "groups_id": [(6, 0, [self.portal.id])],
        })
        user.active = False
        return user

    def test_compte_archive_meme_login_reste_archive_sans_erreur(self):
        partner = self._contact("archivearchivea@example.com")
        user = self._archive(partner, partner.email)
        self._consentement(partner)._ensure_portal_access(partner)
        self.assertEqual(self._comptes(partner), user, "Aucun compte de plus.")
        self.assertFalse(user.active, "Le compte archivé le reste.")

    def test_compte_archive_autre_login_pas_de_second_compte(self):
        partner = self._contact("archivearchiveb@example.com")
        user = self._archive(partner, "ancien-login-archiveb")
        self._consentement(partner)._ensure_portal_access(partner)
        self.assertEqual(self._comptes(partner), user, "Aucun second compte actif.")
        self.assertFalse(user.active)

    def test_sans_compte_un_compte_portail_est_cree(self):
        partner = self._contact("neufarchive@example.com")
        self._consentement(partner)._ensure_portal_access(partner)
        compte = self._comptes(partner)
        self.assertEqual(len(compte), 1)
        self.assertTrue(compte.active)
        self.assertTrue(compte.has_group("base.group_portal"))

    def test_login_pris_par_un_autre_contact_ne_leve_pas(self):
        autre = self._contact("doublearchive@example.com")
        self.Users.create({
            "name": autre.name, "login": autre.email, "partner_id": autre.id,
            "groups_id": [(6, 0, [self.portal.id])],
        })
        partner = self._contact("Doublearchive@example.com")
        self._consentement(partner)._ensure_portal_access(partner)
        self.assertFalse(self._comptes(partner), "Aucun compte créé, et aucune erreur.")

    def test_login_en_casse_mixte_d_un_autre_contact_ne_leve_pas(self):
        """Odoo 18 garde la casse du login : `Mixte@Exemple` et `mixte@exemple`
        sont deux logins pour la base, mais un seul pour la personne."""
        autre = self._contact("Mixte_archive@Example.com")
        self.Users.create({
            "name": autre.name, "login": "Mixte_archive@Example.com", "partner_id": autre.id,
            "groups_id": [(6, 0, [self.portal.id])],
        })
        partner = self._contact("mixte_archive@example.com")
        self._consentement(partner)._ensure_portal_access(partner)
        self.assertFalse(self._comptes(partner), "Aucun second compte au même login, casse près.")

    def test_un_souligne_du_login_n_est_pas_un_joker(self):
        """`_` est un joker de LIKE : `ab_c` ne doit pas couvrir `abxc`."""
        autre = self._contact("jokerarchivexa@example.com")
        self.Users.create({
            "name": autre.name, "login": "jokerarchivexa@example.com", "partner_id": autre.id,
            "groups_id": [(6, 0, [self.portal.id])],
        })
        partner = self._contact("jokerarchive_a@example.com")
        self._consentement(partner)._ensure_portal_access(partner)
        self.assertEqual(len(self._comptes(partner)), 1, "Un login voisin n'empêche pas le compte.")

    def test_compte_actif_inchange(self):
        partner = self._contact("actifarchive@example.com")
        user = self.Users.create({
            "name": partner.name, "login": partner.email, "partner_id": partner.id,
            "groups_id": [(6, 0, [self.portal.id])],
        })
        self._consentement(partner)._ensure_portal_access(partner)
        self.assertEqual(self._comptes(partner), user)
        self.assertTrue(user.active)
