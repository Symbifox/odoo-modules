{
    "name": "Symbifox — Blue Fox OS Policy, Live USB Key",
    "version": "18.0.1.4.2",
    "category": "Tools",
    "summary": "Key escrow and one-time Odoo sign-in for the Blue Fox OS "
               "live USB key",
    "description": """
Symbifox — Blue Fox OS Policy, Live USB Key
===========================================
The Blue Fox OS live USB key opens a Linux session with a QR code (OAuth2
device flow, dedicated public client). The person chooses an ephemeral session
or a persistent profile: one LUKS2 file per person, on the key.

The key that decrypts that profile is never on the USB key and never typed: it
is escrowed here, encrypted like bf_policy's disk passphrases, and served after
the QR code by POST /api/v1/policy/live/profile-key. Revoking a profile erases
the escrowed key: the encrypted profile left on the USB key becomes unreadable.
That is the remote wipe.

With the same QR token, the live key also obtains a one-time Odoo sign-in link
(POST /api/v1/policy/live/login-link, valid 5 minutes): opened in the key's
browser (/odoo?bfos_login=...), it opens the person's Odoo session without
typing anything or asking again for the second factor, already done in
Authentik with the QR code. Since 18.0.1.3.0, Odoo itself requires `mfa` in
the token's `amr` claim before serving a profile key or issuing that link, and
a link only opens on a navigation started by the browser itself, never in a
browser already signed in as another user.

Since 18.0.1.4.0, a generic key (published on the Blue Fox OS site) asks for
the organisation's domain on first boot and reads its public configuration
at https://<domain>/bfos-live.json: issuer and OIDC client of the key,
allowed groups, Odoo, Nextcloud and vault addresses, branding.

Since 18.0.1.4.1, the module's source is in English and its French lives in
i18n/fr_CA.po: the Policy form read in English no longer shows French labels.

Since 18.0.1.4.2, the vault address is bf_policy's own field (vault_url, which
requires bf_policy 18.0.2.15.1), also served to installed machines;
live_vault_url is a writable alias of it, and the upgrade copies the former
value across.
    """,
    "author": "Les services de consultation Blue Fox, Inc.",
    "website": "https://symbifox.com",
    "license": "Other proprietary",  # Business Source License 1.1, see LICENSE
    "depends": ["bf_policy", "web"],
    "data": [
        "security/ir.model.access.csv",
        "views/bf_policy_live_views.xml",
    ],
    "auto_install": False,
    "installable": True,
    "application": False,
}
