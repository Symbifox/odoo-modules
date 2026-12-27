# Mailing list guard (`bf_mailing_list_guard`)

Refuses to send a mailing to mailing contacts that is not bounded by its lists.

## Why

Two mailings once left for 333 contacts instead of 37 and 2. They targeted the
"Mailing Contact" model directly rather than "Mailing List". For that model,
Odoo's default filter only says "not blacklisted": the lists ticked on the
mailing bound nothing, and any recompute of the filter (changing a list, the type
or the model) wipes a list condition written by hand.

The same model has a second gap: Odoo does not remove contacts who unsubscribed
from a list. A "Mailing Contact" mailing filtered on a list still writes to them.

## What it refuses

Before any send, a mailing whose recipients are mailing contacts
(`mailing.contact`, whether the chosen model is the list or the contact) and
that:

* has no list;
* has an unreadable filter, or one with no condition on the lists (`list_ids` or
  `subscription_ids`);
* targets at least one contact that is in none of its lists, or, on the
  "Mailing Contact" model, has unsubscribed from them. This is the condition that
  matters: a filter can name a list and still open up
  (`'|', ('list_ids', 'in', [9]), ('id', '!=', 0)`). It also means the mailing
  never targets more contacts than its lists hold.

The guard judges in the language and context Odoo will send in (the mailing
owner's), so that a filter on a translated field targets the same contacts at
both moments. The count runs as superuser, so that an access rule cannot hide an
out-of-list contact. The guard also applies to the superuser and to the
scheduled job.

## Where it refuses

* On the Send and Schedule buttons, the date wizard and the retry of failed
  mails: an error message, before Odoo writes the date or the state, or deletes
  the failed mails.
* At send time (`action_send_mail`, callable over RPC, and `_action_send_mail`),
  including when the caller supplies the recipients itself. An empty recipient
  list is treated as Odoo treats it: through the filter.
* In the two scheduled jobs that send (the queue, and the winning mailing of an
  A/B test): a refused mailing is put back to draft, with a note on its thread and
  an activity for its owner. The other mailings leave normally: a refusal does not
  fail the scheduled job, which Odoo would deactivate after repeated failures.
  This mode is only enabled from those two jobs, never by a parameter an RPC call
  could set.

## What it does not do

* It does not judge mailings on other models (contacts, leads, attendees): they
  have no lists.
* It does not touch the test send, which only goes to the addresses typed in.
* It does not guard the mail composer (`mail.compose.message` in mass mode) called
  directly over RPC: that path goes through no mailing.
* With `mass_mailing_sms` installed, `action_send_sms` stays callable over RPC
  without the guard, and the retry of failed SMS deletes them before the refusal
  (rolled back with the transaction of a click). Queueing, the scheduled job and
  `action_send_mail` do guard SMS.

## Requirements

`mass_mailing`.

## Languages

The source strings are English; `i18n/fr_CA.po` carries the French.

## Licence

LGPL-3, see `LICENSE`.
