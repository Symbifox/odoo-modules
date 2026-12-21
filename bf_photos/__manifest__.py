{
    "name": "Photos",
    "version": "18.0.15.1.0",
    "category": "Productivity",
    "summary": "The household photo library in Nextcloud (Memories), and the register of photos shared with Pexels, Unsplash, Flickr and Wikimedia Commons",
    "description": """
The photos of a Symbifox Personal household live in its Nextcloud (Memories), never
in Odoo: a photo library would turn a 0.4 GB household database into hundreds of GB.

* A "Photos" app in the home screen opens Memories in a new tab (Nextcloud refuses
  to be shown inside another site's frame).
* With single sign-on between Odoo and Nextcloud (OpenID Connect), the person is
  signed in to Nextcloud by their Symbifox session: no second password.
* Contributions: a register of the photos sent to Pexels, Unsplash, Flickr or
  Wikimedia Commons (file, platform, date, public page, alt text, keywords),
  linked to the file in Nextcloud, never copied. A batch imports with its alt
  text CSV. The RAW of a photo that went to a platform is kept by the RAW sort.
* To consider: the candidates of the next batch as a mosaic like Memories
  (justified rows by day, size slider, date scroller), kept or set aside one by
  one or by selection, with keyboard shortcuts, stars, colour labels, burst
  stacks, before / after, comparison of 2 to 4 photos, a daily share kept, and a
  crop drawn on the original and rendered by the optional retouch service.
* Storages (Configuration › Storages): the folders new photos are proposed from, each
  checked at its own frequency (a folder of one's own Nextcloud, read with one's connection
  through ``bf_nextcloud_browser``; a folder of another server, another Nextcloud over WebDAV
  or an SFTP server, read only; or a folder a server script reads). A photo is known by
  its file id, then by the SHA-1 of its content: two photos of the same name are two photos,
  the same photo twice is one. A photo kept from another server is copied into the
  household's Nextcloud. SFTP needs the Python package paramiko on the server (optional:
  the module installs and runs without it, SFTP storages are then refused).
* Photos: one mosaic for every status, a tab each with its count, ordered by date, Published
  first, the pipeline's order, stars or storage; a search; the next photos read as one
  scrolls. Mosaic, Pipeline, List and Map switch from one to another on the same photos.
* Pipeline: the same entries as a board, one column per status. A photo the
  platform accepted is marked Published by hand, with its page there.
* A photo moves from any status to any other by hand (drag on the Pipeline, the
  form's status bar, "Move to…"); a move that would expose its RAW to the purge or
  redo its retouch is asked first. One viewer, with all its tools, opens from every
  screen; retouching a photo keeps it.
* My steps: each person takes out the steps they do not use (Kept, Ready to upload,
  Sent, Declined and withdrawn); their screens hide them and Keep, Mark as sent and
  Back go past them. No photo moves.
* Download: the retouched file, else the original, metadata kept; several photos
  come as one .zip, streamed from Nextcloud with its exact length, by parts of at
  most 300 MiB.
* Map: photos with a position on an OpenStreetMap map (Leaflet 1.9.4, BSD-2-Clause,
  bundled and loaded on demand). A new shared page shows its map, open on arrival, with
  positions rounded to about 1 km; its author turns either off.
* Shared pages: a page of photos (private link, or public once the household's
  privacy assessment is done) served on its own host. Its images are reduced
  copies kept by Odoo, made from Nextcloud's previews (or, for a photo Nextcloud
  gives no preview of, from the photo itself) and written again without their
  metadata; no share link exposes the original. A page can link to each photo's page on a
  platform and to the RAW kept for it, and can follow its author's published
  photos on a platform by itself. Photos selected in the mosaic are put on a new
  or existing page in one step; a page groups them by day, month, year or place,
  as its author sets it and as a visitor chooses.
* Page themes: colours (a palette or one's own, with a warning when the text reads
  poorly), fonts served by the module itself (Inter, Lexend, Montserrat, Newsreader:
  SIL Open Font License, static/fonts/OFL.txt), a photo behind the title or the whole
  page, the size and spacing of the rows, and the page's figures. One's own themes,
  or global ones made by an administrator (four come ready: Light notebook, Dark
  gallery, Magazine, Forest walk), worn as they are or copied. One's default theme is
  set in the preferences; a page can wear another. The author's own blocks, on all of
  their pages: about and links, a footer; and a text under a day, a month, a year or
  a place.
* The address comes from the system parameter ``bf_photos.nextcloud_url``, set when
  the household Nextcloud is put in service. Without it, the tile says the library
  is not open yet.

Labels are written in English; French (Canada) comes from ``i18n/fr_CA.po``.
    """,
    "author": "Les services de consultation Blue Fox, Inc.",
    "website": "https://symbifox.com",
    "license": "Other proprietary",
    "depends": ["base", "web"],
    "data": [
        "security/bf_photos_security.xml",
        "security/ir.model.access.csv",
        "data/bf_photo_storage_cron.xml",
        "data/bf_photo_copy_cron.xml",
        "views/bf_photos_views.xml",
        "views/bf_photo_storage_views.xml",
        "views/bf_photo_contribution_views.xml",
        "views/bf_photo_page_views.xml",
        "views/bf_photo_page_theme_views.xml",
        "data/bf_photo_page_theme_data.xml",
        "views/bf_photo_page_templates.xml",
        "views/res_users_views.xml",
    ],
    "assets": {
        "web.assets_backend": [
            "bf_photos/static/src/photo_adjust.js",
            "bf_photos/static/src/photo_actions.js",
            "bf_photos/static/src/photo_actions.xml",
            "bf_photos/static/src/view_switcher.js",
            "bf_photos/static/src/view_switcher.xml",
            "bf_photos/static/src/photo_views.js",
            "bf_photos/static/src/mosaic/mosaic.js",
            "bf_photos/static/src/mosaic/mosaic.xml",
            "bf_photos/static/src/mosaic/mosaic.scss",
        ],
    },
    "installable": True,
    "application": True,
    "auto_install": False,
}
