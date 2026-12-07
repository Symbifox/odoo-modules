# BF BI - Hosting (`bf_bi_hosting`)

A ready-made dashboard for [`bf_bi`](../bf_bi), with the named measures it is built on.

Hosting dashboard: services, uptime, backups, storage, expiring domains

## Installation

Nothing to do: the module installs itself as soon as `bf_bi` and `hosting_management` are both present (`auto_install`).

## What it ships

- The **Hosting** dashboard, in the *BI* section of the Dashboards app. Its visibility is set by this module and restored on every update; to adapt it or share it differently, use *Duplicate and edit*: your copy is yours, and an update of this module never touches it.
- Its named measures, which any dashboard can reuse with `=BF.MEASURE("code")`. They are shipped once and are not overwritten by updates, so you can adjust them:

| Code | Measure |
|---|---|
| `active_services` | Services in production use. |
| `services_down` | Active services whose last health check failed. |
| `backup_runs` | SaaS backup runs. |
| `failed_backups` | Backup runs that failed or ended with errors. |
| `backup_success_rate` | Share of backup runs without failure or error. |
| `average_storage_used` | Average share of storage quota used by active services. |
| `domains_expiring` | Active domains whose registration ends within 90 days. |

Every figure is computed for the person looking, under their own access rights, and follows the dashboard's *Period* and *Customer* filters. Tiles compare the period with the previous one of the same length (a year to date against the same dates last year), and show the change of a rate or a score in points; a measure with no date, such as a current count, shows no comparison.

## Translations

Source labels are in English; the dashboard's texts are translated when it is read (`i18n/fr_CA.po` ships French).

## Version history

- **18.0.1.1.0**: "Services down" counts only what a probe actually measured as down
  (`down`, `timeout`, `degraded`) among the active services a probe watches. A service no
  probe reaches, or whose host agent went quiet, no longer counts as an outage. The measure
  ships with `noupdate="1"`, so the data file does not reach an installed database: the
  18.0.1.1.0 upgrade writes the new domain, unless the measure's domain was changed by hand.

## License

Business Source License 1.1 (see `LICENSE`); each version becomes LGPL-3 on its Change Date.
