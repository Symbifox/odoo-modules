# Scan from your phone (`bf_scan`)

`bf_contact_enrichment` already serves a standalone, installable page at
`/scan`: point the phone at a business card, correct what was read, save the
contact. Ten seconds, one hand, no app to install.

This module keeps that page and adds the two other pieces of paper that end up
in a pocket.

## What it adds

| Tile | What the photo becomes | Who sees the tile |
|---|---|---|
| Business card | a contact (unchanged, served from `/scan/carte`) | contact enrichment group + the right to create a contact |
| Invoice | a **draft** vendor bill, the photo attached in its thread | the billing group + the right to create a bill |
| Document | a note in the **`bf.note` pad**, with a reminder that becomes an activity — or straight into the thread of any record | any internal user who may create a note |

`/scan` itself becomes the home screen: three tiles, and a tile only shows up
when the person may actually perform that gesture.

## What it does not do

* **It does not read.** No prompt, no gateway call. Reading a bill belongs to
  `bf_invoice_ocr`, and a photographed bill is left at `ocr_state = none` so
  that module's hourly pass picks it up the day it can read images. Marking it
  `error` today would hide it from that pass forever.
* **It does not guess the record.** The picker goes through
  `bf.chatter.target`, which only ever returns records the person may read.
* **It does not widen a right.** Each tile is gated on the right of the gesture
  it performs — and the gate is the model's create right *and* the group, so a
  person who can create a bill through some other group still does not get a
  billing page.
* **It does not trust the file name.** The type is decided on the bytes. HEIC
  is recognised in order to be refused by name, because nothing here decodes
  it — the page re-encodes camera captures to JPEG before they ever leave the
  phone, which is what makes an iPhone capture work.

## The installed app

The web app manifest keeps its identity (`id`, `start_url` and `scope` all stay
`/scan`), so a phone that already installed the card page gets the new home
screen in place — not a second icon beside the old one. The name becomes
*Numériser*, and the manifest gains three shortcuts, one per tile.

The service worker is the one from `bf_contact_enrichment`, extended to cache
this module's assets too, under a new cache name.

### Finding it in the first place (18.0.1.1.0)

A page nobody knows about is a page nobody uses: before this version, `/scan`
had to be typed. The module now adds a **Numériser** entry to the application
grid, held by the internal-user group, so every employee has it where they
already look.

The entry is a URL action, never a server action: Odoo refuses to run a server
action for anyone who lacks write access on its model, so a tile built that way
fails for every ordinary employee. A test pins the action type for that reason.

### From the Symbifox Mobile app (18.0.1.2.0)

A token API at `/bf_scan/mobile/v1` opens the same three gestures to the Android
app: `capacites` tells the app which tiles the user may see, then `document`,
`facture`, `carte/lire` and `carte/enregistrer` take a multipart photo (JPEG, PNG,
WEBP or PDF, recognised by its bytes). Each route authenticates the device, acts
as its user, and calls **the same methods as the page**, so rights and refusals
are written once. A refusal comes back as `400` with a readable `detail`, and the
transaction is rolled back first: the page methods *return* their refusals, and
Odoo commits a normal response.

This version also fixes the **Open the note** link after a document deposit,
which pointed at an action that does not exist and showed "Missing action".

### Offline replay (18.0.1.3.0)

Symbifox Mobile keeps a photo taken without a connection in a queue and sends it
again until it gets an answer. A photo sent again after a dropped connection no
longer creates a second draft bill or a second note: `document` and `facture`
accept a `client_uuid`, and a repeat of the same gesture receives the original
response instead of acting twice. The same identifier reused for a *different*
gesture is refused rather than answered with another gesture's result. Receipts are
kept per user for thirty days.

## Languages (18.0.1.4.0)

Labels and messages are written in English in the source; the French ships in `i18n/fr_CA.po`. Before this version they read in French for every user, including users set to English. The scanning pages carry the user's language (`lang` attribute) and the messages their scripts show, so an English-speaking user reads errors and confirmations in English. The offline cache of the installed app is renamed, so a phone that installed an earlier version loads the new scripts instead of keeping the French ones.

## Fresh cache for the card fix (18.0.1.4.1)

The offline cache of the installed app is renamed again (`bf-scan-v5`), so a
phone that installed an earlier version loads the corrected card script of
`bf_contact_enrichment` 18.0.2.6.5, which no longer sends a new card as an
update of a contact that does not exist.

## Requirements

`bf_contact_enrichment`, `bf_bloc_notes` and `account`. Reading is optional:
without `bf_invoice_ocr` the invoice tile still deposits the bill, and the page
says the automatic reading is not installed here.
