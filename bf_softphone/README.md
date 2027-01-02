# Symbifox — SIP phone

A WebRTC softphone (JsSIP) that lives in the Odoo web client, backed by an
Asterisk PBX you already run, plus a REST surface so a mobile client with no
SIP stack of its own can still place and receive calls.

Three distinct paths, and it helps to keep them apart:

| Path | Who carries the media | What Odoo does |
|---|---|---|
| Browser softphone | the browser (WebRTC) | serves the SIP credentials and short-lived ICE credentials |
| PBX-dialled call | the PBX | asks the PBX to ring the user, then dial the correspondent |
| Push wake | nothing | tells a sleeping phone to re-register, so the PBX can reach it |

## The browser softphone

- A floating launcher at the bottom right, coloured by SIP state (green means
  registered). Deliberately **not** in the systray: a phone is picked up, not
  hunted for in a bar of icons, and the navbar imposes its own colours on
  everything inside it.
- The panel carries a keypad, quick dial **by name** (contact search), a call
  log, and the live call (mute, hang up).
- **Caller ID**: an incoming call shows the contact's name, resolved
  server-side, with a link to the record.
- **Click to call**: every `tel:` link in the back end dials through the
  softphone.
- A **callback activity** is created automatically on a missed call, per user
  and switchable off.
- Every call is logged through `call.archive.call`, the shared call archive.

Voicemail badge is not implemented: the pinned JsSIP release does not support
the `message-summary` MWI event, which would need a SUBSCRIBE/NOTIFY
subscription or a counter served by Odoo.

## PBX-dialled calls, for a client with no SIP stack

A browser can carry the media itself. A phone application cannot, unless it
embeds a full SIP stack — a different piece of work. In the meantime the
client asks for the call and **the PBX builds both legs**:

1. the PBX rings the user's own device — their SIP extension, or their
   callback number over the trunk (the default on mobile);
2. when they answer, it dials the correspondent through the usual dialplan, so
   the business line's caller ID is what the correspondent sees. That is the
   whole point: call a customer without showing them a personal number, from
   any phone.

| Route | Effect |
| --- | --- |
| `GET /bf_softphone/mobile/v1/ping` | capability probe (public) |
| `GET /bf_softphone/mobile/v1/config` | `{enabled, extension, callback_number, default_ring}` |
| `GET /bf_softphone/mobile/v1/sip` | SIP credentials, so the app can register as an extension |
| `GET /bf_softphone/mobile/v1/contacts` | contact search for the keypad |
| `GET /bf_softphone/mobile/v1/calls` | the call log |
| `GET /bf_softphone/mobile/v1/active` | what is ringing or talking right now |
| `POST /bf_softphone/mobile/v1/call` | `{number, ring?}` → ask for the call |
| `POST /bf_softphone/mobile/v1/dtmf` | `{digits}` → answer a voice menu |
| `POST /bf_softphone/mobile/v1/hangup` | hang up |

Guards: membership of the **Phone user** group is required; numbers must be
North American ten-digit ones (the pattern refuses short codes, and therefore
911 — deliberately, since the DID's E911 address is the office, not wherever
the phone happens to be); throttling at twelve calls per five minutes per
user; and any CR/LF in an AMI value is refused, which is what stops AMI action
injection.

**What is still missing**: the PBX does not report call duration back, so the
log records the *request* (zero duration), not the conversation. An unanswered
call still leaves a trace.

### The AMI link

Settings → Phone → **PBX dialling**: host, port, user, password (encrypted at
rest with the same Fernet key as the SIP secret), trunk name and dialling
context. **Test the link** authenticates and leaves without dialling anything.

⚠️ Asterisk's AMI normally listens on loopback only. With Odoo in a container
you need an address both sides can see: a dedicated Docker network whose
gateway carries the AMI listener, with `permit=` restricted to that subnet.
Never bind AMI to `0.0.0.0` on a host with a public address.

## Push wake — ringing a phone whose app is closed

A mobile application can be a real SIP endpoint, but its registration dies
with its process. Swipe the app away, or reboot the phone, and the AOR has no
contact left for it: `Dial(PJSIP/<extension>)` never reaches it, with no error
— which reads as a temperamental phone.

So the PBX tells Odoo **before** it dials:

| Route | Effect |
| --- | --- |
| `POST /bf_softphone/pbx/v1/wake` | `{token, ext, from?, call_id?}` → pushes `{"type":"call"}` to that extension's devices |

In the dialplan, the wake context sits on a `Local/` leg **in parallel** with
the others, so the browser and the mobile number ring immediately and pay no
wait. It reads the AOR's contacts, calls the route, waits for a **new** contact
to appear, then dials **that one only** — re-dialling the whole extension would
ring the already-ringing browser a second time.

