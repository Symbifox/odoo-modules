# File Viewer - More Audio and Video Formats

Odoo 18's file viewer plays only four media types: MP3, MP4, WebM and MKV.
Any other audio file attached to a chatter message, or stored in Documents,
opens as a download even when the browser can play it.

This module widens that list. It adds OGG (Vorbis and Opus), FLAC, WAV, M4A
and AAC, under every MIME name browsers and Python give them. Playback is the
browser's own, in the same player Odoo already uses for MP3.

What it does not do:

* It does not convert anything. A format the browser cannot decode still
  fails to play (Safari, for instance, plays neither Ogg Vorbis nor FLAC on
  older versions).
* It adds no playlist and no library. It only lets a single file play where
  Odoo already shows it.
