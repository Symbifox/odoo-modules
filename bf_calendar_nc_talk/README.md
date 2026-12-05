# BF Calendar — Nextcloud Talk button (`bf_calendar_nc_talk`)

Adds a **"+ Nextcloud Talk"** button next to "+ Odoo Meeting" on calendar
events.

## Features

- Creates a public Nextcloud Talk conversation through the OCS (Spreed) API.
- Writes the room URL into the event's `videocall_location` field, so that
  invitations and reminders point at the video call.
- Target Nextcloud instance is configured through system parameters.

- **The button works before the event is saved.** It used to be a plain
  `type="object"` button, so it needed a record on disk and was hidden with
  `not id` — which is why it only ever appeared once you opened the full event
  form, never in the calendar's quick-create popover. It is now intercepted the
  way core intercepts its own "+ Odoo meeting": the server is asked for a room
  and the URL is written into the in-memory record.

- **Moderators on every new room (18.0.1.3.0).** A room used to have a single
  member, the service account: the host came in through the public link as a
  guest, with no moderation rights and no notification, and the room appeared
  nowhere in their Talk list. The `bf_calendar_nc_talk.moderators` setting
  (Settings › Nextcloud Talk › Moderators) lists the Nextcloud accounts to add,
  then promote to moderator, on each room the button creates. Entries are
  separated by commas, semicolons or line breaks: `odoo_login=nc_account`
  applies only to rooms whose event organizer is that Odoo user, a bare
  `nc_account` applies to every room. Same syntax as `bf_appointment`'s
  `nc_talk_moderators`, so a database running both writes the same line twice.
  - The entries that apply are the event organizer's, even when a colleague
    clicks the button. From the form, an organizer that is not an active
    internal user (empty, archived, portal) falls back to the user who
    clicks; the server-side fallback button only does so when the
    organizer is empty.
  - Left empty, nothing changes: the room keeps the service account alone.
  - A Nextcloud failure while seating the moderators never blocks the room: it
    is logged on the server, and the room is returned anyway.

## Dependencies

`calendar`.

## Languages (18.0.1.2.0)

The module is written in English, and `i18n/fr_CA.po` now carries the French
translation of its field labels, help texts, selection values, view labels and
user-facing messages: a user whose language is set to French reads the module in
French, and an English-speaking user is unaffected.

## Licence

Distributed under the **LGPL-3** licence. See the `LICENSE` file.
