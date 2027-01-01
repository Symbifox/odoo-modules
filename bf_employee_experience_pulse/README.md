# Employee Experience: Pulse (`bf_employee_experience_pulse`)

An anonymous mood survey that cannot tell who answered what — because of how it
is built, not because of a setting.

## The problem

The retention indicators in `bf_employee_experience` are all computed after the
fact. A turnover rate counts departures once they have happened, and it measures
best when the damage is done.

This module adds the half that moves *before*: what people are living through
while they are still here.

## Why it does not use Odoo's Survey module

The word "anonymous" appears exactly **once** in the whole of Odoo 18's `survey`
module, and it is a display label in the live-session leaderboard:

```
survey/views/survey_templates_user_input_session.xml:222:  <span t-else="">Anonymous</span>
```

There is nothing to tick. And the native module does worse than offer nothing:

```python
# survey/models/survey_survey.py, _create_answer()
if user and not user._is_public():
    answer_vals['partner_id'] = user.partner_id.id
    answer_vals['email'] = user.email
    answer_vals['nickname'] = user.name
```

Its public controller passes the session straight in. A survey configured as
"anyone with the link, no login required" therefore **still records the name** as
soon as the person clicking has an Odoo session open — and an employee has one
open all day. The access setting protects visitors, not staff.

A test in this module (`test_contre_exemple_le_sondage_natif_nomme_le_repondant`)
checks that this is still Odoo's behaviour. If it ever goes green, Odoo has fixed
it and the case for this module is worth reopening.

## How this one works

### Two registers, and nothing between them

| Model | Knows | Does not know |
|---|---|---|
| `bf.ex.pulse.invitation` | who must answer, who has answered | what, or when |
| `bf.ex.pulse.answer` | what | who, or when |

No column of the answer register leads to a person. A test checks this by walking
the **declared fields**, not by re-reading the file, so a field added later by a
bridge falls into the same net.

### No automatic columns

The three collection models carry `_log_access = False`, which removes
`create_uid`, `create_date`, `write_uid` and `write_date`. Without that, the
"has answered" flag would carry a microsecond timestamp and the two registers
would join on time. A test reads `information_schema.columns`: a field removed
from Python can survive as a SQL column.

### Batched, shuffled hand-off

An answer written straight into the final register would be anonymous by its
columns and talkative by its `id` — identifiers climb in insertion order. Anyone
watching the invitation register twice learns who answered between the two
readings, and the answers that arrived in that window are theirs.

Answers therefore wait in a holding area, and a scheduled pass moves them across
**in a batch and in random order**, discarding the token. Nothing moves while the
batch holds fewer respondents than the written-comment threshold.

### Thresholds that actually hold

The holding area and the answer register appear in **no access-control line at
all**, so they are reachable only in `sudo`. The single door is the aggregate,
and the aggregate is what applies the thresholds.

That is the difference between a threshold and a display filter: opening the
register to HR would make the thresholds decorative, and a two-person team's
comments would be readable straight from the database.

| Threshold | Default | Why |
|---|---:|---|
| Numeric score | 5 respondents | Stricter than the market's three, and it cannot be lowered: below five, a department can be de-anonymised by subtraction. |
| Written comments | 5 respondents, can be set higher | A verbatim is recognisable by its voice; a number is not. |

Below the threshold the screen says "not enough answers". Never zero, never an
approximation.

The raw score and eNPS of each line are readable only by technical
administrators: HR users read, search, sort and group on the *published*
values, which equal the raw value above the threshold and zero below it. The
same goes for the invitation token, which is as good as a proxy vote: HR can
send the invitations and see who has answered, but cannot read the token.

### A rolling window

Scores aggregate the waves of the last 90 days by default. That is what lets a
team of six clear the threshold over a quarter instead of never over a week.

⚠️ A score belongs to the **window**, not to the wave: two waves opened on the
same day share their figures, and the aggregate is keyed accordingly.

## Continuous campaigns (18.0.1.3.0)

A campaign in **Continuous** mode stays open and invites the people concerned by
each event, through one entry point that bridges call (`_bf_pulse_invite`). The
first bridge is `bf_employee_experience_pulse_meeting` (meeting feedback).

* **One invitation per person and per event.** The old "one per person and per
  wave" uniqueness still holds for waves.
