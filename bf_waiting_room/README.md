# Waiting Room (`bf_waiting_room`)

A screen for the room where people wait: who is being served, who comes next,
how long the wait runs, and whatever the establishment wants to show while it
runs.

Nothing in this module knows about a patient, a chart or an appointment. A
waiting room is a waiting room at a dentist, a vet, a garage, a service desk or
a clinic. The module stops at the queue; a third-party module feeds it through
`external_model` and `external_ref` without having to explain what it does.

## Three design choices, and they are the product

### A duration it does not know is not displayed

The announced wait comes from visits actually measured in this room, **for this
reason**, at this hour of the day. Under five measured visits an average is not
an average, and the module says so: it steps down one rung — the reason's
declared duration, then the room's measured average, then the room's declared
duration — and always names the rung it stopped on. With no basis at all, the
screen reads *Not estimated*.

Zero minutes is an answer. "I don't know" is a different answer. Conflating
them is lying with two decimals.

The calculation does not divide the queue by the number of stations, it
**distributes** it. Each station carries the remainder of the visit it is
serving, the queue is dealt out onto them reason by reason, and the wait is the
moment a station frees up. Both short formulas are wrong: with three people
ahead and two free desks, "rounds of two" says twenty minutes, "three times the
duration over two desks" says fifteen, and the right answer is ten.

### Three public surfaces

| Page | What it is |
|---|---|
| `/attente/<token>` | The room screen. Who is being called, who is next, the wait, the media |
| `/attente/billet/<token>` | One person's ticket, on their phone. Their label, their rank, their wait, their station. The label being called reaches it only in ticket mode — where the room assigns the label and `write` refuses to change it, model side, which is what lets us say it names nobody |
| `/attente/inscription/<token>` | Self check-in, **off by default**, behind its **own** token. The QR on the screen leads here, so photographing it grants the right to take a ticket — never the screen's link |

Self check-in is the only public **write** in the module. It is shipped off; the
label is always assigned by the room, so nobody picks what the public screen
displays; it refuses outside opening hours, server side, not just in the
template; and it is rate-limited per address, in memory, without ever storing
the address. Two caveats worth knowing: the counter lives in the worker, so
the ceiling multiplies by the number of workers, and the address it keys on is
whatever reaches Odoo — behind a proxy without `proxy_mode`, that is the
proxy's. It is a guard against fumbling, not a quota.

## The counter

Three gestures, because they are the ones repeated dozens of times a day:

* **Call the next one** from a station, in one click. Priority first, then
  arrival order.
* **Put back in the queue** somebody given up as a no-show. They keep their
  arrival time — they really did wait that long — and the measurement is
  *unfolded*, otherwise the same person would count once as left and once as
  served, and the room's abandonment rate would grow with every callback.
* **Close the day**, which settles what is still open. The module never closes
  a visit on its own: that would erase somebody nobody served.

## The screen is a public surface

The default label is a ticket the room assigns, not a name. A free-text label
is available and raises a warning when chosen: whatever is typed there is shown
to everyone in the room.

The payload the screen receives carries no identifier of a person and no
field that does not serve the display — a media's address carries that media's
number, and the room's own clock is in there because the screen shows it.
Closed visits erase themselves past the room's delay; the aggregated
measurements outlive them, carrying no name and no identifier, but they expire
in their turn (12 months by default), because a row counting a single visit
still describes that visit. **A duration never comes from a person's
row**: the queue's own rows give the order and the reasons, the aggregates
give the minutes.

### No media passes through this module

The module frames a screen. It supplies no track, no catalogue, no channel.
What the room displays belongs to the room.

This is not caution. Serving background music would make the publisher a
*supplier of background music* under SOCAN tariff 16 and Re:Sound tariff 3.A,
with an exposure of its own. A room broadcasting its own sound stays under the
establishment tariffs, and it is the room that owes them: as soon as an item is
marked as carrying sound, the room form says so and points at the Music
Licensing module.

## Models

| Model | Role |
|---|---|
| `bf.waiting.room` | The room: language, time zone, label mode, opening hours, screen settings, revocable token |
| `bf.waiting.service` | What people came to do, and how long each reason really takes. The module's unit of measure |
| `bf.waiting.hours` | One opening range per weekday. No `resource` dependency |
| `bf.waiting.station` | A service station. What makes the queue advance in parallel |
| `bf.waiting.entry` | One visit: label, priority, and the four timestamps that carry the measurement |
| `bf.waiting.media` | What the screen shows beside the queue, with its display window |
| `bf.waiting.stat` | One row per room, per reason, per day, per hour. No name, no identifier, no link back to anyone's row — but a row counting a single visit still describes that visit, so these expire too (12 months by default) |

## The screen

