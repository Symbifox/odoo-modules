# Authentik: offboarding (`bf_authentik_offboarding`)

When someone leaves, the team disables their account in Authentik. Until now
that did nothing in Odoo: `auth_oauth` *opens* sessions, it closes none, nothing
read the identity provider on a schedule, and a mobile token never asks it.

This module closes that gap. Once an hour it reads the accounts **disabled** in
Authentik and archives the matching Odoo user. Archiving is what the mobile
apps' device registries already honour: a token held by an inactive user stops
resolving. One gesture at departure, on the side where teams already make it.

## It archives fewer accounts than you think, never more

A bridge that gets this wrong does not inconvenience someone: it locks out a
person who is working, and at worst the whole company. Five guards. In the
code, matching and guard 4's per-user check come first, then guard 3, the batch
size, the batch-wide last-internal-user check, and finally whether the bridge
is armed:

1. **Disarmed by default.** Without `bf_authentik.archive_enabled`, each pass
   only *logs* what it would have archived. That is the state you get by
   configuring nothing.
2. **Matching by a strong key only.** The Authentik e-mail address, compared
   with the user's `oauth_uid` (which holds the address when the Authentik
   provider sends the e-mail as subject) and then with
   `login`, case-insensitively and **exactly**: the database narrows the search,
   then the match is confirmed character for character in Python, so neither
   `LIKE` wildcards nor accent folding (`unaccent`) can widen it. An Authentik
   account without an address matches nothing, which rules out service
   accounts and outposts without a list of names to maintain. If an address
   matches two Odoo users, neither is archived.
3. **An address still held by an active Authentik account is not a
   departure.** Before archiving, the bridge reads the list of *active*
   Authentik accounts once and compares addresses case-insensitively; a match
   spares that person, and an unreadable, malformed or truncated list archives
   nobody. A disabled account that borrows a colleague's address therefore does
   not archive the colleague.
4. **Never the superuser, and never the last active internal users.** The
   check is made on the whole batch: a pass that would leave no active
   internal user archives nobody.
5. **A batch that is too large is refused whole.** Counted after guard 3 (old
   accounts it spared do not count), above `bf_authentik.archive_max`
   (3 by default) the pass archives **nothing** and
   logs an error. A mass deactivation at the IdP, an expired token returning an
   empty page or a wrong domain must not empty the company at once.

Portal users are never touched (`share = False` only).

## Configuration

System parameters (Settings › Technical › System Parameters):

| Key | Value |
|---|---|
| `bf_authentik.base_url` | Your Authentik address, e.g. `https://auth.example.com` |
| `bf_authentik.api_token` | An Authentik API token whose role can **view all users** |
| `bf_authentik.archive_enabled` | `1`, `true`, `yes`, `oui` or `vrai` to arm; anything else (or nothing) is a dry run |
| `bf_authentik.archive_max` | Largest batch archived in one pass (default 3) |

The scheduled action "Départs : lire les comptes désactivés chez Authentik"
ships active. Without an address and a token it exits at once; without
`archive_enabled` it only logs. The address must be `https`: the API token
never travels in clear. The IdP is read with a 20-second timeout, redirects are
not followed (the token never leaves for another host), and an unreachable IdP
is a pass with no effect, not a recurring error.

Limits of the paging, both on the safe side: the bridge reads at most 5,000
accounts per list (50 pages of 100; fewer if Authentik's
`pagination_max_page_size` is lower). Above that many **active** accounts,
guard 3 cannot see the whole list and nothing is ever archived. Above that many
**disabled** accounts, the rest of the list is not read: the pass logs a
warning and reports `tronque` in its result.

⚠️ A token that sees only part of the users (partial RBAC) returns a partial
active list that the bridge cannot detect, and guard 3 then protects only whom
it sees. Give the token's role the right to view all users.

⚠️ What the bridge trusts is the address Authentik holds. Guard 3 covers a
disabled account that borrows a colleague's address while the colleague's own
account is active; it cannot cover a colleague who has no Authentik account at
all, nor an Odoo `oauth_uid` left stale after an address change at the IdP.
Where people may edit their own address in Authentik, keep `archive_enabled`
off until that edit is locked down. The last-internal-user guard counts active
internal users across companies and does not single out administrators.

## Requirements

* `base` only. `auth_oauth` is optional: when present, `oauth_uid` is used as
  the first key.

## Tests

```
odoo -d <db> -i bf_authentik_offboarding --test-enable --test-tags /bf_authentik_offboarding --stop-after-init
```

The IdP is never contacted: the read is replaced by a list in the tests. They
are written negative first, what must **not** be archived before what must.

## Languages

The module is written in French, the language it was built in; there is
nothing to translate into `fr_CA`.

## History

### 18.0.1.0.4

After a third review: an IdP response without the expected shape (no
`results` list, a redirect with a JSON body) is an error, never "no active
account"; the batch cap counts departures after guard 3; a truncated list of
disabled accounts is logged and reported.

### 18.0.1.0.3

The active accounts are read once per pass and compared case-insensitively.
Authentik's `email` filter is exact and case-sensitive: an old disabled
`marie.tremblay@` account archived Marie, active as `Marie.Tremblay@`.

### 18.0.1.0.2

Hardening after an adversarial review: the match is confirmed exactly in Python
after the search (with `unaccent`, full-width `＿` and `％` turned back into
wildcards, and `josé` matched `jose`); the last-internal-user guard applies to
the whole batch; an address still held by an active Authentik account is not a
departure; an account the response reports as active is skipped; the base URL
must be `https`; a non-text address no longer aborts the pass.

### 18.0.1.0.1

The address is matched literally. `=ilike` is a `LIKE`: unescaped, the disabled
account `j_hn@…` matched the Odoo user `john@…`, and anyone allowed to edit
their own address at the IdP could pick who left in their place.

### 18.0.1.0.0: first release

## Licence

Business Source License 1.1, see `LICENSE`. Production use for your own internal
operations is granted; providing it to third parties as a product or service
requires a separate agreement. Each version converts to LGPL-3.0-or-later on its
Change Date, stated in `LICENSE`.
