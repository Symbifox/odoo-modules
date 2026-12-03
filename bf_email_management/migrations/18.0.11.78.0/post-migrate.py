"""Le Cc, le Cci et la réponse citée sortent dans le pont.

Ce module (BUSL) ne dépend plus de ``mail_composer_cc_bcc`` ni de
``mail_quoted_reply`` (AGPL-3) ; le pont ``bf_email_management_cc_bcc`` les
rebranche. Il est en ``auto_install``, mais 🔴 ``auto_install`` ne joue qu'au
moment où l'une de ses dépendances s'installe : sur une base où les trois sont
DÉJÀ installées, rien ne le déclenche. Monter ce module seul laisserait la base
sans ses copies, et pour de bon.

On le marque donc « à installer » quand les deux modules OCA sont là. La boucle
de ``load_modules`` (``to install`` après chaque passe) le charge dans la même
montée. Sa fiche existe : ``update_list`` tourne avant les migrations dès qu'une
montée est demandée.

🔴 Sans le pont, une base qui garde les deux modules OCA retombe dans l'état que
le correctif du Cci avait fermé : la vue OCA montre encore le Cc et le Cci, mais l'adresse
cachée repart dans chaque copie (``X-Odoo-Bcc``), le re-ciblage efface le Cc
saisi et un groupe versé en copie part à personne. La montée ÉCHOUE donc quand
le pont ne peut pas être installé (dossier absent, fiche ``uninstallable``) :
mieux vaut une montée refusée, et rien de changé, qu'une base qui perd des
copies sans un mot.
"""
import logging

_logger = logging.getLogger(__name__)

PONT = "bf_email_management_cc_bcc"
OCA = ("mail_composer_cc_bcc", "mail_quoted_reply")


def migrate(cr, version):
    if not version:
        return
    cr.execute(
        "SELECT count(*) FROM ir_module_module WHERE name IN %s "
        "AND state IN ('installed', 'to upgrade')", (OCA,))
    if cr.fetchone()[0] != len(OCA):
        return
    cr.execute(
        "UPDATE ir_module_module SET state = 'to install' "
        "WHERE name = %s AND state = 'uninstalled' RETURNING id", (PONT,))
    if cr.fetchall():
        _logger.info("%s marqué à installer dans la même montée.", PONT)
        return
    cr.execute("SELECT state FROM ir_module_module WHERE name = %s", (PONT,))
    etat = cr.fetchone()
    if not etat or etat[0] not in ("to install", "installed", "to upgrade"):
        raise RuntimeError(
            "bf_email_management 18.0.11.78.0 : %s est %s alors que "
            "mail_composer_cc_bcc et mail_quoted_reply sont installés. Poser le "
            "dossier du pont à côté de bf_email_management et relancer la "
            "montée." % (PONT, etat[0] if etat else "introuvable"))
