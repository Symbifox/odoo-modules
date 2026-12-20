# BF Working Hours - Daily digest (`bf_work_hours_digest`)

A section **My working time** in the person's own daily digest (`daily_todo_digest`), for
**Odoo 18 Community**. Installs itself when both `bf_work_hours` and `daily_todo_digest` are there.

## Off until the person turns it on

- The section goes out only for a person who turned it on **themselves**, in *Working Time > My
  choices*, in their own web session: never through an API key, never under an impersonation,
  never by someone else. Global record rules bind everyone, administrators included.
- **The digest template cannot turn it on**: it has no switch for this section. The template only
  decides who receives a digest, and when; a person whose only section is their working time still
  receives theirs.
- It needs *Propose my hours*. Turning the hours off turns the section off with them.

## The figures leave Odoo

Turned on, the figures are sent to the person's email address, through the mail server, and anyone
who reads that mailbox reads them. *My choices* says so before the person confirms, and the
activation notice of *Working Time* says so too. The mail is deleted from Odoo once sent; one
that fails to leave stays in the outgoing queue, like any mail, until it is retried or deleted.

**Only to the address the person had when they turned it on.** If it changes, by an administrator
in Settings or by the person, the section stops; *My choices* says so, and the person turns it on
again to send it to their address now. Without an address, it cannot be turned on.

## What it says

Yesterday; this week so far (up to yesterday: today is not over when the digest leaves) beside the
same days of last week; on Mondays, the week that ended. Each figure with its band (idle gap of 5 to
30 minutes). With *My indicators*: the hours in meetings and outside working hours. No score, no
judgement. A section that fails is left out; the digest still leaves.

## Requirements

- `bf_work_hours` 18.0.1.2.0 or later.
- `daily_todo_digest`, which sends the digest.

## Languages

The source is English; a French (`fr_CA`) translation ships in `i18n/`.

## License

LGPL-3. Les services de consultation Blue Fox, Inc., https://symbifox.com