`/attente/<token>` — a standalone public page. No asset bundle, no website
theme: a waiting-room screen must render the same on a branded tenant and on a
bare one. The page itself carries nothing but the token; it fetches
`/attente/<token>/etat` every five seconds and redraws.

Four behaviours worth knowing:

* **It admits an outage.** After three failed polls the screen dims and says it
  is offline. A frozen screen showing a stale number looks exactly like a
  correct one.
* **Media rotation survives polling.** The playlist is rebuilt only when the
  list actually changes; otherwise every poll would snap back to the first item
  and nothing else would ever be seen.
* **Sound never starts on its own.** Videos play muted. A room decides to
  broadcast sound; the screen does not decide it for the room.
* **The call is seen and heard.** Two pulses on the card, and a chime
  *synthesised* by the browser's oscillator — no file, no work, therefore no
  royalty. A browser refuses to play sound until somebody has touched the page,
  and on a waiting-room screen nobody ever does: the screen then says so
  instead of pretending the sound works. A kiosk should start its browser with
  `--autoplay-policy=no-user-gesture-required`, or be touched once.

## Roles

| Group | Can |
|---|---|
| Front desk | Add arrivals, call, serve, close; open and close stations and rename what the screen calls them; read the rooms and the aggregated measurements |
| Room configuration | Everything above, plus rooms, reasons, hours, media, screen settings and both links |

Administration (`base.group_system`) implies room configuration: without it,
nobody carries the right after installation and the application exists for no
user.

## Traps met while building this

* **An uninstalled language kills the screen silently.** `env.lang` raises
  `Invalid language code` as soon as the code is not installed, and the state
  route answers 400 while the page keeps answering 200. The screen stays lit on
  a skeleton and nothing says it is dead. The fallback is re-evaluated on every
  display, not only at creation: a language can be removed from the tenant long
  after a room was configured.
* **The time zone is not deducible.** On a fresh database everything is UTC. It
  is not only the clock: a measurement filed in the clicker's time zone puts the
  8 a.m. of a Vancouver room at 11 a.m., and the estimate then answers with
  another hour's visits. The time zone is a field of the room, and a room left
  in UTC says so on its form.
* **`field.groups` would have muted the token.** A column protected that way
  goes silent inside a `search` domain, even under `sudo` — and the public
  controller looks the room up *by* its token. Protection goes through the ACL
  and the view.
* **A public method is callable over RPC, and so is a field.** Hiding a button
  behind a group does not put the method out of reach; the right is checked
  inside *Regenerate the link*, inside *Regenerate the QR* and inside *Open the
  screen*, which would otherwise hand the screen's URL to whoever clicked. The
  same reasoning applies to data: a field locked in the view is not locked,
  which is why the ticket label is defended in `write` and not only in the form,
  and so are the call, start and end times, the recall count and the folded
  measure (18.0.1.5.1): they are written only by the desk's buttons, which check
  the user's rights first, and cannot be set at creation either. A bridge may
  set `external_model` and `external_ref` when it creates a visit; one that
  rewrites them later does so in `sudo`. Over RPC the front desk could otherwise backdate a
  start time or fold a visit twice, and skew the wait shown on the public
  screen. Note what this does **not** cover: the front desk can read the room,
  so it can read the token over RPC. The boundary is the read right on the room,
  not the field.

## The alert

A room may declare a threshold and a person. Past that estimated wait, an
activity is filed on the room — once per day, because a queue overflowing all
afternoon must not produce twenty activities for the person already holding it.

⚠️ **This is the module's only outbound path, and it is worth knowing about.**
Filing an activity makes Odoo notify the assignee, which means an e-mail if
that is their notification setting. Measured on a test database: one `mail.mail`,
addressed to the assigned user alone, subject `"<room>: Attente estimée de N
min" assigned to you`. Nothing else in the module writes outward: no template,
no `message_post`, no outgoing HTTP request. A room that declares no threshold
sends nothing at all, and that is the default.

🔴 The model carries `mail.activity.mixin`, not just `mail.thread`. Without the
mixin, a single activity on a custom model silently breaks the *whole* activity
board of the OCA `mail_activity_board` addon: `is_mail_activity` stays false, and
its `Reference` field raises on read for every row, not just the offending one.
`mail.thread` alone is not enough, and nothing warns you at creation time.

## Install

```
-i bf_waiting_room
```

Depends on `web` and `mail`.

**Two crons ship enabled, and they are not the same kind of thing.** The purge
writes nowhere: it erases personal rows past the delay the room set, and the
aggregates past their retention. Leaving it off would grow personal data nobody
decided to keep. The alert is the module's one outbound path, and it ships
enabled only because it is inert: with no threshold declared — the default — it
does nothing for nobody.

## Sound on the screen (18.0.1.3.0)

*Sound on screen* is off by default. When a room turns it on:

* videos marked *Has sound* play with their sound, and *Ambient audio* tracks
  loop under the image rotation;
