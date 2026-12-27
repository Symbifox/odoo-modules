from odoo.tests import TransactionCase, tagged


@tagged("post_install", "-at_install")
class TestSessionToken(TransactionCase):
    """Both sides of the trade-off: a new SSO token keeps the other sessions,
    a password change still ends them."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.user = cls.env["res.users"].create(
            {"name": "Session test", "login": "session-essai@example.com"}
        )
        cls.sid = "a" * 40

    def _token(self):
        # The token is computed in SQL: what the ORM still holds must reach
        # the database first, or the old value would be measured.
        self.env.flush_all()
        self.env.registry.clear_cache()
        return self.user._compute_session_token(self.sid)

    def test_the_access_token_is_not_a_session_field(self):
        champs = self.user._get_session_token_fields()
        self.assertNotIn("oauth_access_token", champs)
        self.assertTrue({"login", "password", "active"} <= champs)

    def test_a_new_sso_token_keeps_the_session(self):
        avant = self._token()
        self.assertTrue(avant)
        self.user.sudo().write({"oauth_access_token": "jeton-un"})
        self.user.sudo().write({"oauth_access_token": "jeton-deux"})
        self.assertEqual(self._token(), avant)

    def test_a_password_change_still_ends_the_session(self):
        avant = self._token()
        self.user.sudo().write({"password": "un-autre-mot-de-passe-1"})
        self.assertNotEqual(self._token(), avant)
