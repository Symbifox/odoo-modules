"""bf_household_family_health 18.0.1.1.0 : la carte d'urgence, l'assistant et le
lien de la gardienne prennent la portée santé du verrou de Gen. Si Gen porte
déjà le verrou, les conversations déjà rattachées à l'un d'eux deviennent
privées (voir `hooks.py`).

`end-migrate` : Gen est chargé, quel que soit l'ordre des modules.
"""
from odoo import SUPERUSER_ID, api

from odoo.addons.bf_household_family_health.hooks import rafraichir_les_conversations_de_gen


def migrate(cr, version):
    if not version:
        return
    rafraichir_les_conversations_de_gen(api.Environment(cr, SUPERUSER_ID, {}))
