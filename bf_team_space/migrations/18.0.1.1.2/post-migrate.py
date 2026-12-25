from odoo import SUPERUSER_ID, api


def migrate(cr, version):
    """Recharge les traductions du module en écrasant celles en base.

    La 18.0.1.1.1 livrait une aide de réglage dont la traduction française répétait un bout de
    phrase. Une montée ne remplace pas une traduction déjà en base (Odoo charge les catalogues
    sans écraser) : on recharge ceux du module, en écrasant, pour chaque langue installée."""
    env = api.Environment(cr, SUPERUSER_ID, {})
    langues = [code for code, _nom in env["res.lang"].get_installed() if code != "en_US"]
    if langues:
        env["ir.module.module"]._load_module_terms(["bf_team_space"], langues, overwrite=True)
