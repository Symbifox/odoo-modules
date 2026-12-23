"""Langue des reçus déjà délivrés.

La 18.0.1.1.0 fige la langue d'un reçu à sa délivrance (`lang`), parce que le PDF
se rend à chaque impression et qu'un duplicata doit dire ce que disait
l'original. Les reçus d'avant ont tous été délivrés en français (la source du
module l'était) : on leur donne la première langue française ACTIVE de la base,
fr_CA d'abord. Sans langue française active, on n'écrit rien : le reçu se rend
alors dans la langue de qui l'imprime. ⚠️ Ce n'est PAS comme avant (il sortait
toujours en français) : une base sans français ne peut plus rendre ce texte.
"""
import logging

_logger = logging.getLogger(__name__)


def migrate(cr, version):
    cr.execute("""
        SELECT code FROM res_lang
         WHERE active AND code LIKE 'fr%%'
         ORDER BY (code = 'fr_CA') DESC, code
         LIMIT 1
    """)
    row = cr.fetchone()
    if not row:
        _logger.info("bf_membership_account : aucune langue française active, reçus laissés sans langue")
        return
    cr.execute("UPDATE bf_membership_receipt SET lang = %s WHERE lang IS NULL", (row[0],))
    _logger.info("bf_membership_account : %s reçu(s) d'avant marqués %s", cr.rowcount, row[0])
