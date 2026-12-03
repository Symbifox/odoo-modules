"""18.0.1.12.1 : le menu et l'action des gabarits de finitions gardaient leur
ancien libellé français.

La 18.0.1.12.0 a renommé leur source anglaise (« Check templates » et
« Checklist templates » sont devenus « Finishing touch templates »). La montée
réécrit la source, mais le catalogue, rechargé sans écraser, garde la
traduction française déjà en base : l'écran disait encore « Gabarits de
contrôle » et « Gabarits de liste de contrôle ».

Le français n'est remplacé que s'il vaut EXACTEMENT l'ancienne traduction
livrée, sous la nouvelle source : un libellé adapté par l'organisation reste
tel quel. Écrit en SQL sur la seule clé fr_CA : une base où le français n'est
pas actif n'a pas cette clé et n'est pas touchée. Rejouée, la migration ne
change rien.
"""
from odoo import SUPERUSER_ID, api

SOURCE = "Finishing touch templates"
NOUVEAU = "Gabarits de finitions"
ANCIENS = {
    "bf_editorial.menu_editorial_checklist_tpl": "Gabarits de contrôle",
    "bf_editorial.action_editorial_checklist_template": "Gabarits de liste de contrôle",
}


def corriger(env):
    """Rend les xmlids corrigés."""
    faits = []
    for xmlid, ancien in ANCIENS.items():
        rec = env.ref(xmlid, raise_if_not_found=False)
        if not rec:
            continue
        env.cr.execute(
            f"UPDATE {rec._table}"
            "   SET name = jsonb_set(name, '{fr_CA}', to_jsonb(%s::text))"
            " WHERE id = %s AND name->>'en_US' = %s AND name->>'fr_CA' = %s",
            (NOUVEAU, rec.id, SOURCE, ancien),
        )
        if env.cr.rowcount:
            faits.append(xmlid)
            rec.invalidate_recordset(["name"])
    if faits:
        env.registry.clear_cache()
    return faits


def migrate(cr, version):
    if not version:
        return
    corriger(api.Environment(cr, SUPERUSER_ID, {}))