* **Closed periods, published once.** Monthly or quarterly, after a grace
  period, and nothing is recomputed between two publications: a score redone
  after every event would be readable by difference.
* **People, not lines.** In continuous mode a person answers the same question
  once per event, so respondents are counted as distinct people on the
  invitation register. When a bridge asks for it (`once_per_key`), a person
  answers at most once per segment and per period: a score is an average of
  lines, and someone present at every meeting of an organizer would otherwise
  weigh that many times, with the organizer able to attribute the result.
* **Hiding by complement.** Bridges declare nested segments (`_segment_parent`).
  A segment is also hidden when publishing it would leave fewer than five
  people readable by subtraction, comments included.
* **A cap against fatigue.** At most N invitations per person and per week,
  across the company's continuous campaigns, plus sampling.
* **Single-choice questions.** Each choice carries a value on the 0 to 10
  scale; the published score adds the distribution and the share of a
  "signal" choice.
* **Reading per segment.** A segment can belong to someone (an organizer). The
  campaign setting says whether their manager and HR read it too, and once the
  campaign is open that setting can only be tightened: people answered under a
  promise. Every employee reads the scores of their own segments; the
  **Scores** menu stays with HR, and wave scores, which have no owner, read as
  before.
* **An open continuous campaign keeps its calendar.** Questions, mode, period,
  opening date, `published_until`, company, source and thresholds are frozen
  once it opens, and it opens and closes through its buttons only. Switching
  from monthly to quarterly, or clearing `published_until`, would republish a
  period already read. Only the publication, as superuser, moves
  `published_until` forward. A late answer never leaves the buffer once its
  period is published.
* **The continuous invitation register is closed to HR** (global rule): it
  showed who had answered how many invitations, which bounded a person's answer
  in the company-wide distribution. The campaign counters stay readable.
* **The personal link is readable by the invited person only.** The invitation
  email, waves included, is created as superuser, signed by the company and
  attached to no record. Before, the person sending a meeting report and HR
  could read it while it waited in the queue, and answer in someone's place.
* **Nobody follows a score.** `mail.followers` is readable by every employee: a
  follower set by a review activity named the series that had crossed the
  threshold. Follow-up activities sit on the score, which only its readers see.
* ⚠️ **Known limit.** With "the owner and their manager", the manager is the one
  on the employee record when the period is published. Someone who can edit
  employee records (HR) could set themselves as manager just before and read
  that period. The record's history shows it; nothing blocks it.

## Closing the loop: commitments (18.0.1.3.0)

Following up a detractor, in `bf_cx`, is done person by person. The pulse does
not know who answered what, so its loop closes collectively.

* **A commitment answers a published score.** From a score above the threshold,
  HR records what was heard, what will be done, a responsible person and a due
  date (**Pulse > Commitments**). Below the threshold it is refused: the text
  would spell out what the threshold withholds.
* **The next wave recalls it.** The answer page first shows, under "Since the
  last pulse", the commitments of the previous closed wave and their status.
  Company-wide ones only: a team commitment would tell everyone where the
  problem was heard.
* **A commitment survives recomputation.** The scoring job deletes and recreates
  wave scores; a commitment carries the score's identity (window, metric,
  segment), not a link to the row.
* **"The whole company" is asked of the pulse** (`_company_wide_keys`). A wave
  never writes an empty segment key: in company mode every answer carries
  `company-<id>`, and in department mode that same key only covers the people
  without a department, so it is not shown to everyone.

## What the module assumes

It knows who has *not* answered, and follow-ups target those people. Without
that, a reminder pesters the ones who already played along. What it does not
know, and cannot know, is what any individual answered.

The wave invitation register is readable by HR in read-only: nobody can flip the
"has answered" flag by hand. The continuous register is not readable by HR at
all (see Continuous campaigns).

## What ships

Ten metrics, twenty questions, one of them on the eNPS scale. The data is
`noupdate="1"`, so a customer who renames a metric does not have it overwritten
on the next upgrade.

Relationship with the manager, relationship with peers, feedback, recognition,
growth, alignment, workload and wellbeing, autonomy, satisfaction, pride and
recommendation.

The "workload and wellbeing" metric is the one that touches psychosocial risk.
⚠️ Note for Québec deployments: the *Règlement sur les mécanismes de prévention
et de participation en établissement* does **not** require a survey. It requires
that psychosocial risks be identified and analysed. A recurring anonymous pulse
documents part of that, with a dated trail. Do not sell it as more than that.

