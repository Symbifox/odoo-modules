"""Garde du découpage des courriels de bf_cx : voir end-migrate.

Le découpage joue en `end-migrate` ; ce qu'il exige se vérifie ICI, avant
qu'Odoo inscrive la version (il valide chaque module avant d'écrire sa
version, et les `end-` jouent après tout le graphe : une erreur levée là ne
désinscrirait rien, et le découpage ne rejouerait jamais).
"""
from odoo.addons.bf_cx.coquille import exiger_mise_en_page


def migrate(cr, version):
    if not version:
        return
    exiger_mise_en_page(cr, "bf_cx", "18.0.1.14.1")
