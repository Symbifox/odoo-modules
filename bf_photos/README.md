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
- **Retouched from** (18.0.16.0.0). The service may start from the photo's RAW
  rather than its JPG when that gives a better result: where the JPG's whites
  are burnt out and the RAW, lined up on it, brings their detail back. The
  form shows what the last retouch started from (**JPG** or **RAW**) and why,
  in the service's words. A photo adjusted by hand (Adjust, a crop, the
  *Manual* setting) always starts from its JPG, so the result matches the
  preview. Only the service writes these fields.

### The mosaic

**To consider** shows the candidates like Nextcloud Memories: rows of equal
height, each photo as wide as its shape asks, by day of capture, newest first.
A slider sets the row height (kept in the browser), a date scroller on the right
jumps to a month or a day, and a checkbox on each photo or day header selects
several to **Keep** or **Set it aside** at once. Clicking a photo opens a viewer
with Nextcloud's large preview (photo pages group only; otherwise the
thumbnail).

A jump far into the past (18.0.17.0.0) opens straight at that day, however many photos come
before it: the photos after it load as you scroll down, the newer ones as you scroll back up.
**Select all**, the map and the viewer still reach every photo of the tab.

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
  and no pin. A new shared page shows its map, open on arrival, with positions
  rounded to about 1 km; its author turns either off (see Shared pages). The map library, Leaflet 1.9.4 (BSD-2-Clause), is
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
  `RAW/` yet, can be purged again as soon as the photo is set aside.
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

### My steps (18.0.14.0.0)

Not everyone uses every step. Each person chooses theirs, for themselves only:
**Steps…** next to the mosaic's tabs, or **Photos: my steps** in their
preferences. **To consider**, **Set aside** and **Published** are always there;
**Kept**, **Ready to upload**, **Sent · in review**, and **Declined and
withdrawn** (together) can be taken out. Every step is used until the person
takes one out: nothing changes for anyone else.

- A step taken out disappears from that person's screens: the mosaic's tabs, the
  Pipeline's columns, **Move to…**, the form's status bar and the List's filters.
  While it still holds some of their photos, it stays shown with "(not in your
  steps)" until it is empty. Taking a step out moves no photo.
- **Keep** (**P**) goes to the next step in use: Ready, Sent or even Published
  (a keep into Sent or Published dates the sending, as a move by hand).
- **Mark as sent** takes the photos of Ready to upload, or of the step used
  before Sent when Ready is out; without Sent, it marks them Published, dated
  today. **Mark as published** works from the same steps. The Pexels batch
  starts from them too.
- **Back** from Published goes to Sent, or to the step used before it. Out of
  Sent and Published, it is asked first (the RAW may be purged again).
- A move by hand into a step taken out is refused. The import, the scripts and
  the retouch write the status as before.
- **The retouch still works on Kept.** 🪄 and Adjust keep a photo first, into
  Kept, whatever the steps: it is where the retouch waits. A person without Kept
  sees it, with its word, while the retouch runs; the retouch then puts the photo
  in Ready to upload, which shows the same way if it was taken out. Without Kept,
  **Keep** sends a photo to Ready with its original, as without the retouch.

### Storages

**Configuration › Storages** lists the folders new photos are proposed from, each checked at
its own frequency (15 minutes at the shortest). A photo is known by its file id in its storage,
then by the SHA-1 of its content: the same photo in two storages, or twice in one, is proposed
once. A first check proposes what the folder already holds, or sets it aside, as chosen; more
than 2,000 new photos at once wait for **Propose them anyway**.

- **Nextcloud (my connection).** A folder of your own Nextcloud, read with your connection
  (`bf_nextcloud_browser`, **Nextcloud › Connections**). **Share with the service account**
  lets the viewer's large previews, the downloads and the batches read it.
- **Another Nextcloud (WebDAV).** A folder of another server, another Nextcloud most often:
  its WebDAV address (`https://cloud.example.org/remote.php/dav/files/<user name>`), the user
  name and an app password. Any WebDAV server works; another Nextcloud also gives its file ids,
  checksums and photo dates in the listing.
