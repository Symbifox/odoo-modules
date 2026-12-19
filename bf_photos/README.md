# Photos (`bf_photos`)

Sort the photos you take, keep the good ones, and track the ones you share with
Pexels, Unsplash, Flickr or Wikimedia Commons, without ever copying a photo
library into Odoo. The pictures stay in Nextcloud; Odoo keeps a 256 px
thumbnail, the decisions and the register.

The photo library of a Symbifox Personal household lives in its Nextcloud
(Memories), never in Odoo: a photo library would turn a 0.4 GB household
database into hundreds of GB.

- A **Photos** app in the menu opens Memories in a new tab (Nextcloud refuses
  to be shown inside another site's frame).
- With single sign-on between Odoo and Nextcloud (OpenID Connect), the person
  is signed in to Nextcloud by their Symbifox session: no second password.
- The address comes from the system parameter `bf_photos.nextcloud_url`, set
  when the household Nextcloud is put in service. Without it, the tile says the
  library is not open yet.

## Contributions

**Photos › Contributions** is the register of the photos a person shares with
Pexels, Unsplash, Flickr or Wikimedia Commons: file name, platform, date sent,
batch, public page, alt text, keywords, location and licence. Each entry links
to the file in Nextcloud; the photo itself is never copied into Odoo.

- **Private.** Each person sees only their own contributions, through every
  screen and the API, administration rights included. An entry is always its
  author's: it cannot be created for, or handed to, someone else. There is no
  chatter: followers and tracked values are readable by every employee or
  administrator, whoever owns the record. Limit: a system administrator who edits record rules or runs
  code as superuser can still read them.
- **Import a batch.** List the files of the batch, and add the alt text CSV of
  the batch if there is one (columns `File`, `Location`, `Alt text`,
  `Keywords`). When a list is given, it is the batch: the CSV only adds the alt
  text of the listed files. Without a list, every line of the CSV is imported.
  Importing again never doubles an entry, never moves its status backwards,
  never touches a declined or withdrawn photo, and only fills fields that are
  still empty: what the person wrote by hand stays.
- **Status.** To consider, Set aside, Kept, Ready to upload, Sent, Published,
  Declined, Withdrawn. A photo *sent* or *published* has gone to a platform.
- **To consider.** The first menu shows the candidates for the next batch as a
  wall of thumbnails, with **Keep** and **Set it aside** on each. A kept photo
  moves to *Kept*, then to *Ready to upload* (by the retouch service, or by
  hand without it); one set aside can be reconsidered. A
  candidate carries a 256 px thumbnail without metadata and the path of its
  original in Nextcloud (**Open the original**), never the photo itself, and no
  send date until it is sent. Candidates are proposed from outside (a script
  reading the Nextcloud library); the module only shows and sorts them.
- **The RAW sort.** `gone_filenames()` returns the file names of the caller's
  photos that went to a platform, archived ones included (tidying the list
  never releases a RAW). The workstation's RAW sort reads it and keeps the RAW
  of those photos: it finds the capture instant in the file name, so keep the
  camera name (e.g. `PXL_20261202_190910476__Lakeside.jpg`).

### The retouch service (optional)

🪄 **Enhance the image**, **Adjust** and **Ask Gen again** hand the work to a
retouch service that runs next to Odoo, not in it: a script of the server reads
the requests, renders the file from the original in Nextcloud, has the AI
assistant (Gen) write its alt text and keywords, and writes the result back.
That script is not part of this module. Turn the buttons on with the system
parameter `bf_photos.retouch_service` = `1` once such a service runs.

- **Without it** (a new install), those buttons and their keys (**E**, **R**)
  are hidden, the status reads **Kept**, and a kept photo is moved to **Ready to
  upload** by hand (**Move to…**, the status bar or the Pipeline): its original
  is the file sent.
- **With it**, the status reads **Kept · waiting for retouch**, a kept photo
  reaches Ready to upload by itself once its file is made, and Ready to upload
  is refused by hand for a photo without that file.
- An install upgraded from an earlier version keeps the service on.

### The mosaic

**To consider** shows the candidates like Nextcloud Memories: rows of equal
height, each photo as wide as its shape asks, by day of capture, newest first.
A slider sets the row height (kept in the browser), a date scroller on the right
jumps to a month or a day, and a checkbox on each photo or day header selects
several to **Keep** or **Set it aside** at once. Clicking a photo opens a viewer
with Nextcloud's large preview (photo pages group only; otherwise the
thumbnail).

