# Employee Experience — Daily digest bridge (`bf_employee_experience_digest`)

Auto-installs when `bf_employee_experience` and `daily_todo_digest` are both
present. Injects a "Benefits" section into the daily digest:

* submitted claims awaiting a decision;
* usages recorded with no open entitlement, which are either a data-entry error
  or an eligibility rule to revisit;
* paid benefits nobody has claimed in a year.

The section only appears when there is something to do. Quiet days stay quiet.

## Tests

7 tests.

```
odoo -d <database> -u bf_employee_experience_digest --test-enable \
     --test-tags /bf_employee_experience_digest --stop-after-init --http-port=8180
```

## Languages (18.0.1.0.3)

The setting is written in English in the source; the French ships in `i18n/fr_CA.po`.

## Licence

Business Source License 1.1. Each published version converts to LGPL-3.0-or-later on its
Change Date, four years after its release. See `LICENSE`.