- **SFTP server.** A folder on a server reached over SSH: name, port, user name, and a password
  or a private key (OpenSSH or PEM, its passphrase as the password). The **Server key** is the
  fingerprint of the server's key (`SHA256:…`, as `ssh-keygen -l` shows it): a server whose key
  is unknown, or another, receives neither the password nor the key. The first **Test the
  connection** says which key the server presented, to check with whoever runs it. SFTP needs
  the Python package `paramiko` on the Odoo server; without it, the module installs and runs,
  and SFTP storages are refused with that reason.
- **Server script.** A folder a script of the server reads by itself, with rules of its own;
  Odoo keeps its frequency and its last result.

On another server, a folder is only read: nothing there is ever written, moved or deleted. Each
new photo is read once, for its SHA-1, a 256 px preview without metadata, and the date and
position of its EXIF (another Nextcloud gives them in the listing). A photo that cannot be read
(the server refuses, the transfer is cut or takes more than 3 minutes) is not proposed yet: it is
read again at the next check, and the storage says how many waited. A lost SSH connection, or
five refused reads in a row, ends the check there. The password and the key are
typed into their own masked fields and never shown again: only system administrators can read
them, and **Forget the password and the key** removes them. They are stored as they are typed,
not encrypted (as the service account's app password is): whoever can read the database, or is a
system administrator, can read them; give an app password made for this use, one you can revoke.
An address that is not on the public Internet (the server's own, a LAN, 100.64.0.0/10…) is
refused unless `bf_photos.remote_private_allowed` is set, both when the name is resolved and on
the address the connection really reached; a plain `http://` address too, and redirections are
never followed.

The **Server key** is trusted as the person confirms it: Odoo checks that the server presents that
key, not that it is the right one. Compare it with what whoever runs the server says (`ssh-keygen
-l -f` on its host key), never with what the first connection showed alone.

**A kept photo is copied into the household's Nextcloud.** Once a photo of another server is
kept, or moved further, it is copied by the household's service account into the storage's
**Copy kept photos to** folder (`bf_photos.copy_root`, `/Photos/Imported` by default, then one
folder per storage), with the folders it had on the server. From then on it is a photo like the
others: viewer, downloads, pages, batches. Only a photo found by its owner's own storage, under
the storage's folder, is ever copied: its storage and its place on the server are written by the
checks only. The copy is checked against the SHA-1 read when the
photo was proposed; a file already there with the same content is taken as the copy, another
file of the same name is left alone and the copy takes a name of its own. A copy that fails says
why on the photo and is tried again (**Photos: copy kept photos to Nextcloud**, every 15
minutes); a photo set aside before its copy is not copied. A storage's copy folder is its own (two
storages never share one), strictly under `bf_photos.copy_root`, where the service account writes, and that must be under the folders the
household's photos are read from (`bf_photos.page_roots`). When `bf_photos.nc_path_map` is set,
the copy root must also be under one of its folders: otherwise the copies wait, and each photo
says that the service account does not see its folder.

## Shared pages

**Photos › Shared pages** (group *Photos: shared pages*, granted by hand) builds
a page of photos from the household's Nextcloud, shared by a secret link or,
once the household's privacy assessment is done, published to everyone.

- **No original is exposed.** The page and its images are served by Odoo on
  their own host (`bf_photos.pages_host`). Each image comes from Nextcloud's
  preview of the photo, re-encoded without its metadata (so without its
  location), read with a service account (`bf_photos.nc_user`,
  `bf_photos.nc_app_password`). A Nextcloud share link would not do: even with
  "hide download", its public WebDAV serves the original, GPS included.
- **Reduced copies, kept by Odoo.** The photos in the rows (and a travel
  journal's cover) are the page's own reduced copies: WebP, at most 1600 × 640
  (the cover 2400 × 1600), made once from the preview and written again without
  any metadata (no EXIF, no position, no colour profile; colours turned into sRGB
  first). A visit no longer
  waits on Nextcloud for every photo: a copy is made the first time a visitor
  asks for it, or by **Refresh from Nextcloud**, then served from Odoo at an
  address that carries its key, which the visitor's browser keeps for a year (a
  shared cache, a week for a public page). A visitor who asks for a copy while
  Refresh holds the page gets it without its being kept.
  Refresh reads every photo again and makes again the copies of the files that
  changed (their Nextcloud etag). The large photo of the viewer is still
  Nextcloud's preview passed on. About 70 KB a photo (30 to 178 KB measured on
  real photos), against 133 KB for the smaller preview the rows used to relay.