- **Sort fast.** Keys: **P** keep, **X** set aside, **U** reconsider, **E**
  enhance, **0–5** stars, **6–9** a red, yellow, green or blue label, **B**
  before / after, **R** adjust, **C** compare the 2 to 4 selected photos, arrows
  to move, **?** for the list. After P or X the viewer moves to the next photo.
- **Bursts.** Photos taken within 3 seconds of each other stack under the
  first one (a checkbox turns this off); a badge opens the stack.
- **Everything** shows every photo whatever its status, so a day can be sorted
  in one pass. Each day header says how many photos of the day were kept, in
  green between 10 and 20 %.
- **Before / after.** A slider over the photo compares the retouch with the
  original preview.
- **Adjust** (**R**). On the original, previewed live in the viewer: a quarter
  turn either way, straighten (±10°, zoomed in just enough to leave no empty
  corner), a crop frame (free or 3:2, 4:5, 1:1, 16:9, in portrait or
  landscape), and sliders for exposure, contrast, shadows, highlights,
  saturation, temperature and hue (a double-click puts one back to 0).
  **Save** keeps everything on the entry and the retouch service renders the
  file again from the original within the minute, with the same arithmetic as
  the preview (`models/photo_adjust.py`, mirrored line for line in
  `static/src/photo_adjust.js`). Only the image is redone: Gen is not asked
  again and the texts stay. Moving a slider makes the photo **Adjusted by
  hand**: the sliders replace 🪄, and choosing a 🪄 setting again takes over
  (the sliders stay stored, unused). The turn, straightening and crop always
  apply, whatever the setting. **Reset** puts the whole photo back, unturned
  and neutral.
- **Ask Gen again.** On a photo ready to upload, in the viewer and the form: Gen
  looks at the photo as it is now (cropped, adjusted) and rewrites its alt text
  and keywords, in the entry and in the file, within the minute; the pixels do
  not change. A photo whose render is pending is described once it is rendered.
  A file retouched by hand since the last retouch is never touched: the photo
  says so (**Texts problem**), as when Gen cannot answer, and **Try again** in
  the queue asks for the texts again, not the image.
- **The original, always.** Adjust is drawn on the original only: when it cannot
  be read, Adjust closes and says so rather than drawing on the retouched
  thumbnail. Once a 🪄 setting has taken over, Adjust opens with neutral
  sliders (the turn and straightening kept), so saving a new crop keeps the 🪄.
- **Retouch queue** (with the retouch service). The header shows the photos waiting for 🪄 and those whose
  retouch failed, with **Try again**. When the oldest has waited more than five
  minutes, a red notice says the retouch is not running.
- **Map.** Photos whose Nextcloud metadata carry a position (latitude,
  longitude, altitude, read by the proposal script) show on an OpenStreetMap
  map, grouped when close; a pin opens the viewer. Tiles come from
  tile.openstreetmap.org, which sees the area shown, like any map, but no file
  and no pin. A shared page shows a map only when its author turns it on, and
  then with positions rounded to about 1 km (see Shared pages). The map library, Leaflet 1.9.4 (BSD-2-Clause), is
  bundled in `static/lib/leaflet` and loaded only when the map opens.

### Pipeline

**Photos › Pipeline** shows the same entries as a board, one column per
status in the order of the work (to consider, kept, ready to upload, sent,
published, set aside, declined, withdrawn), empty columns included. Cards carry
the thumbnail, stars, the colour label, 📍 when the photo has a position, and
the state of its retouch. Clicking a card opens the viewer on its column.

### Moving a photo between statuses

A photo moves from any status to any other, by hand: by dragging its card on
the Pipeline, with the status bar of its form, or with **Move to…** in the
viewer and the mosaic's selection bar. A move that has a consequence is asked
first, and nothing moves on No:

- **Out of Sent or Published** (to anything but the other one): the register no
  longer says the photo went to a platform, so its RAW, if it is not filed under
  `RAW/` yet, can be purged again 48 hours after the photo is set aside.
