# Waiting Room: Survey (`bf_waiting_room_survey`)

A media item of type *Game* points at a survey of the Surveys app. Between two
videos, the waiting room screen plays a few of its questions: the question, a
countdown, then the right answer and its explanation. The next time the game
comes round, it picks up where it left off.

The waiting room itself (`bf_waiting_room`) knows no source of questions: it
exposes a `_jeu_public()` hook, and this bridge fills it from a survey. The
room does not depend on Surveys; this module does, and installs itself when
both are present.

## What a survey gives the game

* Only a **scored** survey marked **Playable in the waiting room** (Options tab;
  the box does not show on a survey without scoring) can be chosen, and only if
  it is not a certification, not limited to some users (*Restricted to*) and
  not set up for a live session. These guards hold **after** the
  link too: a survey restricted or unmarked later goes silent on the screen,
  because a screen is public and would otherwise display its correct answers.
* A choice question with at least one answer marked *Correct* becomes a
  **quiz**. If its only two choices are True and False, it is a **true or
  false**.
* A question that carries **hints** (the question's *Waiting room* tab, one
  hint per line) becomes a **riddle**: the hints appear one by one, then the
  answer.
* The question's **description**, as plain text, is the explanation shown at
  the reveal.
* A question with no correct answer (an opinion poll), an open question, a
  matrix or a section does not play on the screen alone: with nobody answering,
  there would be nothing to reveal. Opinion questions placed in a playable
  survey play when the room answers from its tickets (below).

Questions are shown in the room's language. The screen receives at most 60
questions at a time; a longer survey rotates through windows of 60, one per
hour, on the room's clock, so a person waiting does not see a question come
back and the whole bank goes by in a few hours. Question, choices and
explanation are capped in length so they fit the lower zone of a TV screen.

## The bundled bank

The module ships a survey, *Waiting room games*: 250 general-knowledge
questions (geography, science, nature, language, everyday life) in French and
English, already marked playable: 120 quizzes, 75 true or false, 35 riddles and
20 opinions. Facts were checked before release; no question quotes a protected
work. The bank is `noupdate`: a room that corrected or removed a question keeps
its change across upgrades. It is active, and is archived like any survey.

## Answering from the ticket (18.0.1.2.0)

A game whose **Answer from the ticket** box is ticked (it is by default) also
plays on the phone, in rooms that offer self check-in: the ticket page shows
the question while it is on the screen, one button per choice, then the verdict
and the day's score.

* The survey's **opinion questions** (no correct answer) then play too, spread
  through the game. At the reveal, the screen shows the split of votes **from
  three votes up**; below that, a plain thank-you, because with one or two votes
  the room could tell who answered what.
* At the end of a pass, the screen shows a **leaderboard** of the tickets still
  in the room. In ticket mode only: a free-form label can be a name.
* The phone receives the right answer only once the time is up, and its score
  counts closed rounds only (18.0.1.2.1), so it cannot give the verdict away
  early; the leaderboard does the same. The server owns the clock: the screen
  opens a round on the server and reveals only after the server has closed it,
  and the phone counts down from the moment it sent its request, so nobody
  answers after seeing the answer.
* A ticket answers each question once a day, only while it is still waiting
  (or has just been called), and only in its own room. Two screens in the same
  room share the same round; they do not open two.

### What happens to the answers

The day's answers stay linked to the ticket, for the score and the
leaderboard. From the next day on, they become **anonymous responses** of the
survey (visible in Surveys), **one per answer**, created in a batch in a
shuffled order, and the link to the ticket is erased. One response per answer
matters: a response grouping a ticket's answers would date the visit by the set
of questions it saw. An opinion that received **fewer than three votes** in the
day is not kept at all, for the same reason as on the screen.

A daily scheduled action does this folding. It also runs when a round opens,
so a database whose scheduled actions are off still folds the previous day.

## What the module does not do

* No one answers on the screen: only from their own ticket.
* It sends the screen only the text of questions, choices, hints and
  explanations, plus two aggregates (the vote split from three votes, and the
  leaderboard of ticket labels). No one's individual answer, no participant,
  no image. The screen state does carry the right answers of its current
  window, ahead of the reveal: the screen link is a staff secret, as it already
  is for the queue (see the room's README).
* A survey linked to a room media item, even archived, cannot be deleted:
  remove the media item first, or archive the survey, which silences the game.
* It sends no e-mail and makes no outgoing request.

## Public routes

| Route | Who calls it | What it does |
|---|---|---|
| `POST /attente/<screen token>/jeu/ouvrir` | the room screen | opens (or rejoins) the round of the question it is showing; returns the server's remaining time |
| `GET /attente/<screen token>/jeu/resultat/<round>` | the room screen | `{}` while the round is open; then the vote split or a thank-you |
| `GET /attente/<screen token>/jeu/palmares` | the room screen | the leaderboard of ticket labels present today |
| `GET /attente/billet/<ticket token>/jeu` | the ticket page | the current round, the verdict once closed, the day's score |
| `POST /attente/billet/<ticket token>/jeu/repondre` | the ticket page | records one answer; `409` if the question was already answered today |

Bodies are JSON only, capped at 2 KB; a body that does not announce its size
(chunked) is refused before it is read. Everything is reached through the room's
or the ticket's own token; a round of another room answers as if it did not
exist.

## Requirements

* Odoo 18.0
* `bf_waiting_room` 18.0.1.5.0 or later (in this repository) and `survey`

## Languages

The interface and the bank are written in French (fr_CA); `i18n/en_CA.po`
carries the English translation of both, questions included. The screen and the
ticket page follow the room's language.

## Licence

Business Source License 1.1 (`LICENSE`). Change Date: on 2028-12-18 this
version converts to LGPL-3.0-or-later.
