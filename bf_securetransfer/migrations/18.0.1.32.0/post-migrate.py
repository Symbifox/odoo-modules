"""Vide les messages en clair laissés dans l'assistant d'envoi.

Avant la 18.0.1.32.0, un client qui ne chiffre pas (XML-RPC, client terminal)
pouvait écrire un « message seul » en clair dans le transitoire, et la ligne
restait jusqu'au ménage des transitoires, éteint chez certains locataires.
Les mots d'accompagnement (un envoi avec fichiers) restent : ils sont en clair
par dessein.
"""
import logging

_logger = logging.getLogger(__name__)


def migrate(cr, version):
    if not version:
        return
    cr.execute("""
        UPDATE secure_transfer_send_wizard w
           SET message = NULL
         WHERE btrim(coalesce(w.message, '')) <> ''
           AND NOT EXISTS (SELECT 1 FROM st_send_wizard_attachment_rel r
                            WHERE r.wizard_id = w.id)
           AND NOT EXISTS (SELECT 1 FROM st_send_wizard_origin_attachment_rel o
                            WHERE o.wizard_id = w.id)
    """)
    _logger.info(
        "bf_securetransfer : %s message(s) en clair sans fichier vidé(s) "
        "dans l'assistant d'envoi", cr.rowcount)
