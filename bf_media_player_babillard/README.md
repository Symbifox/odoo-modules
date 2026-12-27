# Media Player - Noticeboard

Share a track on the organisation's noticeboard.

* A new post type, **Music**, carries a track: a **Listen** button on the post
  and on its card in the feed puts the track in the reader's queue and plays it.
* Noticeboard editors get a **Post on the noticeboard** button next to each
  track of their queue: it opens a Music post already filled in.
* The post holds the track's *reference* (see `bf_media_player`), never the
  address it plays from. Each reader resolves it under their own rights: a
  post addressed to everyone may name a track that some people cannot open,
  and the card tells them so instead of playing.
* An editor can only post a track they can play themselves; the server checks
  it when the post is saved.
* **New podcast episodes** are announced as Music posts, for the podcast's
  audience (the whole company, or its groups). A podcast shared with named
  people only announces nothing, and **Announce new episodes on the
  noticeboard** turns it off per podcast. Posting stays the editors' right:
  the post is published only when the podcast's host is a noticeboard
  editor; otherwise it waits as a draft for the editors to publish it.
  Restricting a podcast later moves its existing posts to the new audience
  (a podcast kept to named people sends them back to draft).

Installed automatically when both `bf_media_player` and `bf_babillard` are.

Playing music through speakers in a shared workplace may require licences
(in Canada, SOCAN and Ré:Sonne): see `bf_music_licensing`.
