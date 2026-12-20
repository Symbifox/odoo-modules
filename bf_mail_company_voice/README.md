# Company Voice for Automatic Notices

Automatic notices speak for the company, never as « Public user » or a bot.

## What it changes

| Before | After |
|---|---|
| A document signed on the public page: « Public user » posts « Document signed » in the chatter and authors the e-mail | The company's contact |
| A backup report, a date-poll registration, a booking: « Public user » in the chatter | The company's contact |
| « Public user has just assigned you the following activity » | « Your Company has just assigned you… » |
| Hour-bank status, daily digest, secure transfer: sender `info@example.com` with no name | `"Your Company" <info@example.com>` |
| A notice sent by a scheduled action: `"OdooBot" <info@example.com>` | `"Your Company" <info@example.com>` |

## Optional: « Jane Doe (via Company) »

When the system relays an e-mail for a person (a client's reply on a task, an
activity a colleague assigned), the sender shows the person's name on the
company's address, e.g. `Jane Doe <info@example.com>`. A mail client that
knows that address under the company's name may show the company instead.
The option adds the company that relays the e-mail after the name:
`"Jane Doe (via Your Company)" <info@example.com>`.

- **Settings > Discuss > Sender of relayed e-mails**: the company's choice
  (default: the person's name alone, as before).
- **My preferences > Sender of relayed e-mails**: each user may override it
  for the e-mails they receive.

Only the display name changes, and only when the final address is the
company's or the notification address: the address, the envelope, SPF, DKIM
and DMARC are untouched, and replies still go to the record's thread. The
company named is the one whose address relays the e-mail. Left alone: a
person's own address (a server of their own), a message with no author or
written by a bot, the public user or a company, the company's name, a team
signature, a bare address, and newsletters (sent under a chosen name, for no
one in particular).

## What it leaves alone

- A comment a visitor typed through a portal link keeps its author: a stranger's text never goes out under the company's name.
- An incoming e-mail keeps the header it arrived with.
- A name someone chose on the company's address (a newsletter sent under a person's name, a team signature such as « Company — Support ») is kept.
- Discuss channels, live-chat guests, portal users and internal users.
- The sender's address never changes: only the display name does.

## Settings

System parameter `bf_mail_company_voice.company_voice`:

- `record` (default): the company of the record speaks (multi-company).
- `session`: the session's company speaks for every record.
- a company id (e.g. `3`): that one company always speaks, for a database whose public user or scheduled actions belong to a second company that must not appear in notices.

## Technical notes

The « via » choice is made per recipient in `mail.mail._prepare_outgoing_list`
and carried to `ir.mail_server._prepare_email_message` in a private header
(`X-BF-Sender-Via`), which is removed before the e-mail leaves the server.

For the company voice, only `mail.message.create` is extended (`mail.mail` goes through it by delegation). The author is replaced on system message types only (`notification`, `email_outgoing`, `user_notification`, `auto_comment`). A failure in the renaming is logged and never blocks the message.

## Languages (18.0.1.1.0)

The module is written in English, and `i18n/fr_CA.po` now carries the French
translation of its field labels, help texts, selection values, view labels and
user-facing messages: a user whose language is set to French reads the module in
French, and an English-speaking user is unaffected.

## Requirements

- Odoo 18.0 (Community)
- `mail` (core). No other dependency.

## Licence

LGPL-3. See `LICENSE`.
