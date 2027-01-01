# Employee Experience: link to the reporting channel (`bf_employee_experience_pulse_signalement`)

The employee pulse is anonymous: nobody can answer a person there, or follow
up with them. Someone who wants to be followed in their own name needs another
channel. This bridge says so in three places:

* the pulse questionnaire page;
* the thank-you page after answering;
* the invitation email, under the pulse's own text.

Auto-installs when `bf_employee_experience_pulse` and `bf_signalement` are both
present.

**Nothing passes from one to the other.** The link carries no token, no wave,
no person: it opens **Reporting channel > Report a situation** after sign-in,
like any menu. A pulse answer can never be tied to a report.

The pulse invitation template is `noupdate`, so its body is not rewritten: it
is rendered as is, and the link is added after it (hook
`_bf_pulse_email_values` of `bf_employee_experience_pulse` 18.0.1.3.2). From
pulse 18.0.1.3.3 the invitation goes out in the company's email layout, and
the link sits inside the same card.

## Requirements

* `bf_employee_experience_pulse` 18.0.1.3.2 or later (the email hook), 18.0.1.3.3
  for the link inside the card of the invitation.
* `bf_signalement`.

## Languages

Written in English; the French ships in `i18n/fr_CA.po`. The link in the
invitation follows the employee's language, like the rest of the email.

## Changelog

### 18.0.1.0.1

- First public version. In the invitation email, the link sits inside the card.

## Licence

BUSL-1.1. Each version converts to LGPL-3.0-or-later on its Change Date, two
years after publication (this version: on 2029-01-01). See `LICENSE`.
