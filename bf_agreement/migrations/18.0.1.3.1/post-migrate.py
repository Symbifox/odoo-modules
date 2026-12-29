"""The French label of a scope line's schedule, and of the schedule form, read
« Échéancier » (the risk category's translation) instead of « Annexe ». An
upgrade does not overwrite a translation already in the database: fix these two,
and only where they still carry the old value."""

from odoo import SUPERUSER_ID, api


def migrate(cr, version):
    env = api.Environment(cr, SUPERUSER_ID, {})
    langs = [
        code for code, _name in env["res.lang"].get_installed() if code.startswith("fr")
    ]
    field = env["ir.model.fields"]._get("bf.agreement.volet", "schedule_id")
    view = env.ref("bf_agreement.view_bf_agreement_form", raise_if_not_found=False)
    for lang in langs:
        if field and field.with_context(lang=lang).field_description == "Échéancier":
            field.with_context(lang=lang).field_description = "Annexe"
        if view:
            current = view.get_field_translations("arch_db", langs=[lang])[0]
            if any(
                t["source"] == "Schedule" and t["value"] == "Échéancier" for t in current
            ):
                view.update_field_translations("arch_db", {lang: {"Schedule": "Annexe"}})
