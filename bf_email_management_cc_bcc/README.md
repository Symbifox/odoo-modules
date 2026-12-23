# Symbifox — Email Management: Cc and Bcc

Bridge between `bf_email_management` and two OCA modules: `mail_composer_cc_bcc` (Cc and Bcc
on the composer) and `mail_quoted_reply` (quoted replies from the chatter). It installs itself
when all three are installed.

## What it adds

| Feature | Where |
|---|---|
| Cc and Bcc kept when the composer is retargeted, opened from the inbox, or opened by a reply-all | desktop composer |
| Cc and Bcc on emails sent or scheduled from the phone | mobile API |
| Cc and Bcc kept by scheduled emails and drafts (the core whitelist drops them) | `mail.scheduled.message` |
| Recipient groups placed in Cc or Bcc | composer |
| « Reply all » in the chatter message menu, with the quoted body of `mail_quoted_reply` | chatter |
| « Reply » and « Reply all » from the chatter stay in the thread of the message they answer (`In-Reply-To`, `References`) | chatter |
| One copy per recipient on send; the Bcc address only appears in the hidden recipient's copy | `mail.mail` |

Without this bridge, `bf_email_management` has no Cc and no Bcc. A copy requested through the
phone or a recipient group is refused, never silently dropped. The inbox « Reply all » puts the
Cc recipients in « To », where the composer shows them before sending.

## Changelog

| Version | Change |
|---|---|
| 18.0.1.1.0 | « Reply » and « Reply all » from the chatter remember the message they answer (`bf_reponse_a_message_id`), so the email leaves in its thread. Needs `bf_email_management` 18.0.11.89.0; an internal message is never cited. |
| 18.0.1.0.0 | Extracted from `bf_email_management` 18.0.11.78.0. Nothing is stored by the bridge; the inherited view is recreated under this module's name. |

## License

AGPL-3. See the [`LICENSE`](LICENSE) file. The bridge extends the composer view and methods of
the OCA modules `mail_composer_cc_bcc` and `mail_quoted_reply`, which are AGPL-3, so it inherits
that licence.

**Practical limitation on redistribution.** The bridge also depends on `bf_email_management`,
which is BUSL-1.1. That dependency is structural, not a convenience: the bridge extends models
and methods defined by `bf_email_management` and imports its code, so it cannot be detected at
runtime and made optional.

The AGPL-3 text therefore applies to this module's own source, but you cannot exercise the
redistribution it grants without also obtaining terms for `bf_email_management`. If that is
what you need, [talk to us](https://symbifox.com).
