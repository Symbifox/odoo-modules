"""La société d'un fil, d'un message, d'une
pièce MMS ou d'un rattachement suit sa ligne ; elle ne s'écrit pas à la main.

Le champ est calculé (ou lié) et stocké : l'ORM l'écrit quand même si on le lui
donne (create, write). Un ``default_company_id`` du contexte, lui, ne l'écrit
pas (Odoo 18 recalcule le champ ; mesuré par l'essai
test_la_societe_ne_s_ecrit_pas_hors_mode_sudo). Un usager
mettait ainsi une société qu'il n'a pas, ou cachait à la propriétaire d'une
ligne partagée ses propres messages. Hors mode sudo, on le refuse ; la société
se change sur la ligne, par un gestionnaire SMS, et tout ce qui en dépend suit
par l'ORM.

La garde lit ``env.su``, le MODE SUDO, et
non l'identité du superutilisateur. Tout ``sudo()`` passe : webhook, ingestion,
envoi, livraison locale, migration, mais aussi n'importe quel code qui
écrirait en sudo une valeur venue d'un usager (aucun chemin du module ne le
fait aujourd'hui). Un tel ``sudo().write({"company_id": ...})`` désalignerait
la société de sa ligne.
"""

from odoo.exceptions import AccessError

CHAMP = "company_id"


def refuser_la_societe(records, vals_list):
    """Lève si, hors mode sudo (``env.su``), une écriture donne ``company_id``."""
    if records.env.su:
        return
    if any(CHAMP in vals for vals in vals_list):
        raise AccessError(records.env._(
            "The company of a conversation, a message, an MMS attachment or a "
            "link follows its line: change the company on the line."))

