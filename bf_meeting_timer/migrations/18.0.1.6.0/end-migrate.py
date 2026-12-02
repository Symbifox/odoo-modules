# -*- coding: utf-8 -*-
"""18.0.1.6.0 : la source du module passe du français à l'anglais.

Le français vit désormais dans `i18n/fr_CA.po`. Une montée n'écrase jamais une
traduction déjà en base : on recharge donc le catalogue du module en écrasant,
pour chaque langue installée. Le module n'a aucune donnée `noupdate`, rien d'autre
à basculer.
"""
import logging

from odoo import SUPERUSER_ID, api

_logger = logging.getLogger(__name__)
MODULE = "bf_meeting_timer"


def migrate(cr, version):
    env = api.Environment(cr, SUPERUSER_ID, {})
    langues = [code for code, _nom in env["res.lang"].get_installed() if code != "en_US"]
    if langues:
        env["ir.module.module"]._load_module_terms([MODULE], langues, overwrite=True)
        _logger.info("%s : catalogue rechargé pour %s", MODULE, ", ".join(langues))
