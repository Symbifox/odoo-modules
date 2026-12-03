# bluefox_branding_helpdesk - Branding ↔ OCA Helpdesk emails bridge

Auto-installs when both `bluefox_branding` and `helpdesk_mgmt` (OCA) are installed.

It rewrites the three ticket emails of `helpdesk_mgmt` in the company's brand: `helpdesk_mgmt.assignment_email_template`, `helpdesk_mgmt.changed_stage_template` and `helpdesk_mgmt.closed_ticket_template`. Each template gets the French text in French languages and the English text in the others, read from `data/mail_template_overrides.xml` and `data/mail_template_overrides_en.xml` by `bluefox_branding.hooks.apply_bridge_overrides` at install.

## What it leaves alone

The origin templates ship `noupdate`, so the bridge writes them from its install hook instead of from data files. A template changed since its creation is **kept as is**: it was already rebranded by `bluefox_branding` 18.0.3.34.1 or earlier, or edited by hand. On a database that already had `bluefox_branding`, installing the bridge therefore changes nothing on screen. Only a template still untouched (installed in the same minute, as on a fresh database) is rewritten.

## Upgrading from bluefox_branding 18.0.3.34.1 or earlier

`bluefox_branding` rewrote these templates itself up to 18.0.3.34.1 and depended on `helpdesk_mgmt` to do it. From 18.0.3.35.0 on, it no longer depends on any AGPL module. An upgrade alone does not install the bridge, so install it explicitly:

```
odoo -d <db> -u bluefox_branding -i bluefox_branding_helpdesk --stop-after-init
```

## Requirements

- `bluefox_branding` ≥ 18.0.3.35.0
- `helpdesk_mgmt` from [OCA/helpdesk](https://github.com/OCA/helpdesk)

## Changelog

| Version | Change |
|---|---|
| 18.0.1.0.0 | First version: the three ticket emails move out of `bluefox_branding` (18.0.3.35.0). |

## License

AGPL-3. See the [`LICENSE`](LICENSE) file. The bridge rewrites the content of email templates shipped by the OCA `helpdesk_mgmt` module, which is AGPL-3, so it inherits that licence.

**Practical limitation on redistribution.** The bridge also depends on `bluefox_branding`, which is BUSL-1.1. That dependency is structural: the bridge calls `bluefox_branding`'s install code and its templates use the brand fields that `bluefox_branding` adds to the company.

The AGPL-3 text therefore applies to this module's own source, but you cannot exercise the redistribution it grants without also obtaining terms for `bluefox_branding`. If that is what you need, [talk to us](https://symbifox.com).
