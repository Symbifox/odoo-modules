"""18.0.1.4.2 : le coffre passe de live_vault_url à vault_url.

live_vault_url devient un champ lié (related) à vault_url de bf_policy
18.0.2.15.1 : sans cette recopie, la fiche montrerait un coffre vide et la clé
live cesserait de préconfigurer Bitwarden.

Idempotente : ne copie que vers un vault_url vide, et ne fait rien si l'ancienne
colonne n'existe pas (base neuve) ou ne porte rien. La colonne live_vault_url
est laissée en place (Odoo ne retire pas la colonne d'un champ devenu non
stocké) : un retour à 18.0.1.4.1 retrouve sa valeur.

Lancée avant le chargement des modèles de ce module : si bf_policy n'a pas
encore créé vault_url (montée de ce seul module), on la crée ici, du même type
que l'ORM la créerait (varchar), pour ne pas perdre la recopie.
"""
import logging

_logger = logging.getLogger(__name__)


def _column_exists(cr, table, column):
    cr.execute(
        "SELECT 1 FROM information_schema.columns "
        "WHERE table_name = %s AND column_name = %s",
        (table, column))
    return bool(cr.fetchone())


def migrate(cr, version):
    if not version:
        return
    if not _column_exists(cr, "bf_policy_org", "live_vault_url"):
        return
    if not _column_exists(cr, "bf_policy_org", "vault_url"):
        cr.execute("ALTER TABLE bf_policy_org ADD COLUMN vault_url varchar")
    cr.execute(
        "UPDATE bf_policy_org SET vault_url = btrim(live_vault_url) "
        "WHERE coalesce(btrim(vault_url), '') = '' "
        "AND coalesce(btrim(live_vault_url), '') <> ''")
    _logger.info(
        "bf_policy_live 18.0.1.4.2 : %s coffre(s) recopie(s) de live_vault_url "
        "vers vault_url", cr.rowcount)
