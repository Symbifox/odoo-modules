# Metronome - Time Management

Routines that protect each person's calendar every night, a weekly reading of
how the week really went, a Pomodoro timer with an intention per session, and
shortened meetings.

## Why

Three of the time management systems that pay off most (time blocking, a day
without meetings, a protected first hour) rest on the same mechanism: a block
posted in the calendar ahead of time. Good intentions do not protect a
calendar; a block marked *Busy* does. The other systems (Eisenhower matrix,
1-3-5) are personal discipline and are left to the person.

## How it works

### Routines (*Metronome > My routines*)

- A routine belongs to one person and writes in their calendar only.
- Every night at its **posting time** (23:55 by default), it reads the calendar
  and posts a work block of `bf_calendar_block` for the next day:

  - **until my first meeting**: from the start time until the first meeting
    of the day, or until the latest end when there is none. A meeting is busy,
    not all day, not declined by the person, with at least one other attendee.
    No block when the meeting leaves less than the shortest block (15 minutes);
  - **the whole day**;
  - **until a fixed time**.

- The block is posted **over** what is already there: nothing is moved,
  declined or deleted, and a colleague can still invite the person.
- The **time zone** is chosen per routine: the person's, the organization's, or one
  chosen by name (for a person who keeps the hours of another place).
  An empty one falls back on the other, never on UTC while a zone is known.
- A routine starts with its **next** posting: created (or reactivated) in the
  middle of a day, it never blocks the day under way.
- Only a routine links a block to itself: nobody can tag a colleague's event
  as a routine block.
- A day is handled once. A block deleted on purpose is not posted again.
- A block leaves the calendar once over: the routine **archives** it (18.0.1.3.0),
  so a protected morning is gone from the calendar, the phones and the booking
  pages at noon. It is archived, not deleted, and the weekly reading still counts
  the hours it protected. A whole-day block is over at the end of its day, in the
  routine's time zone. A block the person archived themselves was given up: it
  stays as they left it, and protects nothing in the reading.
- Four **presets**: protected morning (Monday to Friday, 8:00 until the first
  meeting, 12:00 at the latest), no-meeting day (Wednesday, all day), daily
  focus (9:00 to 11:00), weekly review (Friday, 15:00 to 16:00).
- On each routine: the hours it protected this week, and how many of them
  stayed free of meetings.

### Team routine (*Metronome > Set up for a team*, administrators)

An administrator applies a preset to the members of a group. Each active
internal member receives **their own** routine, marked *Set up by*; they see
it, change it or archive it like any other. The administrator does not see
their routines afterwards. Applying again never recreates a routine someone
archived; deleting a team routine archives it, for the same reason. A new
routine starts with the next posting, never with the day under way.

### Pomodoro (🍅 in the top bar)

- Sessions live on the server: the countdown survives a reload and is the
  same in every tab and device. A session past its end is closed as done.
- Durations per person (*My preferences > Metronome*): 25, 5, 15 minutes, a
  long break every 4 sessions.
- Before a focus session, an optional **intention** ("What, precisely?").
  At the end, the notice asks "Done?".
- The menu shows today's count and this week's protected hours, and how many
  were kept free of meetings (computed when the menu opens).
- Each person can delete their own sessions and intentions.

### Warning to whoever invites

In the event form, a warning names the invitees who have a busy work block
over that time. The block's title is never shown. Nothing is blocked.

### Shortened meetings (*My preferences > Metronome*)

Off by default. When on, a meeting the person creates **from the calendar's
form** with someone else ends a little early: 25 minutes instead of 30, 40
instead of 45, 50 instead of 60, then 10 minutes less per half hour. Never
the person's own blocks, never an event created by a synchronization or an
import, never a change to an existing event.

### Weekly reading (*Metronome > My weeks*)

Computed only for people who turned on *Propose my hours* and *My indicators*
in Working Time (`bf_work_hours`), over the days those indicators cover:
hours, meetings and their share, outside working hours, windows of 2 hours or
more without meetings, protected and kept hours, emails sent (and outside the
schedule), Pomodoros completed and interrupted, intentions met, and the
change from the week before. Withdrawing the consent destroys the weeks.
The last complete week also shows on the overview of *Working Time*, with a
*Weekly reading* menu there (18.0.1.2.0).

### Privacy

Routines, sessions (and their intentions) and weekly readings are visible to
their owner only, administrators included (global record rules).

## With Email Management

`bf_metronome_dnd` (installed automatically) silences on-screen notices
during a focus Pomodoro and, if the person wants it, their Focus blocks.

## Not yet

- Suggesting a routine when the reading shows a pattern (no 2-hour window
  for three weeks).
- Symbifox Mobile.

## Requirements

- Odoo 18.0 Community, `calendar`.
- `bf_calendar_block` 18.0.1.1.0 or later (the typed work blocks the routines post).
- `bf_work_hours` 18.0.1.2.0 or later (the days and the consent the weekly reading is built on, and the overview it shows on).

## Languages

The source is English; a French (`fr_CA`) translation ships in `i18n/`.

## Version History

| Version | Date | Changes |
|---------|------|---------|
| 18.0.1.3.0 | 2026-12-24 | A block is archived once over (not deleted); the weekly reading still counts it |
| 18.0.1.2.0 | 2026-12-20 | The weekly reading on the overview of Working Time, and a *Weekly reading* menu there |
| 18.0.1.1.0 | 2026-12-08 | A routine can keep the hours of a time zone chosen by name; a change of the routine no longer posts a block that has already begun |
| 18.0.1.0.1 | 2026-12-02 | Pomodoro: a new day starts with focus, even after a focus session the day before |
| 18.0.1.0.0 | 2026-12-02 | First version: routines and presets, team routine, weekly reading, Pomodoro with intentions, warning to whoever invites during a protected slot, shortened meetings |

## License

LGPL-3.0
