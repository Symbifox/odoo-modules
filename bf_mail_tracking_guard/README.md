# Mail tracking guard (`bf_mail_tracking_guard`)

A thin layer over the OCA module `mail_tracking`. Three of its public methods,
`ir.mail_server.send_email`, `mail.tracking.email.smtp_error` and
`mail.tracking.email.event_create`, write as superuser and stayed callable over
RPC: a forged `X-Odoo-MailTracking-ID` header was enough to set `email_bounced`
on arbitrary partners.

This module marks the three methods `@api.private`. Every legitimate call is
in-process (the send itself, and the public token-checked controller), never
through `call_kw`, so the change takes nothing away from anyone.

It is meant to be removed once the fix is accepted upstream.

## Requirements

`mail_tracking` (OCA, `mail` repository).

## Languages

Nothing user-facing to translate.

## Licence

AGPL-3, like `mail_tracking`; see `LICENSE`.
