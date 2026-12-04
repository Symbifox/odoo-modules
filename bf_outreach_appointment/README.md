# Outreach — bookings (`bf_outreach_appointment`)

A bridge between **Outreach campaigns** (`bf_outreach`) and **Appointments**
(`bf_appointment`, on top of the Symbifox booking core, `bf_booking`).

When a booking reaches *scheduled* or *confirmed* for the contact behind an outreach
target, the module:

- logs a **meeting** interaction on that target, carrying the booking's real date and
  duration;
- moves the target to the **meeting booked** stage.

The outcome you were chasing records itself, and the file stops appearing in the
follow-up lists.

## The booking link

A campaign can carry a **booking type**. Its public URL is then exposed on every target
of that campaign as `booking_url`, ready to be dropped into the campaign's email
template. The target picks their own slot, and the booking that follows moves their file
along without anyone touching it.

## Behaviour

- Only targets whose campaign is running or draft, and whose stage is not `won` or
  `lost`, are considered.
- Each interaction carries `booking_id`, a link back to the booking. Editing a booking
  afterwards never duplicates the interaction.
- The reconciliation is best-effort: a failure is logged and swallowed, because a
  convenience must never make a client's booking fail.
- It runs as the system (v18.0.1.1.1). Whoever books or moves a booking needs no
  Outreach rights: before this version, the target search ran with theirs, and a user
  without the Outreach groups could no longer create or move a booking at all. The
  company rule is put back in the search: the booking type's company, or the user's
  active companies when the type has none. Each step runs in its own savepoint, so a
  failed reconciliation never leaves the booking's transaction aborted.

## Languages (v18.0.1.1.0)

Labels and messages are written in English in the source; the French ships in `i18n/fr_CA.po`. Before this version they read in French for every user, including users set to English. A booking without a name is now titled in the language of whoever reads the outreach interaction, not of whoever booked (often a visitor). The English wording keeps the one of the former `en_CA.po`, which is no longer shipped.

## Installation

`auto_install` is set: the bridge installs itself as soon as both `bf_outreach` and
`bf_appointment` are present.

## Dependencies

- `bf_outreach`
- `bf_appointment`

## Testing

```bash
odoo -d <db> -u bf_outreach_appointment --test-enable --test-tags bf_outreach --stop-after-init
```

Covers the interaction and the stage change, the no-duplicate guarantee on edit, the
refusal to touch an unrelated contact or a closed target, the booking URL exposed
from the campaign, and a booking made by someone without Outreach rights.
