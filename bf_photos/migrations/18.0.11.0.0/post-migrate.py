"""18.0.11.0.0: two menus and the mosaic's action are renamed (To consider → Photos, Contributions → List).

Updating a module writes the new English name and keeps the other languages' value: in French the
menu « Photos » would still read « À considérer ». The catalogue is NOT reloaded (it would replace
translations made elsewhere): only these three names, and only while they still carry the French
the previous version delivered. One adapted by someone stays as it is.
"""
from odoo.tools import SQL

RENAMED = [
    # (model's table, xml id, French delivered before, French now)
    ("ir_ui_menu", "menu_candidates", "À considérer", "Photos"),
    ("ir_act_client", "action_candidates_mosaic", "À considérer", "Photos"),
    ("ir_ui_menu", "menu_contributions", "Contributions", "Liste"),
]


def migrate(cr, version):
    if not version:
        return
    for table, xmlid, before, now in RENAMED:
        cr.execute(SQL(
            """UPDATE %(t)s t SET name = jsonb_set(t.name, '{fr_CA}', to_jsonb(%(now)s::text))
                 FROM ir_model_data d
                WHERE d.module = 'bf_photos' AND d.name = %(xmlid)s AND d.res_id = t.id
                  AND t.name->>'fr_CA' = %(before)s""",
            t=SQL.identifier(table), now=now, xmlid=xmlid, before=before,
        ))
