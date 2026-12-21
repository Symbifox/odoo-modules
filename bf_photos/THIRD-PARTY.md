# Third-party works bundled with `bf_photos`

This module redistributes a JavaScript library and four fonts that are **not**
owned by Les services de consultation Blue Fox, Inc. Each is bundled under its
own licence, reproduced in full alongside the files themselves. The Business
Source License 1.1 that governs `bf_photos` does **not** apply to them, and
nothing in that licence grants or restricts any right in them.

## JavaScript library (`static/lib/leaflet/`)

Leaflet draws the map of the mosaic and the map of a shared page. It is self-hosted rather than loaded from a CDN, so no
visitor IP reaches a third party for the library itself and the version cannot
change under the module's feet. (The map's background tiles come from
tile.openstreetmap.org: see *Shared pages* in the README.)

| Library | Files | Version | Licence |
|---|---|---|---|
| Leaflet | `leaflet.js`, `leaflet.css` | 1.9.4 | BSD 2-Clause License — [`LICENSE`](static/lib/leaflet/LICENSE) |

Copyright notice, as stated by the upstream project:

- Copyright (c) 2010-2023, Volodymyr Agafonkin
- Copyright (c) 2010-2011, CloudMade

### Notes for redistributors

- The files are the upstream 1.9.4 release build, unchanged. Their SHA-256:
  - `leaflet.js` (147 552 bytes):
    `db49d009c841f5ca34a888c96511ae936fd9f5533e90d8b2c4d57596f4e5641a`
  - `leaflet.css` (14 806 bytes):
    `a7837102824184820dfa198d1ebcd109ff6d0ff9a2672a074b9a1b4d147d04c6`

  Pin them if you mirror this module, and re-check them after any upgrade.
- The library is **not** declared in the manifest's `assets`. It is loaded
  lazily the first time a map opens, so it never enters a bundle served to
  everyone.
- The BSD 2-Clause License permits redistribution, including inside a work under
  a different licence, provided the copyright notice, the list of conditions and
  the disclaimer travel with it — which is what the licence file beside the
  library is for.
- Upstream: <https://leafletjs.com>.

## Fonts (`static/fonts/`)

The themes of the shared pages (18.0.15.0.0) offer four fonts. They are served
by the module itself rather than by a font service, so no visitor IP reaches a
third party for them. Each file is the font's Latin subset, as a variable
`woff2` (weights 100 to 900; Newsreader 200 to 800, with an optical-size axis).

| Font | File | Licence |
|---|---|---|
| Inter | `Inter.woff2` | SIL Open Font License 1.1 — [`OFL.txt`](static/fonts/OFL.txt) |
| Lexend | `Lexend.woff2` | SIL Open Font License 1.1 — [`OFL.txt`](static/fonts/OFL.txt) |
| Montserrat | `Montserrat.woff2` | SIL Open Font License 1.1 — [`OFL.txt`](static/fonts/OFL.txt) |
| Newsreader | `Newsreader.woff2` | SIL Open Font License 1.1 — [`OFL.txt`](static/fonts/OFL.txt) |

Copyright notices, as embedded in the fonts themselves:

- Copyright 2016 The Inter Project Authors (https://github.com/rsms/inter)
- Copyright 2019 The Lexend Project Authors (https://github.com/googlefonts/lexend)
- Copyright 2011 The Montserrat Project Authors (https://github.com/JulietaUla/Montserrat)
- Copyright 2020 The Newsreader Project Authors (http://github.com/productiontype/Newsreader)

### Notes for redistributors

- The files are bundled as obtained, without change. The OFL permits bundling them with
  software under another licence, provided the copyright notice and the licence
  travel with them, and they are not sold by themselves.
- On the host of the shared pages, `/bf_photos/static/fonts/` must be let
  through and the Content-Security-Policy must allow `font-src 'self'`.