```
[did-business]
 same => n,Set(__REALCID=${CALLERID(num)})   ; before caller ID gets overwritten
 same => n,Dial(PJSIP/${EXT}&Local/${EXT}@wake-sip/n&PJSIP/${CELL}@${TRUNK},${RINGTIME})
```

**Two switches, not one.** `bf_softphone.wake_enabled` (default: on) is
separate from the SMS push switch. Turning off text-message notifications must
not turn off the phone: a text that waits for a wake costs nothing, a call you
cannot pick up is missed for good.

**The shared token** (`bf_softphone.pbx_wake_token`, Settings → Phone → Push
wake) must match the PBX side. Empty, the route refuses everything: a missing
secret does not become a free pass.

⚠️ **What everything else depends on**: the device must carry a UnifiedPush
`push_endpoint`. Without one the route answers `{"sent": 0}` and logs a
warning — and that log is the only place it shows.

**Encrypted, and bounded like the other transports.** A device that has handed
over its WebPush keys receives an encrypted wake (RFC 8291) with a 60-second
TTL: a wake that lands after the caller hung up is worth nothing. The ntfy
publish token only ever travels to the configured ntfy host, redirects are not
followed, and the endpoint is re-checked public at send time.

### A canary probe rather than a watcher

`res.users.softphone_wake_selftest` manufactures its own wake and publishes
to a canary topic instead of the user's endpoints, returning `up` / `degraded`
/ `down`. The module ships **no** `ir.cron` for it: drive it from a scheduler
you provide, an `ir.cron` of your own or an external probe. It exists because
the failure mode here is silent:
the route answers `200 {"ok": true, "sent": 0}` whether or not anything went
out, so a status-code probe stays green through an outage, and real traffic is
too sparse for a watcher to notice. It covers the five ways this can die
quietly — switch read false, user with no extension, no device registered,
ntfy token refused, ntfy unreachable — and it rings nobody, which is what
makes an hourly cadence safe.

## Security posture

- `sip_password` is a `groups="bf_softphone.group_softphone_manager"` field, so
  Odoo strips it from any read by a non-manager. A user only ever obtains their
  own, through `get_softphone_config()` — never a uid passed in by the client,
  never `localStorage`.
- The SIP secret and the AMI secret are **encrypted at rest** (Fernet, key read
  from the environment or `odoo.conf`, never from the database). Without a key
  the module refuses to store a secret rather than storing it in the clear.
- Contact search runs in the caller's own `self.env` (no `sudo()`), throttled at
  thirty per minute: the address book cannot be harvested.
- TURN credentials are minted server-side with a short TTL for an
  authenticated user, rather than being served from a public `turn.json`. The
  provider key itself never leaves the server.
- `/bf_softphone/ws_auth` is meant to be wired as an nginx `auth_request`
  endpoint, so that a SIP WebSocket does not reach Asterisk without a token
  Odoo issued to a group member. The check is stateless (HMAC) and re-confirms
  group membership, so removing someone from the group revokes them
  immediately. ⚠️ **Installing the module does not switch this on** — until
  your reverse proxy calls it, `/ws` stays anonymous:

  ```nginx
  location = /bf_softphone/ws_auth { internal; proxy_pass http://odoo; }
  location /ws { auth_request /bf_softphone/ws_auth; proxy_pass http://asterisk; }
  ```
- Hanging up is scoped: a channel name arriving from a client is refused unless
  it is proven to belong to the caller.

## Page load (18.0.2.10.1)

The floating bubble no longer holds the web client back: the group check, the
SIP configuration and the JsSIP load run after the first paint instead of
inside `onWillStart`. Until the SIP agent is built, a click on a `tel:` link
keeps the browser's default behaviour instead of being swallowed.

## Languages (18.0.2.11.0)

Labels and messages are written in English in the source; the French ships in `i18n/fr_CA.po`. Before this version they read in French for every user, including users set to English. Refusals (access, invalid key, number that cannot be dialled, PBX link down, search throttling) are in the language of the user who acts. The labels of a PBX-dialled call, the ringing extension and the name shown on the user's phone, follow the user even when the mobile request carries no language or another one, and the "call back" activity of a missed call is in the user's language. In the web client, every `_t(...)` is extracted, and each label receives this module's French rather than the translation of another module that shares the same short text ("Mute", "Recent").

## End of call: who hung up, and why (18.0.2.12.0)

Each call placed through the browser phone keeps, on its call log record:

