# Symbifox — Operations Pack

Bundle meta-module for consulting/MSP operations on Odoo 18 CE. Brings together the unified inbox, meeting workflow, contact intelligence, helpdesk fork, hour-bank billing, and chatter polish layer.

## Included modules

### Inbox & messaging
| Module | Role |
|---|---|
| [`bf_email_management`](../bf_email_management) | IMAP unified inbox + chatter projection |
| [`bf_email_management_cc_bcc`](../bf_email_management_cc_bcc) | Cc, Bcc, quoted replies and « Reply all » for the inbox (AGPL-3 bridge to two OCA modules) |
| [`bf_mail_import`](../bf_mail_import) | Drop `.eml` files into the chatter |
| [`bf_mail_subject_clean`](../bf_mail_subject_clean) | Prevent `Re: Re: Re:` stacking |
| [`bf_mail_vigie`](../bf_mail_vigie) | Re-route misrouted chatter emails |
| [`bf_chatter_chronological`](../bf_chatter_chronological) | Sort chatter by email Date header |
| [`bf_chatter_timesheet`](../bf_chatter_timesheet) | Log a timesheet entry from the chatter composer |

### Meetings, contacts, helpdesk, billing
| Module | Role |
|---|---|
| [`bf_meeting`](../bf_meeting) | Agendas + meeting records around `calendar.event` |
| [`bf_persona`](../bf_persona) | Relationship intelligence, auto-cc, weekly degradation |
| [`bf_helpdesk`](../bf_helpdesk) | Branded helpdesk fork with hour-bank ribbon and SLA |
| [`bf_hour_bank`](../bf_hour_bank) | Hour-bank tracking and billing |

Installing `bf_ops_pack` installs all of the above. Uninstalling it does **not** cascade.

> All bundled modules are self-contained and depend only on Odoo CE and other public Symbifox modules in this repo. `bf_helpdesk`'s optional AI triage reads an Anthropic key via `ir.config_parameter` and degrades gracefully when unconfigured, so the bundle needs nothing outside this repository and the OCA.

## License

LGPL-3.0-or-later. See the [`LICENSE`](LICENSE) file. Until 2026-11-30, this version and earlier ones were distributed under the Business Source License 1.1 (BUSL-1.1).

The pack holds no code. The modules it installs keep their own licences: five of the eleven it lists are BUSL-1.1, four are LGPL-3, and two are AGPL-3: `bf_helpdesk` (it brings in the OCA's `helpdesk_mgmt`) and `bf_email_management_cc_bcc` (it extends the OCA's `mail_composer_cc_bcc` and `mail_quoted_reply`).

## Changelog

- **18.0.1.2.0**: the pack now installs `bf_email_management_cc_bcc`. Cc, Bcc, quoted replies and « Reply all » left `bf_email_management` for that bridge; installing the pack keeps them.