* nothing is heard until someone touches the screen once: browsers refuse to
  start sound without a gesture, and the screen says so until it happens;
* sound only plays during the room's **declared** opening hours: a room with no
  hours stays silent (the form says so), so a screen left on overnight does not
  play music at 3 a.m.; it drops while a call is announced (chime and voice),
  then comes back;
* a video with sound pauses the ambient track while it plays;
* if the screen loses the server, it cuts the ambient track and mutes the video
  rather than loop a track it has already loaded;
* ambient tracks are not downloaded before someone touches the screen.

The module still supplies no media. Sound played in an establishment in Canada
is subject to SOCAN and Re:Sound tariffs, which the establishment pays.

### Playing files from Nextcloud

A video or a track kept in the organization's Nextcloud can play without being
uploaded to Odoo:

1. In Nextcloud, open the file's *Sharing* panel and create a **share link**
   for that one file (a folder link gives a zip archive, which the screen
   cannot play).
2. Leave *Password protect* and *Hide download* off: the screen downloads the
   file like any visitor. An expiration date stops the media on that date.
3. Copy the link and add `/download` at its end:
   `https://cloud.example.com/s/AbCdEf123/download`.
4. In the room's *Media* tab, add a media item of the right type (video or
   ambient audio) and paste that address in *Address*.

The file plays as stored: MP4 (H.264) or WebM for a video, MP3, OGG or M4A for
a track. Replacing the file in Nextcloud under the same name keeps the link.

### No credential on a public screen

A media address is served as is to the public screen. An address that carries
an API key, a token, a signature or a password (`api_key`, `X-Plex-Token`,
`X-Amz-Signature`, `user:password@host`...) is refused when it is saved, and is
never served even if it was stored before this check existed. The check reads
the query and the fragment whatever the separator (`&`, `;`, `&amp;`, `#?`),
and refuses a backslash, which browsers read as a slash. A media item stored
before the check, whose address is now refused, shows in red in the room's
media list, with a warning on the form: it no longer plays. Single-file links
that carry their own token (an Odoo `/web/content/...?access_token=`, a
Firebase `?alt=media&token=`) are refused too: upload the file to the room
instead. A Nextcloud
public share link (`/s/<token>/download`) is accepted: its token is in the
path, and that link is meant to be public. Media from a server that needs a
key (Jellyfin, Plex...) belongs behind a companion module that keeps the key on
the server: the `_contenu_present()` and `_src_public()` hooks exist for that.

## A game between videos (18.0.1.4.0)

The screen can play a short game between two media items: a question, a
countdown bar, then the right answer and a short explanation. Three kinds:

* **quiz**: two to four choices, the right one revealed with a green fill
  *and* a check mark (never colour alone);
* **true or false**: the same, with two choices;
* **riddle**: hints appear one by one, then the answer.

Nobody answers on the screen: the room watches. Each time a game comes back in
the rotation, it plays the next questions instead of starting over.

The screen state carries the questions of the current window **with their right
answers**, so the player can reveal them without a round trip. The screen link
is therefore a staff secret, exactly as it already is for the queue: it is not
the QR code shown on the screen (that one leads to self check-in), and a phone
never receives a right answer before the round has closed.

This module knows no source of questions. A companion module fills the
`_jeu_public()` hook; *Waiting Room: Survey* takes them from a survey of the
Surveys app. Without one, a game never reaches the screen.

### Answering from the ticket (18.0.1.5.0)

When the companion asks for it (*Waiting Room: Survey* does, in rooms with self
check-in), people answer the game from their own ticket page while the screen
plays it. The screen side of that is in this module:

* the screen **opens the round on the server** and reveals the answer only once
  the server has closed it, so no phone can answer after seeing it;
* for an opinion question it shows the **split of votes**, or a thank-you when
  the companion says there are too few votes to show;
* at the end of a pass it shows the **leaderboard** the companion sends;
* a slow or lost reply never freezes the media zone: every request gives up
  after a delay, and a reply that comes back after the rotation was rebuilt is
  ignored.

The screen state also carries the module's version: a TV left open for weeks
**reloads itself** when the module is upgraded, instead of playing the new state
with an old player. A screen opened before 18.0.1.5.0 does not have that yet
and needs one manual reload.

## Requirements

* Odoo 18.0
* `web` and `mail`, nothing else. Games need a companion module such as
  *Waiting Room: Survey* (`bf_waiting_room_survey`, in this repository).

## Languages

The interface is written in French (fr_CA); `i18n/en_CA.po` carries the English
translation. Each room has its own language for the screen, the ticket page and
the check-in page, and falls back to an installed language if the one chosen is
later removed.

## Licence

Business Source License 1.1 (`LICENSE`). Change Date: on 2028-12-18 this
version converts to LGPL-3.0-or-later.