- **Ended by**: this phone, the other party, or the connection;
- **End cause**: the one JsSIP gives. `Terminated` is a normal hang-up. With
  *This phone*, `RTP Timeout` means JsSIP hung up **by itself** because the
  browser's audio connection failed; seen from the PBX, that BYE looks exactly
  like a click on *Hang up*. Before the call is answered JsSIP never gives
  `RTP Timeout`: a media failure while ringing comes out as `Canceled` (or
  `Rejected`), and only the `ice` events of the report tell them apart;
- **Softphone diagnostic** (developer mode): a JSON report. Every 2 s, the
  audio packets received, lost and sent, jitter, round-trip time and received
  level, for the last 90 seconds; plus ICE states, the selected candidate pair,
  tab hidden or visible, network lost or back, and the SIP WebSocket. A summary
  covers the whole answered call: samples with no packet received, longest gap,
  first gap, gap still open at the end.

No IP address is kept, only the type of the ICE candidates. With G.711 and no
silence suppression about 100 packets pass per sample in each direction: a
received count of 0 means the path is cut, not that nobody is speaking.

A call log that cannot be sent for lack of network waits in the browser (at
most 10 calls, 7 days) and is sent again at the next start of the phone or the
next logged call. The end time always comes from the device; the server accepts
it only between 8 days before and 5 minutes after its own clock, and takes its
own otherwise. The queue belongs to one database and one user: on a shared
computer, one user's calls never reach another's log. The server writes a
report only on a call of the user who sends it.

## Incoming call answered on another device (18.0.2.12.1)

When the mobile app (or another tab) answers while the browser is ringing, the PBX
cancels the browser's ringing with "Call completed elsewhere" (`Reason: SIP;cause=200`,
then `Q.850;cause=26`). Every `Reason` header is read, not only the first. The browser
then logs **nothing**: this is not a missed call, and no *Call back* activity is created.
A call from outside still reaches the call log through the provider's call records; an
internal call (extension to extension) answered on another device does not, for lack of
such a record.

## Voicemail in Odoo (18.0.2.13.0)

The bubble counts the messages not yet heard (Odoo serves the count: JsSIP does not read MWI),
and the **Messages** tab plays them, calls back or deletes. The path of a message:

1. Asterisk stores it in its mailbox, as before;
2. a script on the PBX host (outside this module, run every minute by cron) converts it to a
   WAV a browser can play and posts it to `POST /bf_softphone/pbx/v1/voicemail` (PBX token,
   multipart);
3. Odoo files it under the user who carries that extension (`bf.softphone.voicemail`), finds the
   contact and the logged call, and tells the browser over the bus;
4. heard in Odoo, the message moves to `Old` on the PBX (AMI `VoicemailMove`); deleted, it is
   removed from the PBX (`VoicemailRemove`) and archived in Odoo. The AMI account needs the
   `user` write class. A refusal from the PBX stays on the record (`pbx_sync_error`).

**Greeting.** The panel records it from the microphone or converts a file, to mono 8 kHz
16-bit WAV (what the PBX plays as is). The PBX asks `POST /bf_softphone/pbx/v1/greeting` for its
address, then plays it with `Playback(https://…)`. The address carries an HMAC of the content,
so a new greeting gets a new address and Asterisk's media cache has nothing to purge. Without a
greeting, or if Odoo does not answer within 5 s, the PBX plays its default greeting.

**Transcription** (18.0.2.19.0). This module stores and shows the text of a message. The engine
lives in an optional bridge (`bf_softphone_speech`, on `bf_speech`, not published here); without
it, no text.

## Colleagues and transfer (18.0.2.14.0)

The **Colleagues** tab lists the active internal users who carry an extension and share a
company with the user. A click dials the extension; the call stays on the PBX. Presence combines
the PBX (one AMI session: in a call, ringing, registered) and Odoo (a mobile app the push can
wake); the PBX is asked at most every 5 s per worker, and the list is re-read only while it is on
screen. A silent PBX shows "presence unknown". During a call, **Transfer** opens the same list and
sends a SIP REFER; extensions only.

## One tab rings, and a Phone page (18.0.2.15.0)

Every Odoo tab used to register with the PBX, and a call rang in each of them. A Web Locks lock now
makes **one** tab per browser the leader: it alone holds the SIP agent, rings, carries the audio
and logs. The other tabs follow its state over a BroadcastChannel and relay their gestures to it;
their header says "Other tab". When the leader closes, the next tab takes over. Web Locks needs a
secure context (HTTPS or localhost); elsewhere each tab keeps its own agent, as before. Tabs
already open keep the old code until they are reloaded.

