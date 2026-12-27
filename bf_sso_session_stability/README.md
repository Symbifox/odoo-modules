# SSO session stability (`bf_sso_session_stability`)

Stops an SSO (OpenID Connect) sign-in on one device from logging the same user
out of Odoo everywhere else.

## The problem

In `auth_oauth` (`models/res_users.py`):

- `_auth_oauth_signin()` writes the new `oauth_access_token` on **every**
  OIDC sign-in;
- `_get_session_token_fields()` returns `super() | {'oauth_access_token'}`.

`res.users._compute_session_token(sid)` builds an HMAC whose **key** is made of
those fields and whose **message** is the session id. Rewriting the token
changes the key for every session of that user at once: each stored
`session_token` stops matching and `odoo.service.security.check_session()`
rejects it.

In practice, signing in through the identity provider on a phone logs the user
out of Odoo on their desktops and every other browser. Each of those then signs
in again, which logs the phone out in turn. With several devices in use, the
logouts never stop.

## What the module does

It removes `oauth_access_token` from `_get_session_token_fields()`.

| Field | Still invalidates sessions | Source |
|---|---|---|
| `login`, `password`, `active`, `id` | yes | `base` |
| `totp_secret` | yes | `auth_totp` |
| `oauth_access_token` | **no** | removed here |

`oauth_access_token` stays in `USER_PRIVATE_FIELDS`, which
`_get_invalidation_fields()` expands, so the registry cache for
`_compute_session_token` is still cleared when the field is written. Only the
session invalidation side effect goes away.

**Trade-off:** rotating the provider's access token no longer ends live Odoo
sessions. Revoke instead by deactivating the user in Odoo, changing the
password, rotating `totp_secret`, or ending the session at the identity
provider, which stops any further sign-in.

## Installing

A pure Python override: no field, no view, no data file. Installing it changes
the HMAC key once, so **every existing Odoo session is ended at install time**,
and again at uninstall. Everyone signs in once more, then sessions stick.

## Requirements

`auth_oauth` (core) and `auth_oidc` (OCA `server-auth`), which needs the
`python-jose` library.

## Related

`bf_session_cookie_domain` handles the same symptom from the multi-host side
(apex, `www.` and `odoo.` each starting their own OIDC flow) by sharing the
`session_id` cookie across subdomains.

## Licence

LGPL-3, see `LICENSE`.
