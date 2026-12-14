import logging

_logger = logging.getLogger(__name__)


def post_init_hook(env):
    """Rattrapage à la pose du pont.

    Les fils que la migration 18.0.5.28.0 de ``bf_sms_archive`` a nommés
    depuis les carnets ne portent aucune marque : leur liste
    (``bf_sms_dav.fils_a_suivre``) est revérifiée et marquée, pour qu'ils
    suivent leur carte. Puis on nomme les fils restés sans nom (une carte
    ajoutée depuis leur dernier message). Un compte par propriétaire au
    journal, jamais un nom ni un numéro (Loi 25)."""
    Thread = env["sms.archive.thread"].sudo().with_context(active_test=False)
    listes, marques, nommes = Thread._bf_sms_dav_mark_existing()
    env.cr.execute(
        "SELECT owner_id, count(*) FROM sms_archive_thread"
        " WHERE dav_contact_name IS NOT NULL GROUP BY owner_id ORDER BY owner_id")
    par_proprio = ", ".join(f"{row[0]}:{row[1]}" for row in env.cr.fetchall())
    _logger.info(
        "bf_sms_dav : %s fil(s) listé(s) comme nommé(s) par les carnets, %s marqué(s),"
        " %s nommé(s) à la pose ; fils suivis par propriétaire : %s",
        listes, marques, nommes, par_proprio or "aucun")