## Branding

The invitation email and the public page read their colours from the company
record rather than from hard-coded values, so a tenant that changes its brand
changes its pages without a code edit.

Since 18.0.1.3.3 the invitation is a body only. The header, logo, font and
footer come from the company's email layout (`bluefox_branding.bf_mail_layout`
when it is installed, Odoo's light notification layout otherwise), the same as
the company's other emails. The pulse used to draw its own shell, which followed
neither the company's footer nor its house layout.

⚠️ The raw accent colour never carries text. White on a typical accent blue
renders at **2.62:1**, well under the 4.5 that WCAG AA requires, so anything
bearing text uses a darkened variant computed at render time. The raw accent is
kept for rules, borders and selected states.

## What it does not do

* No points, no badges, no write to any gamification engine. A named reward would
  be the survey's attendance sheet: an XP ledger carries the user and a
  second-precision timestamp. A test checks that no field and no dependency leads
  there.
* No segmentation below the threshold. Splitting a fifteen-person company by
  department produces an empty table — which is the correct behaviour and a bad
  idea anyway.
* No route back to an individual, not even for a worrying comment. That is the
  price of anonymity, and it is why this module does not replace a named
  reporting channel.

## Tests

139 tests. Fresh install from an empty database, and the journey played over HTTP
by a **signed-in** user — which is the only place the native module's trap shows
itself.

```
odoo -c <config> -d <database> -i bf_employee_experience_pulse \
     --test-enable --test-tags /bf_employee_experience_pulse --stop-after-init
```

⚠️ The test server must mount **its own** configuration file. A command-line
`--addons-path` does not win for Python imports: `odoo.addons.__path__` is built
from the config file, so the module would load from a neighbouring tree while its
data files came from the right one. A mutation pass on a hybrid tree measures
nothing.

## Languages (v18.0.1.2.4)

Labels and messages are written in English in the source; the French ships in `i18n/fr_CA.po`. Before this version they read in French for every user, including users set to English. The invitation goes out in the employee's language (their user's, otherwise their work contact's, otherwise the company's). The "whole company" segment label and the refusal message follow the reader's language. What a scheduled job writes without anyone at the screen (status changes in the chatter, creation messages) is written in the company's language.

## Changelog

### 18.0.1.3.3

- **The invitation goes out in the company's email layout.** It is now a body
  only; the layout brings the header, logo, footer and font. A migration replaces
  the delivered bodies, recognised by their fingerprint, including the plain
  French body delivered up to 18.0.1.2.3, which the 18.0.1.2.4 migration had kept
  as an edit: French-speaking staff received the invitation without any layout. A
  body that was really edited is kept, and the log says so.

### 18.0.1.3.2

- `_bf_pulse_email_values()`: a hook for bridges that add to the invitation email
  without rewriting the `noupdate` template (used by
  `bf_employee_experience_pulse_signalement`).

### 18.0.1.3.1

- A published result is named by its measure, segment and month
  ("Meeting format · Monday team check-in · 2026-11") in breadcrumbs and
  links, instead of the technical `bf.ex.pulse.score,6`.

### 18.0.1.3.0

- **Continuous campaigns.** Bridges invite at each event; closed periods are
  published once; respondents are counted as people; nested segments are
  hidden by complement; per-segment reading set by the company. See Continuous
  campaigns.
- **Commitments.** What was heard and what will be done, recorded against a
  published score and recalled at the next wave. See Closing the loop.
- The personal answer link is readable by the invited person only, for waves
  too.

### 18.0.1.2.4

- **Source language.** Labels, messages, views and data are written in English;
  the French ships in `i18n/fr_CA.po`. The invitation goes out in the employee's language,
  and the scheduled scoring job writes in the company's. See Languages.

### 18.0.1.2.3

- The response rate is shown on its own 0 to 100 scale: the wave list and form
  no longer put Odoo's `percentage` widget on it (a wave showed "3,750 %").

### 18.0.1.2.2

- The guard that drops leftover log columns builds its `ALTER TABLE` with
  quoted SQL identifiers instead of string formatting.

## Licence

BUSL-1.1. Each version converts to LGPL-3.0-or-later on its Change Date, two
years after publication. See `LICENSE`.
