# Hour bank: client rate on quotations (`bf_hour_bank_sale`)

Bridge between `bf_hour_bank` and `sale`. It installs itself when both are installed.

A **new** quotation line, or quotation option, on an hours product takes the **Hourly rate** kept on the
client's record instead of the pricelist price. It can still be changed by hand.

What never changes:

- existing lines, when the client's rate changes;
- a price typed by hand on the quotation;
- a line already invoiced;
- an online shop cart, whose product page already shows the pricelist price.

When the agreed rate applies, the discount of a pricelist rule is not added on top of it.

What counts as an hours product: see « Client hourly rate » in the README of `bf_hour_bank`.

## Access

Salespeople (`sales_team.group_sale_salesman`) see and keep the hourly rate on the client's record, as
invoicing users and project managers already do.

## Dependencies

- `bf_hour_bank` (18.0.1.20.0 or later)
- `sale`

## Limits

A price given through the API when a line is created is not a price typed by hand for Odoo: it is computed
again when the quantity changes, as without this module.

## Tests

```bash
odoo -d <database> -i bf_hour_bank_sale --test-tags /bf_hour_bank_sale --stop-after-init
```

## Changelog

### 18.0.1.0.0

- First version.

## License

Business Source License 1.1, see `LICENSE`.
