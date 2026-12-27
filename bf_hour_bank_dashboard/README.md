# Hour bank: dashboard card (`bf_hour_bank_dashboard`)

A bridge that adds an **Hour bank** card to the dashboard of `bf_home`, in the
"Modules" row, right after the Privacy card. It installs itself when
`bf_hour_bank` and `bf_home` are both present.

## What the card counts

| Line | Source |
|---|---|
| Alerts (30 d) | `hour.bank.threshold.event` rows of the last 30 days |
| Last alert | date of the latest event, **outside** the 30-day window |
| Watched banks | active banks carrying a threshold mode **and** at least one active threshold line |
| No threshold | the rest; clickable, opens the list |

A bank counts as watched only when it has **both** a `threshold_mode` other than
`disabled` **and** at least one active `hour.bank.threshold.line`. A mode with no
line never fires: counting it as watched would hide the very case the card exists
to surface.

"Last alert" deliberately ignores the 30-day window, so the counter can read 0
while a date is still shown. That is the useful reading: nothing has moved since.

## Who sees it

The card reads with the reader's own rights. Whoever may not read hour banks,
their threshold lines and their alerts (in practice: anyone outside the Project
user and manager groups) gets **no card at all**, not a broken one, and the two
list actions refuse them. Record rules apply, and only the current company's
banks are counted.

## What the card does not do

It computes no balance. `hour.bank.client.current_balance` is a non-stored
compute that re-runs a full report query per bank, and the home screen
(`bf_home`) already carries that reading.

## Requirements

`bf_hour_bank`, `bf_home`.

## Languages

The source strings are English; `i18n/fr_CA.po` carries the French.

## History

### 18.0.1.1.1

The module's name and summary in Apps are translated into French, and the
module ships its `.pot` template.

### 18.0.1.1.0

Up to 18.0.1.0.5 the counts were read with elevated rights and no access check,
so every internal user saw them, which `bf_home` forbids its own collectors. The
card now reads with the reader's rights and stays hidden from anyone who may not
read hour banks. English source strings, French catalogue.

## Licence

LGPL-3, see `LICENSE`.
