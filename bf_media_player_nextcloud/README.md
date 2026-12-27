# Media Player - Nextcloud Files

Adds a *Listen in the background* button (headphones) to every audio or video
file in the Nextcloud panel of `bf_nextcloud_browser`. The file joins the
queue of `bf_media_player` and plays while you keep working.

The player reads the file through the panel's own preview route, under the
person's own Nextcloud connection: nobody hears a file they could not open.
Seeking works because `bf_nextcloud_browser` (18.0.4.4.6 and later) relays
the file in byte ranges.

The button appears for `.mp3`, `.ogg`, `.oga`, `.opus`, `.flac`, `.wav`,
`.m4a`, `.aac`, `.mp4` and `.webm` files: formats that the panel previews
inline, and therefore relays in byte ranges.

Installed automatically when both `bf_media_player` and `bf_nextcloud_browser`
are installed.
