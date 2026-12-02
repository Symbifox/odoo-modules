# Metronome - Do Not Disturb

Bridge between Metronome (`bf_metronome`) and Email Management
(`bf_email_management`), installed automatically when both are.

## How it works

The *Do not disturb* mode of Email Management gets a fourth way in,
**concentration**, computed like the others (nothing is written in the
person's manual switch):

- during a **focus Pomodoro** (on by default; *My preferences > Metronome*);
- during the person's timed **Focus blocks** (not all-day ones: a no-meeting day
  would hold every reminder of the day), if they choose it, until 15 minutes
  before the block's end so the reminder of the meeting that follows comes
  through. A reminder set earlier is held and named in the end summary.

It ranks after the manual switch, the meetings and the quiet hours. *Disturb
me anyway* still wins, and turning the mode off during focus gives an hour of
it. Nothing happens unless *Do not disturb* is turned on for the organization.

## Requirements

- `bf_metronome` 18.0.1.0.0 or later.
- `bf_email_management` 18.0.11.77.5 or later, which owns the *Do not disturb*
  mode. Note that `bf_email_management` is published under the Business Source
  License 1.1, while this bridge is LGPL-3.0: the bridge does not load without it.

## Languages

The source is English; a French (`fr_CA`) translation ships in `i18n/`.

## Version History

| Version | Date | Changes |
|---------|------|---------|
| 18.0.1.0.0 | 2026-12-02 | First version: focus as a fourth way into *Do not disturb* |

## License

LGPL-3.0
