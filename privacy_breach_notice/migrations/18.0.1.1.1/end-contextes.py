"""18.0.1.1.1 : chaque emploi d'un libellé retrouve le français que l'original avait là.

La source anglaise a fusionné des français distincts sous une seule chaîne (« Annulée » d'une campagne
et « Annulé » d'une demande sous `Cancelled`, par exemple). Le catalogue porte maintenant une entrée
par sens (`msgctxt`), mais une montée ne réécrit pas une traduction déjà en base. On rend ici, pour
chaque langue française installée, le bon français à CES références seulement, et seulement si la
base porte encore le français fusionné : une retouche du locataire reste telle quelle. Rejouable.
"""
import logging

from odoo import SUPERUSER_ID, api

_logger = logging.getLogger(__name__)

TABLES = {
    "ir.model.fields": ("ir_model_fields", "field_description"),
    "ir.model.fields.selection": ("ir_model_fields_selection", "name"),
    "ir.actions.act_window": ("ir_act_window", "name"),
    "res.groups": ("res_groups", "name"),
}

CONTEXTES = [('model_terms',
  'ir.ui.view',
  'arch_db',
  'privacy_breach_notice.view_breach_notice_search',
  'Acknowledged',
  'Accusé reçu',
  'Accusés')]


def migrate(cr, version):
    if not version:
        return
    env = api.Environment(cr, SUPERUSER_ID, {})
    langues = [c for c, _n in env["res.lang"].get_installed() if c.startswith("fr")]
    faits = 0
    for genre, modele, champ, xmlid, source, fusionne, rendu in CONTEXTES:
        rec = env.ref(xmlid, raise_if_not_found=False)
        if not rec:
            continue
        for langue in langues:
            if genre == "model":
                table, colonne = TABLES[modele]
                cr.execute(
                    f"UPDATE {table} SET {colonne} = {colonne} || jsonb_build_object(%s, %s::text)"
                    f" WHERE id = %s AND {colonne}->>%s = %s",
                    (langue, rendu, rec.id, langue, fusionne))
                faits += cr.rowcount
            else:
                traductions, _ctx = rec.get_field_translations(champ, langs=[langue])
                if any(t["source"] == source and t["value"] == fusionne for t in traductions):
                    rec.update_field_translations(champ, {langue: {source: rendu}})
                    faits += 1
    if faits:
        env.registry.clear_cache()
        _logger.info("%s : %s libellé(s) rendus à leur français d'origine", __name__, faits)
