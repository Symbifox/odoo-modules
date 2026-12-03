# hosting_management_contract - Hosting Management ↔ OCA Contract bridge

Auto-installs when both `hosting_management` and `contract` (OCA) are installed.

- A **Contract** field on the hosted service (`hosting.service.contract_id`), tracked in the chatter.
- A **Contract** smart button on the service form that opens the linked contract, and a **Billing** group with the field.
- The `contract_id/name` column in the full export template of hosted services.

## Upgrading from hosting_management 18.0.2.68.9 or earlier

These three pieces lived in `hosting_management` up to 18.0.2.68.9. From 18.0.2.68.10 on, `hosting_management` no longer depends on `contract`, and the field is declared here, under the same name and the same database column.

Install the bridge **in the same command** as the upgrade:

```
odoo -d <db> -u hosting_management -i hosting_management_contract --stop-after-init
```

In two separate commands, the end of the upgrade would delete the field and its column before the bridge recreates them empty. `hosting_management` 18.0.2.68.10 refuses to upgrade when services are linked to a contract and the bridge is neither installed nor being installed. The bridge takes over the export line's XML identifier, so the line keeps its id and its place in the template.

## Requirements

- `hosting_management` ≥ 18.0.2.68.10
- `contract` from [OCA/contract](https://github.com/OCA/contract)

## Languages

Labels are written in English in the source; the French ships in `i18n/fr_CA.po`.

## Changelog

| Version | Change |
|---|---|
| 18.0.1.0.0 | First version: the contract link moves out of `hosting_management` (18.0.2.68.10). |

## License

LGPL-3. See the [`LICENSE`](LICENSE) file. The bridge adds a field, a button and an export line on the `hosting.service` model of `hosting_management`, and points them to the OCA `contract.contract` model without extending any OCA model or view.

It depends on `hosting_management`, which is BUSL-1.1: installing the bridge requires a licence that covers `hosting_management`.
