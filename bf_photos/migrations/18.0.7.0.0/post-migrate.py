"""18.0.7.0.0: the states say where a photo stands (kept and waiting, ready to upload, sent).

An upgrade loads the module's catalogue without overwriting, so the French labels of the
renamed states would stay the old ones: they are set here.
"""
from odoo import SUPERUSER_ID, api

LABELS = {
    "kept": "Retenue · en attente de retouche",
    "prepared": "Prête pour l'envoi",
    "submitted": "Envoyée · en revue",
}


def migrate(cr, version):
    env = api.Environment(cr, SUPERUSER_ID, {})
    if not env["res.lang"].search_count([("code", "=", "fr_CA"), ("active", "=", True)]):
        return
    for sel in env["ir.model.fields.selection"].search([
            ("field_id.model", "=", "bf.photo.contribution"), ("field_id.name", "=", "state"),
            ("value", "in", list(LABELS))]):
        sel.update_field_translations("name", {"fr_CA": LABELS[sel.value]})
