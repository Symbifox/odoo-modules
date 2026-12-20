# BF Working Hours - Home (`bf_work_hours_home`)

A **My working time** widget for the Home screen of `bf_home`, in **Odoo 18 Community**. Installs
itself when both `bf_work_hours` and `bf_home` are there.

- Hidden until the person adds it to their own layout from *Customize*. Unlike the other widgets,
  a default layout saved by an administrator never shows it, nor a layout an administrator wrote
  in the person's name: someone's hours appear on their screen only where they put them.
- This week so far, day by day, with its band, and the same days of last week. *View all* opens the
  person's days.
- The figures are those of the overview of *Working Time*, with the same guards: the reader's own
  days only, only in their own web session, and nothing while *Propose my hours* is off.

## Requirements

- `bf_work_hours` 18.0.1.2.0 or later.
- `bf_home` 18.0.3.1.0 or later. Note that `bf_home` is published under the
  Business Source License 1.1, while this bridge is LGPL-3.0: the bridge does
  not load without it.

## Languages

The source is English; a French (`fr_CA`) translation ships in `i18n/`.

## License

LGPL-3. Les services de consultation Blue Fox, Inc., https://symbifox.com