- **A photo Nextcloud gives no preview of** (above its preview limits: a
  108 MP JPEG needs 432 MB where Nextcloud allows 192 MB by default, and a file
  over 50 MB is not even tried) is read whole by Odoo, once, and reduced there:
  its copy in the rows, and a copy for the viewer (at most 2048 × 2048), kept
  like the others and made again when the file changes. Only when Nextcloud
  answers that it has no preview: Nextcloud down or slow never sends a visit to
  the original. A JPEG only, of 128 MB and 120 MP at most (50 MP when
  progressive), checked on its name, its first bytes and its header before the
  rest is read; a baseline JPEG is decoded at a half, a quarter or an eighth of
  its size (about 105 MB more for a 108 MP photo, measured). One transaction
  reads it at a time, and a file that could not be reduced is not read again
  for six hours, unless it changes. Without it, the photo stayed broken on the
  page and in the viewer.
- **A photo Nextcloud no longer finds** at its place, and that the page never
  could read, is left off the page and shown in red on the form, with a warning;
  a visit does not look for it again for six hours (Refresh looks at once). Only
  Nextcloud's 404 says a file is gone: maintenance or a refused password says
  nothing about it. A file deleted from Nextcloud (gone from its path and by its
  id) leaves the page at the next Refresh, its copies with it; a file only moved
  keeps its place.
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
- **Looks** (**Look** on the form): **Mosaic**, rows of photos, light or dark
  like the visitor's device; **Travel journal**, a large cover photo under the
  title (the one chosen as **Cover photo**, otherwise the first landscape
  photo; the cover stays put once made), the days in large serif headings, captions on hover; **Gallery**, on
  black, larger photos and wider gaps, captions on hover. Each shows the days
  the photos were taken and how many there are under the title.
- **Layout.** The same justified rows as the mosaic, a size slider, a scroller
  and a viewer that fetches the next photo ahead. The rows are sized before the
  page's script runs, so the browser loads only the photos near the screen. A
  photo opens with Enter as well. A private page is not indexed and never sends
  its address in a Referer.
- **Grouping.** By day, month, year or place, oldest or newest first: the
  author sets how the page opens (**Group by**, **Order**), and a visitor can
  choose otherwise on their side, without anything being written. Dates are
  read in the author's time zone; a photo that came from the mosaic keeps the
  capture instant of its entry, corrected by the ingestion (Nextcloud reads the
  local time of a camera without a time zone as UTC). The place is the entry's,
  or the one in the file name (`…__Pine-Hill.jpg`), and can be changed on the line.
  Photos without a date, or a place, come last.
- **Map** (on, and **Map open on arrival**, for a page made from 18.0.15.0.0; a
  page made before keeps what it had, closed on arrival). A **Map** button shows
  where the photos were taken, grouped when close; a pin opens the viewer.
  Positions are **rounded to about 1 km** (two decimals of a degree) when they
  are stored on the page's line, whoever writes them: the exact spot never
  reaches the page, private or public, except through a **RAW link**, which
  downloads the file as it is, location included. The page carries the order of
  the photos, never their hour. They come from the photo's entry, or
  from Nextcloud for a photo added by hand. The tiles come from
  tile.openstreetmap.org, which sees the area shown and the site's name, never
  the page's address. The pins show the rows' own copies, and are drawn again
  on zoom only. Leaflet is fetched once the page has loaded (or when the button
  is approached), not with the page; on the host of
  the pages, `/bf_photos/static/lib/leaflet/` must be let through and the
  Content-Security-Policy must allow images from `https://tile.openstreetmap.org`.
