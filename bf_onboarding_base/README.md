# Symbifox Onboarding Foundation

> **Not a standalone module.** `bf_onboarding_base` is a library that other Symbifox modules depend on. Installing it directly does nothing visible — there is no menu, no settings page, no UI. Install one of the consumer modules (e.g. `bf_email_management`, `bf_persona`, `bf_meeting`) and this gets pulled in as a dependency automatically.

Shared helpers for Symbifox per-module onboarding wizards.

## Purpose

Every Symbifox Odoo module that needs an admin onboarding panel ships
its own `onboarding.onboarding` + `onboarding.onboarding.step` records,
but reuses generic step actions defined here to avoid boilerplate.

## Languages (v18.0.2.2.0)

Labels are written in English in the source; the French ships in `i18n/fr_CA.po`.
Odoo never translates into `en_US`, its source language, so a user set to English
used to read this module's labels in French.

The fallback email layout below is generated from `bluefox_branding`. Since
v18.0.2.3.0 its labels are English in the source ("None", "Privacy", "Terms",
"Unfollow") and French in the catalogue, and the unfollow link sits in
`<span id="mail_unfollow">` so Odoo removes it for a recipient with nothing to
unfollow. A database with `bluefox_branding` installed never shows this copy.

## Common email layout (v18.0.2.1.1)

`bf_onboarding_base.bf_mail_layout` is the mail layout every in-house module
points its emails to (`email_layout_xmlid` on the template, or the argument of
`send_mail`), instead of copying a shell into each template body. It is a
generated copy of the layout of the white-label module `bluefox_branding`,
limited to the fields this module knows: the fields that only `bluefox_branding`
defines are read only when they exist. When `bluefox_branding` is installed, it
replaces this copy's content with its own layout, which is the one that applies;
a module published on its own keeps the last known version of it.

The module now depends on `mail` (the layout calls `mail.notification_preview`).

Since v18.0.2.1.2 the dark header asks for the logo for dark backgrounds
(`/brand/logo/<company>/brand`: `report_brand_logo`, or the regular logo when the
company has none), like the `bluefox_branding` layout it is generated from.

Since v18.0.2.3.1 the copy follows `bluefox_branding` 18.0.3.34.1: the company's
website enters a link only when it is `http://` or `https://`, and the brand colours
enter a `style` only as `#` + 3 or 6 hexadecimal digits (otherwise the default
colours). Escaping alone does not make an attribute safe: `javascript:` stays a live
link, and `;` opens another style declaration. When `bluefox_branding` is installed
its own checks (`_bf_url_sure`, `_bf_couleur_sure`) and frame shape apply; the copy
only calls them when they exist.

## Public company logo route (v18.0.2.0.1)

`/brand/logo/<company_id>` and `/brand/logo/<company_id>/<variant>` serve a
company's logo to a reader who has no account. Branded emails and public pages
across the Blue Fox modules point at it.

**Why it exists.** `/web/image/res.company/<id>/<field>` only serves the real
image for companies the ANONYMOUS user is allowed to read, that is the single
company of the website. For any other one, Odoo swallows the AccessError and
returns its grey placeholder **with an HTTP 200**: no error code, nothing in the
logs. On a multi-company database the logo of a secondary company therefore
vanished from every branded email and every public page, while the PDFs,
rendered server-side with an internal user's rights, stayed correct. That gap
between two outputs of the same field is what puts you on the trail.

A logo is public branding by nature, and Odoo already serves any company logo in
sudo on `/logo.png?company=<id>`. This route does the same, and additionally
knows how to resolve the in-house brand fields that `/logo.png` ignores.

| Variant | Fields, in order | Used by |
|---|---|---|
| `logo` (default) | `logo` | most branded emails |
| `brand` | `report_brand_logo`, `logo` | `privacy_consent`, `bf_sign`, the meeting contribution page |
| `own` | `logo`, `report_brand_logo` | `bf_sign` portal pages |
| `meeting` | `meeting_logo`, `logo` | `bf_meeting` emails |

🔴 **A VARIANT travels in the URL, never a field name.** The route reads in
sudo; without that allowlist it would become an arbitrary read of
`res.company`. An unknown variant, or an unknown company, returns 404.

⚠️ The variants are not interchangeable, and `own` is not a duplicate of `logo`:
they only agree as long as no company carries a brand logo without an ordinary
one. The callers did not share a single order, and merging them would change the
image served on a tenant that carries both fields.

Images are resized to 120 px high: the source field is an `image_1920` that
weighed 1.2 MB on one company, which has no place in an email.

## Integration pattern

In your module's manifest:

```python
"depends": ["bf_onboarding_base", ...]
"data": ["data/bf_onboarding.xml", ...]
```

Create `data/bf_onboarding.xml`:

```xml
<odoo noupdate="1">
    <record id="bf_onb_step_open_settings" model="onboarding.onboarding.step">
        <field name="title">Configure module settings</field>
        <field name="description">[action:base.action_res_config_settings] Open Settings to set API keys and defaults.</field>
        <field name="button_text">Open Settings</field>
        <field name="done_text">Settings reviewed</field>
        <field name="panel_step_open_action_name">bf_open_res_config_settings</field>
        <field name="sequence">1</field>
    </record>

    <record id="bf_onboarding_panel" model="onboarding.onboarding">
        <field name="name">Your Module</field>
        <field name="route_name">your_module_onboarding</field>
        <field name="panel_close_action_name">action_close_panel_your_module</field>
        <field name="step_ids" eval="[Command.link(ref('your_module.bf_onb_step_open_settings'))]"/>
    </record>
</odoo>
```

Add a thin `models/onboarding_onboarding.py` for the panel close method:

```python
from odoo import api, models


class OnboardingOnboarding(models.Model):
    _inherit = "onboarding.onboarding"

    @api.model
    def action_close_panel_your_module(self):
        self.action_close_panel("your_module.bf_onboarding_panel")
```

## Helpers exposed on `onboarding.onboarding.step`

- `bf_open_res_config_settings` — opens the standard Settings form
  inline. Use as `panel_step_open_action_name` for any step that
  simply needs the admin to review module settings.

- `bf_open_action` — reads `[action:module.action_xmlid]` from the
  step description, resolves the action xmlid, and opens it. Useful
  when several steps target different actions but share Python.

- `bf_complete_step(xmlid)` — wrapper over
  `action_validate_step(xmlid)`. Call from a target model's
  `@api.model_create_multi` hook to auto-complete a step when an
  admin creates the relevant record.

## xmlid conventions

- Panel xmlid: `<your_module>.bf_onboarding_panel`
- Step xmlid: `<your_module>.bf_onb_step_<descriptor>`

Keep xmlids free of tenant or client codenames — modules in this
repo are published publicly.
