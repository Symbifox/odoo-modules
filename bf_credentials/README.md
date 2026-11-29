# Blue Fox Credentials

The passwords, API keys and key files a project needs, encrypted at rest, with an
expiry calendar and a rotation that leaves a trace.

*Developed and maintained by [Blue Fox Inc.](https://bluefoxconsultant.com) This
module stores secrets at rest — see [SECURITY.md](SECURITY.md) for the trust model,
including what Fernet here does **not** protect against.*

> **Extracted from `project_knowledge_matrix` 18.0.13.0.0.** The models, their table
> and their external IDs were **reassigned**, never recreated. Since 18.0.3.0.0 the
> encryption key lives **outside the database** (environment or `odoo.conf`), so a
> `pg_dump` no longer carries the key alongside the ciphertext it protects.
> See [Configuring the encryption key](#configuring-the-encryption-key).

## Overview

- **Encrypted at rest** — Fernet symmetric encryption for passwords and API keys; the
  plaintext columns do not exist
- **Key files as attachments** — SSH keys, certificates (`.pem`, `.key`, `.p12`,
  `.ppk`), never a table column
- **Nine credential types**, each showing only the fields it needs
- **Expiry calendar** — a daily pass moves credentials *out of* the active state, into
  "expiring" then "expired"
- **Restricted records** visible to managers only
- **Password rotation** with a reason and a last-rotated date
- **Smart button** on the project form, and a block on the knowledge dashboard
- **Three figures** added to the biweekly dashboard email, each with its drill-down

## Features

### The status is the accounting

A credential's `state` is the module's own accounting, written by the daily scheduled
action. Counters read the **status**, never the expiry date.

This distinction was a defect for months: the dashboard and the biweekly email looked
for credentials that were `active` **and** past their expiry date — a population the
cron empties by definition, because moving them out of `active` is exactly what it
does. Both reported "0 expired" permanently, on a database holding several. Fixed at
`project_knowledge_matrix` 18.0.11.4.0, and the drill-down domains were wrong the same
way.

`tests/test_dashboard.py` keeps them honest: it runs the cron, then checks that each
drill-down returns exactly the number its counter announces.

### What it adds to the knowledge dashboard

A "Credentials" card, restored as the third column of the quality/matrices row through
the `project_knowledge_matrix.DashboardQualityColumns` extension point rather than by
an xpath onto a neighbouring card.

It also overrides `_get_project_domain`: the base module no longer knows
`project.credential`, and without the override the card would count the **whole**
estate under a project filter — which reads as a count *of* that project.

## Installation

1. Copy `bf_credentials` next to `project_knowledge_matrix` in the addons path
2. Update the apps list
3. Install **Blue Fox Credentials**

Dependencies: `project_knowledge_matrix`, `bf_color` (free colors), and the `cryptography` Python package.
Without `cryptography`, `_encrypt_value` **raises** and nothing is written; it never
falls back to plaintext. The manifest declares the dependency and a test asserts the
declaration stays.

### Configuring the encryption key

The key is **required** and is never generated for you. Put it in one of:

```bash
export BF_CREDENTIALS_FERNET_KEY='...'      # wins if both are set
```

```ini
; odoo.conf
bf_credentials_fernet_key = ...
```

Generate one with `python3 -c "from cryptography.fernet import Fernet; \
print(Fernet.generate_key().decode())"`, and store it somewhere that is **not** this
database, nor a backup of it. Losing it makes every stored secret unrecoverable.

With no key configured, reads and writes raise a message naming both places. That is
the intended behaviour: a module that quietly invents a key produces one nobody has
put anywhere safe.

Upgrading an existing database from 18.0.2.x re-encrypts every secret, so post the
key **before** the upgrade. See [SECURITY.md](SECURITY.md#upgrading-to-180300).

## Upgrading from project_knowledge_matrix

Databases that carried the vault inside `project_knowledge_matrix` must take this
module **in the same run** as the base module's 18.0.13.0.0:

```bash
odoo -d <db> -u project_knowledge_matrix -i bf_credentials --stop-after-init
```

The base module's `pre-migrate` pass reassigns every vault external ID — declared
records, and the ones Odoo generates by reflecting the code — *before* the base module
loads. Without it, Odoo would drop the three models at the end of the load, as records
the updated module no longer names.

Two things travel that are easy to miss:

- **`project.project.credential_ids`**, a `One2many` **typed** at
  `project.credential`. While it lived in the base module, the base module depended
  hard on the vault and the extraction was circular. It moves here, along with
  `credential_count` and the project smart button.
- **The three drill-down actions are named `report_action_cred_*`**, not
  `…_credential_*`. A pattern written as `%credential%` misses all three.

The pass refuses to run rather than lose data:

| Situation | What happens |
|-----------|--------------|
| This module present | External IDs reassigned; the table is untouched |
| Absent, vault empty, nothing extends the models | The empty tables are removed cleanly; the key is outside the database and unaffected |
| Absent, credentials present | The upgrade stops with the record counts |

Nothing else needs a `depends` change. Four Blue Fox modules reference
`project.credential` — `bf_home`, `hosting_management`, `privacy_consent`,
`bf_universal_search` — but all through a registry guard or a plain string, never a
typed field or an external ID.

### Proving the secrets survived

Do not take the round trip on faith. Until 18.0.3.0.0, `_decrypt_value` caught
`InvalidToken` and returned the ciphertext **unchanged**, so a wrong key produced no
error, only a long `gAAAAA…` string where a password should be. It now raises.

`tests/test_extraction.py::test_every_stored_secret_still_decrypts` reads every secret
in the database and fails on any that will not open. `verifier_chiffrement()` does the
same on a live database, as a credential manager, and reports counts plus the
references of anything left in the clear or no longer readable. No plaintext is
compared or logged by either.

Belt and braces, outside Odoo: hash each decrypted value before and after the move and
diff the two lists. On the Blue Fox production copy, 76 credentials produced identical
SHA-256 fingerprints on both sides, with zero decryption failures.

## Languages (18.0.3.2.0)

Labels and messages are written in English in the source; the French ships in `i18n/fr_CA.po`. Before this version they read in French for every user, including users set to English. The seed guard's refusal names what it found (an otpauth:// address, a secret= parameter, a base32 seed) in the language of the user who saves. The notes the daily expiry check leaves on a credential follow the project's manager, else the user who created the credential, else the company, not the job. The rotation note gives the reason's translated label and shows the typed notes as text, and the "Credentials" window of a project is titled in the user's language. In the web client, the dashboard's window titles and the password field's placeholder are extracted and receive their French. On upgrade, the shipped scheduled job, credential types and vaults switch to English only where the database still holds the text that was shipped.

## Data Model

### project.credential

| Field | Type | Description |
|-------|------|-------------|
| name | Char | Credential name |
| reference | Char | Internal reference |
| project_id | Many2one | Owning project — a credential without one is visible to nobody |
| type_id | Many2one | Credential type |
| partner_id | Many2one | Related contact |
| url / username / domain | Char | Connection details |
| password | Char | Non-stored; reads and writes through the encrypted column |
| password_encrypted | Char | Fernet token; not exposed in any view |
| api_key_encrypted | Char | Fernet token; not exposed in any view |
| key_file / key_filename | Binary / Char | Attachment-backed key file |
| environment | Selection | Environment tag |
| state | Selection | active / expiring / expired / revoked — written by the daily pass |
| expiration_date | Date | Drives the daily pass |
| last_verified / last_rotated | Date | Audit trail |
| restricted | Boolean | Managers only |
| notes | Text | Free notes |

### project.credential.type

| Field | Type | Description |
|-------|------|-------------|
| name | Char | Type name |
| code | Char | Unique code |
| show_* | Boolean | Which fields the form shows for this type |
| color_hex | Char | Free color (`bf_color`): any hex instead of Odoo's twelve |
| color_resolved | Char | The color the current user sees; on the form it opens "My color", a shade only they see (18.0.3.1.1) |

### project.project (extended)

| Field | Type | Description |
|-------|------|-------------|
| credential_ids | One2many | The project's credentials |
| credential_count | Integer | Computed, drives the smart button |

## Scheduled Actions

| Action | Frequency | What it does |
|--------|-----------|--------------|
| Credentials: check expirations | Daily | Moves credentials out of `active` into `expiring` then `expired` |

## Testing

```bash
odoo -d <db> -i bf_credentials --test-enable --stop-after-init
```

Four files: the vault's own net (`test_credentials.py`), the dashboard counters and
their drill-downs (`test_dashboard.py`), the module boundaries
(`test_module_boundaries.py`), and the extraction invariants (`test_extraction.py`).

The dashboard counters are measured as a **delta**, not an absolute. The original
version asserted "expiring == 1" and failed on any database that already held an
expiring credential — that is, on every production copy, which is exactly where a
migration gets tested.

## Wizards are owner-scoped

Each wizard of this module carries a global record rule,
`[('create_uid', '=', user.id)]`, on read, write, create and unlink:

- `project.credential.rotate.wizard`

A transient model is a real table, and Odoo 18 does not restrict it to its
creator on its own: without the rule, any internal user could read a
colleague's wizard until the autovacuum cron cleared it. The rule is global,
like core's own wizard rules, so administrators do not read others' wizard
rows either. (A file uploaded in a wizard before it is saved is stored as an
attachment with `res_id` 0: Odoo lets its uploader and system administrators
read it, whatever the rule.) Tests: `tests/test_wizard_owner.py`.

## License

LGPL-3. See [LICENSE](LICENSE).
