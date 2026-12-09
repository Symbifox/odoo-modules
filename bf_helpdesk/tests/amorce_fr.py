"""Amorce française des essais qui lisent les textes du module en FRANÇAIS.

Depuis la bascule de la source en anglais, une base anglaise seule (la CI publique, un locataire
anglophone) rend ces pages et ces activités en anglais, et l'essai tombait alors que le module
faisait juste. L'amorce rend la base francophone : la langue active, le catalogue du module, et
le site servi en français.
"""


def amorce_fr(env, site=True):
    env["res.lang"]._activate_lang("fr_CA")
    env["ir.module.module"]._load_module_terms(["bf_helpdesk"], ["fr_CA"], overwrite=True)
    fr = env["res.lang"]._lang_get("fr_CA")
    if site and "website" in env:
        for site in env["website"].sudo().search([]):
            site.language_ids |= fr
            site.default_lang_id = fr
    return fr
