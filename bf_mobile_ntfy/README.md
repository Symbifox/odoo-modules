# Symbifox Mobile: ntfy accounts (`bf_mobile_ntfy`)

When a phone has no UnifiedPush distributor installed (the ntfy app), Symbifox
Mobile becomes its own distributor and holds its connection to ntfy itself. This
module gives each paired phone **its own ntfy account, read-only on a single
topic**.

## How it works

* The app calls `POST /bf_sms_archive/mobile/v1/ntfy_account` (device bearer
  token, same authentication as the rest of the mobile API of `bf_sms_archive`).
  The answer carries the server, the topic, the user name, the password and the
  endpoint to register afterwards, exactly as an external distributor would.
* Odoo never holds ntfy's admin account. Accounts are created through a small
  **provisioning intermediary** that alone holds it; Odoo only has a tenant key.
  Two system parameters configure it: `bf_mobile_ntfy.provisioner_url` and
  `bf_mobile_ntfy.provisioner_key`. Without them the route answers
  `503 not_configured` and the app keeps using an external distributor only.
* **The password is never stored in Odoo.** It leaves once, in that response,
  which is served `Cache-Control: no-store`. A phone that loses it asks again,
  and its previous account is removed.
* A device may not ask again within 30 seconds (`429 too_soon`): the
  intermediary's rate applies to the whole tenant, and one looping app would
  starve the other phones.

## When an account goes away

* **With the device**: logging out, archiving or deleting the device releases its
  account, after the transaction commits.
* **With the user**: archiving a user releases the accounts of all their devices
  at once, without waiting for the night.
* **Every night**, the job *Symbifox Mobile: remove orphan ntfy accounts* keeps
  only the accounts of active devices of active internal users and asks the
  intermediary to remove the rest. An empty list is never sent.

The ntfy fields of a device can only be written by the module itself: a manager
who pasted another device's account would get that device's account removed.

## Provisioning intermediary contract

| Call | Purpose |
|---|---|
| `POST {url}/v1/devices` → `201 {username, password, topic, endpoint, server}` | create an account |
| `DELETE {url}/v1/devices/{username}` | remove one |
| `POST {url}/v1/devices/reconcile {keep: [...]}` → `200` | remove every account not in `keep` |

Every call carries `Authorization: Bearer <tenant key>`.

## Requirements

`bf_sms_archive`.

## Languages

The source strings are English; `i18n/fr_CA.po` carries the French.

## Licence

Business Source License 1.1, see `LICENSE`.
