# Symbifox — Mobile Discussions (`bf_discuss_mobile`)

The `bf_discuss/mobile/v1` API that gives Symbifox Mobile a **Discussions**
section: direct and group conversations between colleagues and, since
18.0.1.3.0, the channels the person is a member of (`bf_team_space` team
channels included), all stored in Odoo Discuss.

## Why Discuss rather than Nextcloud Talk

The message lives in Odoo because identity already lives there: Nextcloud and
Odoo accounts do not necessarily share the same identifier, and mapping one to
the other would be one more source of errors. Calls remain Talk's business.

This layer stores nothing. It reads and writes through the web client's own
operations (`channel_get`, `create_group`, `message_post`, `_mark_as_read`,
`_message_reaction`): what is written on the phone is read at the desk, and
the other way around.

## Scope

- `chat`, `group` and `channel` conversations the person is a **member** of,
  and that Odoo's access rules still open to them. A channel they are not a
  member of is not served, even if it is open to them at the desk. An archived
  channel is no longer served (Odoo keeps its members), nor a channel reserved
  to a group they have left (Odoo does not unsubscribe them). Threads
  (sub-channels) are not served.
- The list shows channels only to an app that asks for them
  (`/conversations?canaux=1`, Mobile 3.38.0 and later). An older app would
  have counted them in its badge without being able to show them.
- A channel card carries neither the member list nor their "seen" state (a
  channel can hold the whole company), only `member_count`.
- Membership is checked on every call, before any `sudo` read. A conversation
  that does not exist and someone else's conversation get the same answer
  (`403 {"error": "forbidden"}`, no detail).
- Colleagues = active internal users. Portal and archived accounts are
  refused, and a group containing one is refused as a whole.

## Endpoints

| Route | Method | Purpose |
|---|---|---|
| `/ping` | GET, public | capability, version, `enabled` |
| `/config` | GET | user, time zone, maximum attachment size, `features.channels` |
| `/conversations[?canaux=1]` | GET | the list, unread counts, "seen by", last message, `notify`, `mentions` |
| `/messages?channel_id=&before=&limit=` | GET | the thread, newest first, paginated |
| `/post` | POST | `{channel_id, body, attachment_ids, parent_id, client_uuid}` |
| `/upload` | POST multipart | `channel_id` + `file` (25 MB at most) |
| `/attachment?message_id=&attachment_id=` | GET | a message's attachment |
| `/read` | POST | `{channel_id, message_id}` |
| `/react` | POST | `{message_id, content, action}` |
| `/colleagues?q=` | GET | colleagues one can write to |
| `/chat` | POST | `{user_id}`: opens or finds the one-to-one conversation |
| `/group` | POST | `{user_ids, name, client_uuid}` |

`/post` and `/group` accept a `client_uuid`: a replayed send (offline queue,
reply from the notification) returns the original answer with
`"replay": true` instead of writing twice.

An attachment is sent only if the same person uploaded it to the same
conversation. It is downloaded by the (message, attachment) pair, never by its
identifier alone.

## Push notifications

For every message in a conversation, the other members receive
`{"type": "discuss", ...}` through the UnifiedPush relay of
`bf_email_management`, unless:

- they muted the conversation, or all of Discuss;
- their level is "mentions only" and they are not mentioned;
- their phone runs a Mobile version older than 3.11.0 (3.38.0 for a channel).

The level follows Odoo's rule: the member's setting on the conversation;
otherwise, for a channel, the user's setting (Preferences, channel
notifications); otherwise **"mentions only" for a channel** and "all" for a
one-to-one or a group. (The desk offers "mentions only" for channels only; a
group set that way through the API is treated the same, as since 1.0.) The
card returns it in `notify` (`all`, `mentions`, `none`) along with `mentions`,
the number of unread messages that name the person: the app badge counts a
"mentions only" channel's mentions, not its unread messages.

In the list, muted conversations sink below the rest: a muted watch channel
receiving a hundred messages a day does not bury one-to-one conversations. A
busy channel left at "mentions only" still rises with each message (its badge
stays grey). The ordering also applies to apps older than 3.38.

### Mentions typed on the phone

The app has no mention picker, so the server reads the text sent
(`_bf_mobile_mentions_du_texte`): `@Full Name` of a member, or `@FirstName` if
it designates a single internal colleague in the whole company, and
`@everyone` (not in one-to-one conversations). The "@" must start a word
(`info@dora.ca` names nobody); accents, case and spaces do not count (`@chloe`
names Chloé). The message keeps the plain text (no link at the desk), but the
people named are notified as they would be at the desk, email included
according to their setting. Only members who are active internal colleagues and
whom the access rule lets read the conversation can be named: not a
non-member, not a guest, not someone who left the group of a reserved channel.
(`@everyone` follows Odoo's code and reaches every member.)

When a person's "seen" marker moves (at the desk or on a phone), their phones
receive `{"type": "discuss_clear", ...}` and remove the notification. For a
channel, only when something could have rung: nothing for a muted channel, and
for "mentions only" only when what was just read names them (the desk marks as
read every message of a channel it keeps open). "Do not disturb" does not
prevent clearing. The app does not reload its list more than once every ten
seconds on a `discuss_clear`.

Pushes go through a queue (`bf.discuss.mobile.push`) written in the message's
transaction, and a scheduled action woken right away: a cancelled message does
not ring, and the sender's request never waits for the relay. Only phones that
have handed over their encryption keys are targeted, checked again at send
time. A row older than ten minutes is dropped without being sent, by the
scheduled action or, failing that, by the automatic cleanup.

Switch: `bf_discuss_mobile.push_enabled` (on when absent). It is
**independent** of `bf_email.push_enabled`: a tenant can turn off incoming
email notifications and keep colleague ones.

⚠️ Without the scheduled action *Discussions mobiles : envoyer les poussées*
(its name as the module creates it) active, the section works but no
notification is sent.

## Known limits

- A mention in a thread (sub-channel) does not ring on the phone: threads are
  not served.
- A `@FirstName` shared by two colleagues names nobody: type the full name.
- A CHANNEL notification received before muting that channel stays on the
  phone (no clearing is sent for a muted channel); swipe it away by hand.
  One-to-one and group notifications are always cleared.
- Odoo's own web push (browser) keeps going on its side. A phone that also has
  Odoo open in its browser can ring twice.
- Threads (sub-channels) and scheduled sending: not served yet.
- `@everyone` counts as a mention for every member (Odoo writes it that way on
  the message): it rings the whole channel, on the phone as at the desk.

## Requirements

* Odoo 18.0 (Community or Enterprise), with `mail`.
* `bf_email_management`, which carries Mobile's device token and the
  UnifiedPush relay. It is published under the Business Source License 1.1:
  this module is LGPL-3, but it does not load without that dependency.
* Symbifox Mobile on the phone (3.11.0 or later; 3.38.0 or later for channels).

## Languages

The module is written in English and ships a French (`fr_CA`) catalogue.

## Changelog

* 18.0.1.3.1: the module's name and summary in Apps are translated in the French catalogue.
* 18.0.1.3.0: first public release. Serves the channels the person is a member
  of (list, thread, push; Mobile 3.38.0 or later), "mentions only" by default
  for a channel.

## License

LGPL-3. See `LICENSE`.
