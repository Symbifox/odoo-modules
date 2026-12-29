# Babillard : pulse (`bf_babillard_pulse`)

A bridge between the noticeboard (`bf_babillard`) and the employee pulse (`bf_employee_experience_pulse`). It installs itself as soon as both modules are present.

When a pulse wave closes, a card lists the axes whose score can be displayed.

The pulse's own thresholds still decide what can be shown. The bridge only reads `is_displayable` and only shows `display_score`. An axis below the respondent threshold does not appear, and no team segment is ever named: an anonymous survey must never become readable by subtraction on the noticeboard. The card stays in the company that ran the survey.

Under the new scores, the card also recalls the company-wide commitments of the
previous wave ("Since the last pulse"): what was heard and what was done. The
pulse chooses them; the bridge only shows them. Continuous campaigns post no
card: their segments belong to someone.

## Requirements

`bf_employee_experience_pulse` 18.0.1.3.0 or later.

## Changelog

### 18.0.1.1.0

- The card recalls the previous wave's company-wide commitments.
- The card now appears: the bridge only looked for an empty segment key, which
  a wave never writes (`company-<id>`); it now asks the pulse which keys cover
  the whole company.
- Continuous campaigns post no card.

## Licence

Business Source License 1.1; see `LICENSE`. Each version converts to LGPL-3.0-or-later two years after its release.
