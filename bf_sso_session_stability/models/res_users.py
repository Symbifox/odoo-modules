from odoo import models


class ResUsers(models.Model):
    _inherit = "res.users"

    def _get_session_token_fields(self):
        """Keep Odoo sessions alive across an SSO sign-in on another device.

        `auth_oauth` adds `oauth_access_token` here, and rewrites it on every
        OIDC sign-in (`_auth_oauth_signin`). Since `_compute_session_token`
        keys its HMAC on these fields, that rewrite invalidates every session
        of the user except the one being created.
        """
        return super()._get_session_token_fields() - {"oauth_access_token"}
