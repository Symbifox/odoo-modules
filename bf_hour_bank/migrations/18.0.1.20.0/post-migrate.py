"""Verser le taux de chaque banque sur la fiche de son client.

Le taux quittait la banque (`hour_bank_client.invoice_hourly_rate`, colonne gardée
mais plus lue) pour `res_partner.bf_hourly_rate`. En SQL : ni date de modification,
ni suivi, ni synchronisation de contacts pour une valeur qui ne change pas.

Des banques d'un même client à des taux différents : la banque active la plus
ancienne l'emporte, et le journal nomme les autres. Une fiche déjà remplie est gardée.

Le pont des devis (`bf_hour_bank_sale`, `auto_install`) est neuf : une mise à jour
n'installe pas d'elle-même un module neuf. On le marque « to install » là où les ventes
sont installées, et Odoo l'installe dans la même passe.
"""
import logging

from odoo.tools.sql import column_exists

_logger = logging.getLogger(__name__)


def _installer_pont_devis(cr):
    cr.execute("""
        SELECT name, state FROM ir_module_module
         WHERE name IN ('sale', 'bf_hour_bank_sale')
    """)
    states = dict(cr.fetchall())
    if states.get('sale') not in ('installed', 'to upgrade'):
        return
    if 'bf_hour_bank_sale' not in states:
        _logger.warning(
            "bf_hour_bank 18.0.1.20.0 : les ventes sont installées, mais bf_hour_bank_sale n'est "
            "pas dans l'arbre : les devis gardent le prix de la liste. Poser son dossier, puis "
            "l'installer (-i bf_hour_bank_sale).")
        return
    cr.execute("""
        UPDATE ir_module_module SET state = 'to install'
         WHERE name = 'bf_hour_bank_sale' AND state = 'uninstalled'
    """)


def migrate(cr, version):
    _installer_pont_devis(cr)
    # Absente quand la base vient d'avant 18.0.1.16.0 : la colonne n'a jamais existé.
    if not column_exists(cr, 'hour_bank_client', 'invoice_hourly_rate'):
        return
    cr.execute("""
        SELECT COALESCE(p.commercial_partner_id, p.id), b.id, b.invoice_hourly_rate
          FROM hour_bank_client b
          JOIN res_partner p ON p.id = b.partner_id
         WHERE COALESCE(b.invoice_hourly_rate, 0) > 0
      ORDER BY 1, COALESCE(b.active, FALSE) DESC, b.id
    """)
    kept = {}
    for client_id, bank_id, rate in cr.fetchall():
        if client_id not in kept:
            kept[client_id] = rate
        elif kept[client_id] != rate:
            _logger.warning(
                "bf_hour_bank 18.0.1.20.0 : client %s, la banque %s était à %s ; le taux du "
                "client est %s. À vérifier sur la fiche.", client_id, bank_id, rate, kept[client_id])
    for client_id, rate in kept.items():
        cr.execute(
            "UPDATE res_partner SET bf_hourly_rate = %s "
            "WHERE id = %s AND COALESCE(bf_hourly_rate, 0) = 0", (rate, client_id))
    _logger.info("bf_hour_bank 18.0.1.20.0 : taux versé sur %s fiche(s) client", len(kept))