- **Theme** (18.0.15.0.0). **Configuration > Page themes** holds one's own
  themes and the global ones: colours (**As the look**, a palette: Paper, Night, Forest, Sand, Ocean,
  or **My colours**, written `#rrggbb`, with a warning when the text's contrast
  is below 4.5, WCAG), fonts of the titles and of the text (System, Inter,
  Lexend, Montserrat, Newsreader, Classic serif: the four named are served by
  the module itself from `static/fonts`, under the SIL Open Font License, never
  fetched from a font service), a **Background photo** behind the title or the
  whole page (the page's cover photo, else its first landscape photo), the size
  of the photos, the space between them and their corners, and **The page's
  figures** under the title (photos, days, places). A theme is its author's only,
  or **global** (18.0.15.1.0): made and changed by an administrator, offered to
  every author, who wears it as it is or uses **Make my own copy** to change it.
  Four global themes come with the module (Light notebook, Dark gallery,
  Magazine, Forest walk); an upgrade never rewrites them, and they are archived
  rather than deleted (a deleted one would come back at the next upgrade). **Photos: my page
  theme** in the preferences sets the default; a page's **Theme** replaces it;
  an archived theme is set aside. What is left **As the
  look** keeps the look's own style. The page's style is built from checked
  values only, and the texts are escaped. On the host of the pages, `/bf_photos/static/fonts/` must
  be let through and the Content-Security-Policy must allow `font-src 'self'`,
  or the pages fall back on the device's fonts.
- **My page blocks** (18.0.15.1.0, under Configuration). The author's own
  **About**, **Links** (`https://` only) and **Footer**, at the end of all their
  shared pages, whatever the theme (until 18.0.15.0.0 they were part of a theme;
  the upgrade moves to the author the blocks of their active default theme, else of
  an active theme a page wears; of the other themes, the about and the footer are
  written to the log and the links are dropped).
- **Texts by group** (18.0.15.0.0). On the page's tab of that name, **List the
  groups** lists the page's days, months, years or places as it groups them now;
  a text written under one shows under that group, also when a visitor regroups
  the page the same way. Texts already written stay when the grouping changes.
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
* Optional: the Python package `paramiko`, for SFTP storages. Without it the
  module installs and runs, and SFTP storages are refused with that reason.
* Optional: a retouch service next to Odoo (see *The retouch service*); it is
  not part of this module.

## Languages

English, and French (Canada) in `i18n/fr_CA.po`.

## Licence

Business Source License 1.1, see `LICENSE`. This version becomes available
under LGPL-3.0-or-later on the Change Date the `LICENSE` sets (2029-01-01).

## 18.0.16.0.0: retouched from the RAW when it does better

- With the retouch service, a photo may be retouched from its RAW rather than
  its JPG, when the JPG's whites are burnt out and the RAW, lined up on it,
  brings their detail back. Two read-only fields on the form, **Retouched
  from** (JPG or RAW) and **Why this source**, say what the last retouch
  started from and why. A photo adjusted by hand always starts from its JPG.
- The warning shown when a photo leaves Sent or Published now says its RAW can
  be purged again as soon as the photo is set aside (it said 48 hours).
- French (Canada) labels for the two new fields.

## 18.0.15.1.0: global themes, and the author's own blocks

- An administrator makes **global** themes, offered to every author, who wears
  one as it is or uses **Make my own copy** to change it. Four come ready
  (Light notebook, Dark gallery, Magazine, Forest walk); an upgrade never
  rewrites them, and they are archived rather than deleted.
- **About**, **Links** and **Footer** leave the themes: they are the author's
  own (**My page blocks**) and show at the end of all their shared pages,
  whatever the theme. The upgrade moves to the author the blocks of their active
  default theme, else of an active theme a page wears; of the other themes, the
  about and the footer are written to the log and the links are dropped.
- French (Canada) labels for the new screens and the four themes' names.

## 18.0.15.0.0: page themes

- A theme sets a shared page's colours (a palette, or one's own with a warning
  when the text reads poorly), its fonts (Inter, Lexend, Montserrat and
  Newsreader, served by the module itself under the SIL Open Font License: see
  `THIRD-PARTY.md`), a background photo behind the title or the whole page, the
  size, spacing and corners of the rows, and the page's figures under the title.
  One's default theme is set in the preferences; a page can wear another.
