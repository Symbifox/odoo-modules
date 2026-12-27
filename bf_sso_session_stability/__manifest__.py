{
    "name": "SSO session stability",
    "version": "18.0.1.0.0",
    "category": "Tools",
    "summary": "Stop an SSO sign-in on one device from logging the user out everywhere else",
    "description": """
        Core `auth_oauth` puts `oauth_access_token` in
        `_get_session_token_fields()`, and `_auth_oauth_signin` rewrites that
        field on every single OIDC sign-in. Because the session token is an
        HMAC keyed on those fields, signing in through the identity provider on one device
        recomputes the key and invalidates the sessions of every *other*
        device and browser of the same user. With five devices in rotation the
        result is a permanent round-robin logout.

        This module drops `oauth_access_token` from the session token fields.
        `login`, `password` and `active` stay in, so a password change or a
        deactivated user still kills every session. `totp_secret` stays in too
        (added by `auth_totp`). The field also remains in
        `USER_PRIVATE_FIELDS`, so `_get_invalidation_fields()` still clears the
        registry cache when it is written.

        Trade-off: a new access token from the identity provider no longer
        ends live Odoo sessions. To revoke, deactivate the Odoo user or change
        the password; ending the session at the identity provider only stops
        further sign-ins. Installing, and uninstalling, the module ends every
        existing session once.
    """,
    "author": "Les services de consultation Blue Fox, Inc.",
    "website": "https://symbifox.com",
    "license": "LGPL-3",
    "depends": ["auth_oauth", "auth_oidc"],
    "auto_install": False,
    "installable": True,
    "application": False,
}
