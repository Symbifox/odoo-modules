# Media Player - Jellyfin Library

Adds a *Music* menu where employees browse the organization's Jellyfin music
library: the latest albums, a search over albums, artists and tracks, and each
album's tracks in disc order. *Play* starts a track in the player of
`bf_media_player`, *Add to the queue* keeps it for later, and *Play the album*
queues a whole album. The music goes on while people keep working.

## Who can listen

* An administrator opens a server to employees (*Settings > Jellyfin Servers*,
  *Open to employees*). Nothing is open by default.
* Only internal users of the server's company can listen. Portal users cannot,
  even with an address copied from someone else.
* *Music library* limits what employees can find to one Jellyfin library. It
  is strongly recommended: the API key reads the whole server, including the
  videos of a waiting room and each Jellyfin user's own libraries.

## The addresses are signed

Every address of a track, an album or a cover is signed for the person, the
server and the library. A guessed or copied identifier plays nothing. Changing
the library, closing the server to employees, or changing its address, key or
company revokes every address already given, even if the change is undone
afterwards. Tracks are relayed
by `bf_jellyfin` in bounded byte ranges: seeking works, and the API key never
reaches the browser.

## What it does not do

* It does not show Jellyfin playlists: Jellyfin keeps them per Jellyfin user,
  and the API key has no user.
* It plays audio only, without transcoding: a format the browser cannot
  decode does not play.
* It supplies no music. Listening with headphones is private; playing music
  through speakers in a shared workplace may require SOCAN and Re:Sound
  licences (`bf_music_licensing` tracks them).