- A text under a day, a month, a year or a place of a page (**Texts by group**).
- The map is on, and open on arrival, on a page made from this version; a page
  made before keeps what it had.
- On the host of the pages, `/bf_photos/static/fonts/` must be let through and
  the Content-Security-Policy must allow `font-src 'self'`.

## 18.0.14.0.0: my steps

- Each person can take out the steps they do not use: Kept, Ready to upload,
  Sent · in review, and Declined and withdrawn together. Their mosaic, Pipeline,
  list, form and **Move to…** hide them; **Keep**, **Mark as sent**, **Mark as
  published**, **Back** and the Pexels batch go past them. No photo moves, and
  nothing changes for anyone else. See *My steps*.
- French (Canada) labels for the new steps screens.

## 18.0.13.2.0: photos Nextcloud gives no preview of

- A photo above Nextcloud's preview limits (a 108 MP JPEG, a file over 50 MB)
  no longer stays broken on a shared page: Odoo reads it once, reduces it and
  keeps the copy, for the rows and for the viewer, without metadata. Only on
  Nextcloud's own refusal (a 404), never while Nextcloud is down; a JPEG only,
  checked before it is read, and a file that could not be reduced is not read
  again for six hours. See *Shared pages*.
- While Nextcloud is down, the viewer still shows a photo whose copy Odoo kept.

## 18.0.13.1.0: faster pages, and three looks

- Every photo of a shared page is served from its own reduced copy, kept by
  Odoo (WebP, no metadata, colours turned into sRGB), instead of asking
  Nextcloud for a preview at each visit. The browser keeps it a year under an
  address that carries its key; a shared cache, a week for a public page.
- Photos below the screen load as the visitor scrolls: each figure has its
  size before its image arrives. The map's library is fetched ahead, its pins
  reuse the rows' copies, and the map is drawn again on zoom only.
- Three looks to choose on the page's form: Mosaic, Travel journal (serif, a
  cover photo, captions on hover) and Gallery (dark, larger rows). The header
  says the dates the page covers and how many photos it has.
- A photo Nextcloud no longer finds is left off the page and shown in red on
  the form; only a 404 says so, never a Nextcloud in maintenance. A new
  "Refresh from Nextcloud" button reads every photo again and remakes the
  copies that changed.
- The cover photo is one of the page's own photos, checked on the server.

## 18.0.13.0.0: photos from another server, WebDAV or SFTP

- Two new kinds of storage: a folder of another server read over WebDAV
  (another Nextcloud most often) or over SFTP. The folder is only read; each
  new photo is read once for its SHA-1, a preview and its EXIF date and position.
- A photo kept from another server is copied by the service account into the
  household's Nextcloud, under `bf_photos.copy_root` (one folder per storage),
  checked against its SHA-1, then works like any other photo. A copy that
  fails says why on the photo and is tried again every 15 minutes.
- Only addresses on the public Internet are reached, checked again on the
  address the connection really reached; the SFTP server must present the key
  the person confirmed. Passwords and keys sit in masked fields, readable by
  system administrators only, and can be forgotten in one click.
- A storage's photos, and where they are on their server, are written by the
  storage's checks only; only its owner's photos, under its folder, are copied.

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