- **Back to Kept** with a retouched file (with the retouch service): the retouch is redone from the
  original, over that file. Keeping a set-aside photo (**Keep**, **P**) or
  retouching it (🪄, Adjust) asks the same.

A consequence that appears after the Yes (the retouch made the photo ready
meanwhile) is asked again. With the retouch service, **Ready to upload** is
refused for a photo that has no retouched file: the retouch puts it there once
its file is made, so move it to **Kept**. Without it, a photo moved there takes
its original as the file to send. A move into Sent or Published by hand dates the sending and names
no batch.

### One viewer, everywhere

A click on a photo opens the same viewer from the mosaic, the Pipeline, the map
and the form (**🖼 Open in the viewer**), with all its tools: keep, set aside,
stars, labels, 🪄, Adjust, before / after, **Move to…**, **⬇ Download** and
**Details** (the form). Opened from another screen, the viewer shows the photos
of that screen, whatever their status.

**Retouching is keeping.** 🪄 or Adjust on a photo to consider or set aside
moves it to Kept. A photo that went to a platform (sent, published, declined,
withdrawn) is never retouched: the file there would no longer be the one here.
Its 🪄 and Adjust stay in view, greyed, with the reason.

### Download

**⬇ Download** in the viewer, the form, the mosaic's selection bar and the
list's actions, and **D** in the mosaic, gives the retouched file of each photo,
else its original, metadata and position kept: the person downloads their own
photos. One photo comes alone; several come as one `.zip` (stored, not
compressed: photos are compressed already), named after the date and time.
**Select all** (or **Ctrl+A**) selects every photo of the tab.

- Photos the plan cannot find in Nextcloud are named before the download, and
  in a `_not-found.txt` file of the `.zip`.
- A `.zip` holds at most 300 MiB and 500 photos (one photo alone comes whatever its size). A heavier selection is offered
  as parts, to download one after the other: each part holds one of the
  server's workers while it goes.
- The files are read with the household's Nextcloud account and relayed by
  chunks, without a copy on the server. The `.zip` announces its exact length,
  so a transfer cut short shows as a failed download, never as a `.zip` that
  looks whole. Reserved to the photo pages group.

### Published, by hand

Pexels says by email or on its site when it accepts a photo; Odoo cannot read
it. **Mark as published** (in the viewer, the form, or the list's actions, or by
moving the photo from Sent to Published) records it, dated, from Sent or from
Ready to upload when the photo went up without being marked Sent. The viewer
takes the photo's page on the platform next to it. **Back to Sent** undoes it.
Both states keep the RAW.

## Shared pages

**Photos › Shared pages** (group *Photos: shared pages*, granted by hand) builds
a page of photos from the household's Nextcloud, shared by a secret link or,
once the household's privacy assessment is done, published to everyone.

- **Nothing is copied, no original is exposed.** The page and its images are
  served by Odoo on their own host (`bf_photos.pages_host`). Each image is
  Nextcloud's preview of the photo, re-encoded without its metadata (so without
  its location), read with a service account (`bf_photos.nc_user`,
  `bf_photos.nc_app_password`) and passed on. A Nextcloud share link would not
  do: even with "hide download", its public WebDAV serves the original, GPS
  included.
- **Bounded.** A page shows images from the folders of `bf_photos.page_roots`
  only (one per line; `/Photos` and `/Documents/Pexels` by default), JPEG, HEIC, PNG or WebP; anything else is
  refused, so the relay cannot serve another file of the account.
- **Put on a page.** Select photos in the mosaic (or in the list) and **Put on a
  page**: a new page, private and unpublished, or one you already have. A photo
  put there by hand stays on a page that follows a platform, whatever its
  status; one the page had let go is put back. Each
  photo goes on as its retouched version when there is one, otherwise as its
  original (a retouch made later does not follow by itself). Photos already on
  the page, and photos outside the folders a page may show, are left out and
  counted. The page's form opens.
- **Layout.** The same justified rows as the mosaic, a size slider, a scroller
  and a viewer. A private page is not indexed and never sends its address in a
  Referer.
- **Grouping.** By day, month, year or place, oldest or newest first: the
  author sets how the page opens (**Group by**, **Order**), and a visitor can
  choose otherwise on their side, without anything being written. Dates are
  read in the author's time zone; a photo that came from the mosaic keeps the
  capture instant of its entry, corrected by the ingestion (Nextcloud reads the
  local time of a camera without a time zone as UTC). The place is the entry's,
  or the one in the file name (`…__Pine-Hill.jpg`), and can be changed on the line.
  Photos without a date, or a place, come last.
