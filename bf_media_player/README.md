# Media Player

A small player in Odoo's top bar. Send an audio file to it, keep working, and
the sound goes on while you move from one screen to the next.

## What it does

* **Listen in the background.** Odoo's file viewer gets a *Listen in the
  background* button on every file it can play (MP3, and with
  `bf_file_viewer_formats` also OGG, Opus, FLAC, WAV, M4A and AAC). The viewer
  closes, the file joins the queue and plays.
* **A queue.** Play/pause, previous, next, a position bar, volume, and the
  list of queued files: click one to play it, remove it, or clear the queue.
  The next file starts when one ends. A file the browser cannot play is marked
  in red and skipped.
* **It keeps playing while you navigate.** Odoo changes screens without
  reloading the page, and the player lives outside the screens.
* **It survives a reload.** After a reload (F5) the queue and the position are
  still there. Nothing plays by itself: browsers refuse sound without a click,
  so the menu shows *Press play to resume where you left off*.
* **One tab at a time.** Starting a file in one tab pauses the others, even a
  tab that was just starting its next track.
* **Media keys.** The keyboard's play/pause, next and previous keys, and the
  operating system's media controls, drive the queue.

The icon only appears once something is queued. With `bf_systray_prefs`, each
person can hide it.

## What it does not do

* It provides no music and no catalogue. It plays files that the person can
  already open in Odoo, with that person's own access rights.
* It only plays addresses of the same Odoo instance, under known routes
  (`/web/content/`, plus the routes added by companion modules, such as a
  Nextcloud bridge). An address elsewhere is refused, so the
  browser never contacts a third party behind the person's back.
* The queue lives in the browser tab (`sessionStorage`): it is gone when the
  tab is closed, and it is not shared between devices. When another person
  signs in the same tab, the previous person's queue is erased. The one
  exception is a podcast episode: where you stopped is kept on the server (see
  *Internal podcasts*).
* It does not convert anything: a format the browser cannot decode does not
  play.

## Track references

Each track in the queue carries a *reference*: where it comes from, not the
address it plays from. A track address may belong to one person (a signed
Jellyfin address, an attachment link with an access token), so it is never
handed to someone else. A reference is: an attachment (`{"source": "piece",
"id": 42}`), a podcast episode (`{"source": "episode", "id": 7}`), or a source
added by a companion module (Nextcloud, Jellyfin).

`/bf_media_player/resoudre` turns references back into playable tracks for
the person who asks, under their own rights (employees only, at most 200 at
a time). What that person cannot open comes back empty, in its place. Sharing
features build on this.

## Playing music at work

Listening with headphones at one's own desk is private listening. Playing
music through speakers in a shared workplace may require licences from music
rights organizations (in Canada, SOCAN and Ré:Sonne);
`bf_music_licensing` tracks those.

## Listening lists and team radios

* **Save as a list** in the player keeps the queue as a list of your own. A list
  can be shared with people, groups, or the whole company.
* A list holds track *references*, never addresses. **Listen** puts the tracks
  each person can open at the end of their queue and plays the first; the
  others are skipped, and their title is never shown to them (“Not available to
  you”).
* Only the owner adds, reorders and removes tracks, and edits the sharing. An
  owner can only add a track they can play themselves.
* A **team radio** is a list where everyone who has access proposes the track
  they are playing (a few at a time, set per radio) and likes the others. The
  most liked play first, then the oldest. The owner presses **Next track** once
  the top one has played. Everyone listens on their own device: there is no
  synchronisation to the second.

## Internal podcasts

* Under **Listening › Podcasts**, a person starts a podcast for the whole
  company, for groups or for named people, and uploads episodes (an audio or
  video file each). Only its host adds or edits episodes.
* **Listen to what's new** queues the episodes you have not finished, oldest
  first. Each episode also has its own **Listen** button. An episode is played
  through its reference, under the listener's rights: someone outside the
  podcast's audience cannot open the file.
* **Where you stopped is kept on the server**, so you resume on another
  device. The player saves the position on pause, every 15 seconds while
  playing, and when you move to another track; an episode heard to its last
  15 seconds is *Finished* and stays so.

### Listening data and privacy (Quebec Law 25)

A listening position is personal information. The module therefore:

* keeps it for that person only: a global record rule reserves positions to
  the person they belong to, administrators included. **My listening
  progress** lists them; **Erase my progress** on a podcast erases them;
* follows nobody by default. A host sees who *finished* each episode only if
  the podcast declares it (**Follow who finished each episode**) AND the person
  agreed, on the podcast, with **I agree**. Withdrawing consent removes the
  person from the host's view at once; turning the declaration off deletes
  every consent, and following again needs a new agreement. The host never sees
  where anyone stopped, only who finished.

With the noticeboard bridge (a separate module), each new episode is announced on the
noticeboard as a Music post, for the podcast's audience (the whole company or
its groups). A podcast shared with named people only announces nothing, and
the announcement can be turned off per podcast.