**Phone page.** `/odoo/phone` shows the panel full page, installable as an app of its own with
**Install as app** (scope `/scoped_app/phone`, 18.0.2.21.1: under `/odoo`, Chrome only offered
the Odoo app already installed). Opened, it takes over from the other tabs, never during a call
or a ringing served elsewhere.

## Hold, attended transfer, audio devices, do not disturb (18.0.2.16.0)

- **Hold** puts the call on hold (SIP re-INVITE, the PBX plays its music) and resumes it.
- **Attended transfer**: "Announce first" holds the caller and calls the colleague; **Connect
  them** sends a REFER with Replaces. Going back, no answer or hanging up during the consultation
  returns to the caller.
- **Audio devices**: ringing output, call output and microphone, per browser. Firefox cannot
  choose the ringing output.
- **Do not disturb**: on each incoming call the PBX asks Odoo (`POST /bf_softphone/pbx/v1/dnd`)
  whether to send it to voicemail, ring silently or ring. Two settings per person (external
  calls, colleagues' calls) apply only while the mode is armed; the mode itself comes from an
  optional bridge (`bf_softphone_dnd`, not published here). Without it everything rings and the
  settings are hidden. Odoo silent, slow (over 2 s) or in error: it rings.

## A panel shaped like a phone (18.0.2.17.0)

370 × 600 px with tabs at the bottom (Keypad, Recents, Messages with the unheard count,
Colleagues, Settings), a round keypad that takes the focus, a **Recents** tab (the user's calls
from every source; one click calls back or blocks), and a call screen with avatar, formatted
number, call clock and round labelled buttons. A North American number shows as
`(514) 555-0142`.

## Business line: blocking, hours, pickup (18.0.2.18.0)

The PBX asks Odoo **one** question per incoming call on the line
(`POST /bf_softphone/pbx/v1/inbound`). For an external call, in this order:

1. `block`: the caller is in **Blocked numbers** (per company, stored in E.164, so any spelling
   matches); the PBX plays the out-of-service tone and hangs up. A hidden number follows the
   "Calls without a number" setting;
2. `closed`: the line is closed (Settings > Phone > Business line: always open, following a
   working-time calendar with its public holidays, or closed); the PBX plays the company's
   **closing announcement**, then the voicemail;
3. otherwise the do-not-disturb decision.

A colleague's call goes through step 3 only; any failure answers `ring`. **Pickup**: `*8` answers
the call ringing at a colleague, `**<extension>` a given one; the Colleagues tab shows
**Pick up** on a colleague who rings.

## Hold music and three-way calls (18.0.2.20.0, 18.0.2.21.0)

The company's **hold music**, fetched by the PBX, and an audio field that converts any file to
8 kHz WAV in the browser (closing announcement too). **Merge** after a consultation joins the
caller and the colleague in a three-way call mixed in the tab (WebAudio), without a conference
bridge on the PBX.

## Configuration

1. Settings → Phone: PBX host, and the TURN key (id + token).
2. Add the user to the **Phone user** group (or **Phone manager**).
3. On the user form, **Phone** tab: SIP extension and password (manager-visible
   only), then tick **Phone enabled**.

Each `sip_extension` must match a real PJSIP endpoint on the PBX. This module
consumes existing extensions; it does not provision the PBX.

## Requirements

- Odoo 18 with `base`, `web`, `mail`
- `bf_sms_archive` **18.0.5.17.0 or later**, which supplies
  `call.archive.call._ingest_one()`,
  `sms.archive.thread.normalize_phone()`, the partner matching, the mobile
  device token and the push transport — all reused here rather than
  duplicated. The phone is a capability of the same mobile session, not a
  second account to open on the device, and the two are upgraded together: an
  older `bf_sms_archive` raises `ImportError` at load.
  ⚠️ **`bf_sms_archive` is published under the Business Source License 1.1,
  not LGPL-3.** Production use is limited to your own internal business
  operations until its Change Date, after which that version converts to
  LGPL-3.0-or-later. This module does not run without it, so that restriction
  reaches any deployment of it — read its `LICENSE` before you build on this.
- An Asterisk PBX with AMI reachable from Odoo, and a TURN service for media
  relay.

## Bundled third-party code

JsSIP is vendored under `static/src/lib/` and is **not** covered by this
module's licence. See [`THIRD-PARTY.md`](THIRD-PARTY.md). It is ~240 KB and is
loaded **lazily** (`loadJS`), only for a group member who opens the panel, so
it never weighs on the back-end bundle for everyone else.

## Licence

LGPL-3. See [`LICENSE`](LICENSE).