- **Map** (off by default). When the author turns it on, a **Map** button shows
  where the photos were taken, grouped when close; a pin opens the viewer.
  Positions are **rounded to about 1 km** (two decimals of a degree) when they
  are stored on the page's line, whoever writes them: the exact spot never
  reaches the page, private or public, except through a **RAW link**, which
  downloads the file as it is, location included. The page carries the order of
  the photos, never their hour. They come from the photo's entry, or
  from Nextcloud for a photo added by hand. The tiles come from
  tile.openstreetmap.org, which sees the area shown and the site's name, never
  the page's address. Leaflet is loaded only when the map opens; on the host of
  the pages, `/bf_photos/static/lib/leaflet/` must be let through and the
  Content-Security-Policy must allow images from `https://tile.openstreetmap.org`.
- **Add my contributions** fills a page with the photos sent to a platform, with
  their alt text and their page there.
- **Follows my published photos on** a platform keeps the page in step by
  itself: a photo marked Published joins it with its page there, alt text and
  place; one sent back to another status leaves it. Photos added by hand stay.
- **RAW link.** A photo can link to the RAW kept for it (`bf_photos.raw_root`,
  `/Photos/RAW` by default):
  a permanent, read-only Nextcloud link, created by its button. Whoever has it
  downloads the file as it is, location included.
- **Public pages** are refused until `bf_photos.public_pages_allowed` is set,
  and close again if it is removed.

A hand retouch is safe: the script keeps the Nextcloud etag of the file it
wrote and never overwrites a file changed since. When the file of a prepared
entry is deleted from the upload folder, the entry is set aside.

Sending to the platforms stays manual for now: Pexels and Unsplash have no
upload API; Flickr and Commons do, and may come later.

Labels are written in English; French (Canada) comes from `i18n/fr_CA.po`.

## Requirements

* Odoo 18.0 (`base` and `web` only).
* A Nextcloud reachable from the Odoo server, for the originals, the previews
  and the shared pages (`bf_photos.nextcloud_url`, `bf_photos.nc_user`,
  `bf_photos.nc_app_password`). Without one, the register, the mosaic, the
  Pipeline, the list and the map still work on the thumbnails.
* Optional: [`bf_nextcloud_browser`](../bf_nextcloud_browser), to read a
  storage with the person's own Nextcloud connection.
* Optional: a retouch service next to Odoo (see *The retouch service*); it is
  not part of this module.

## Languages

English, and French (Canada) in `i18n/fr_CA.po`.

## Licence

Business Source License 1.1, see `LICENSE`. This version becomes available
under LGPL-3.0-or-later on the Change Date the `LICENSE` sets (2028-12-18).

## 18.0.12.0.0: pages from the mosaic, grouping and a map

- **Put on a page** from the mosaic or the list: selected photos go on a new
  page or one you have, retouched version first. Photos put there by hand stay
  on a page that follows a platform.
- A page groups by day, month, year or place, oldest or newest first. The
  author sets how it opens; a visitor can choose otherwise without anything
  being written.
- An optional map on a page, off by default, with positions rounded to about
  1 km when they are stored. The page carries the order of the photos, never
  their hour.
- **Refresh from Nextcloud** reads in bounded passes and says how many photos
  are left; click again to go on. It now also reads the position.
- The migration fills the place, rounded position and capture time of existing
  lines; on a page already published, a place is kept only when it matches the
  caption.

## 18.0.11.1.1: labels that read right in French

- The sort menu is labelled "Sort by", and a crop with no fixed ratio
  "Freeform". The bare "Order" and "Free" took another module's French
  ("Commander", "Gratuit"), since Odoo merges every module's interface terms.
- The badge on a sent or published photo uses the same label as its tab.

## 18.0.11.1.0: first publication

- The retouch service is optional: 🪄, Adjust and Ask Gen again show only
  where `bf_photos.retouch_service` is set. Without it, a kept photo is made
  ready by hand and the batch sends its original.
- Neutral default folders (`/Photos`, `/Documents/Pexels`, `/Photos/RAW`),
  each a system parameter.
