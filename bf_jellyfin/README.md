# Jellyfin Server

Connects Odoo to the organization's own Jellyfin media server. This module is
a base: it holds the server record and the relay, and other modules use them.

* a waiting-room screen can play Jellyfin images, videos and tracks;
* an employees' bridge can browse the music library and play it in the
  background.

Those bridges are separate modules, not published here yet.

## The key never leaves the server

The API key, and the server's internal address, are readable by
administrators only. It is sent to Jellyfin in a
header, never in an address (an address ends up in the logs of Jellyfin and of
every proxy in between). Browsers only receive addresses of Odoo, and Odoo
relays the content. Error texts never quote the key or the server's internal
address. A server reached over `http://` gets a warning: the key then travels
in clear text.

## The relay stays bounded

Each relayed response carries at most 4 MiB of video or 1 MiB of audio (4 MiB
of a track is minutes of listening, during which the browser stops reading),
always: a request without a byte
range, with several ranges or with a long suffix range is bounded too, and the
relay cuts the stream at that length even if Jellyfin sends more. The browser
asks for the rest by byte ranges, as it does for any audio or video. A
listener therefore never holds an Odoo worker for the whole length of a track.
Images are capped at 16 MiB. A request beyond the end of the file gets a
`416`, not an error that would skip the track. Compressed answers, redirects,
errors and
unexpected content types are refused, and Jellyfin's own headers (cookies,
server name) are not passed on.

## Checking that an item belongs to a library

Jellyfin ignores the library when it is asked for an item by identifier
(`/Items?ids=…&ParentId=…` returns the item wherever it lives; measured on
the test bench). Companion modules that bound a use to one library therefore
compare the item's file path with the library's folders
(`/Library/VirtualFolders`), folder by folder: `/music-private` is not under
`/music`, and neither is `/music/../users`.

## Setting it up

1. In Jellyfin, *Dashboard > API Keys*: create a key reserved for Symbifox, so
   it can be revoked on its own.
2. In Odoo, *Settings > Jellyfin Servers*: the server address and the key,
   then *Test the connection*.

A server record belongs to one company: two companies that share a Jellyfin
server each get their own record.

## What it does not do

* It transcodes nothing: files play as stored in Jellyfin.
* It supplies no content. What plays belongs to the organization; sound played
  in a workplace in Canada may be subject to SOCAN and Re:Sound tariffs.
* It does not connect to Plex: Plex's licence is personal and non-commercial.
