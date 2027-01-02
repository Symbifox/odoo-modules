# Third-party works bundled with `bf_celebrations`

This module redistributes works that are **not** owned by Les services de consultation Blue Fox, Inc. They are
bundled under their own licences, which are reproduced in full alongside the
files themselves. The licence that governs `bf_celebrations` itself does **not**
apply to them, and nothing in that licence grants or restricts any right in them.

## Typefaces (`static/fonts/`)

One Google Font is self-hosted so that handwritten signatures render
identically on the public signing page, the delivered card and the PDF
keepsake, without any request to a third-party font service.

| Typeface | Used for | Files | Licence |
|---|---|---|---|
| Caveat | Handwritten signatures and messages | `Caveat.woff2` (web), `Caveat-Regular.ttf` (PDF) | SIL Open Font License 1.1 — [`Caveat.OFL.txt`](static/fonts/Caveat.OFL.txt) |

Copyright notice, as stated by the upstream project:

- Copyright 2014 The Caveat Project Authors (https://github.com/googlefonts/caveat)

### Notes for redistributors

- The SIL Open Font License 1.1 permits bundling and redistribution, including
  with commercial software, provided the licence and copyright notice travel
  with the font files. Both are present in `static/fonts/`.
- The font must not be sold on its own, per OFL clause 2. Bundling it inside
  this module is not a sale of the font.

## Python dependencies

`bf_celebrations` uses `qrcode` and `Pillow` (`PIL`) at runtime. They are
**not** redistributed with this module; they are installed separately and remain
under their own licences.
