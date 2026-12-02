# Breach notice and email tracking (`privacy_breach_notice_mail_tracking`)

[![Odoo Version](https://img.shields.io/badge/Odoo-18.0-purple.svg)](https://www.odoo.com)
[![License: LGPL-3](https://img.shields.io/badge/License-LGPL--3-blue.svg)](https://www.gnu.org/licenses/lgpl-3.0)

Installed automatically where `privacy_breach_notice` and the OCA module `mail_tracking`
are both present.

`mail_tracking` shows every internal user the subject and the recipient of each tracked
email. For a breach notice, that alone discloses that a notice exists and which client it
concerns. This module keeps the tracking (emails and events) of breach notices and of
incident-register records to the privacy role, within the company of the record. Other
tracking records, orphans included, stay as `mail_tracking` shows them.

## Dependencies

`privacy_breach_notice`, `privacy_incident`, `mail_tracking` (OCA, AGPL-3).

## Licence

LGPL-3.0-or-later. See the [`LICENSE`](LICENSE) file. Until 2026-12-02, this version was
distributed under the Business Source License 1.1 (BUSL-1.1).

The module only adds access rules on the tracking records of `mail_tracking`; it does not extend
its code. It requires `privacy_breach_notice`, under BUSL-1.1, `privacy_incident`, under LGPL-3, and the
OCA's `mail_tracking`, under AGPL-3. Each keeps its own licence.
