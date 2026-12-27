"""18.0.1.2.0 : refuser la montée si le registre est trop vieux.

Le code de cette version appelle des méthodes de `privacy.consent` que
`privacy_consent` n'offre que depuis sa 18.0.6.5.0. Monté sur un registre plus
ancien, le module s'installerait sans erreur, puis lèverait à l'usage :
la fiche de toute rencontre lit `_privacy_standing_refusals`.
La montée est donc refusée ICI, avant toute écriture de CE module, avec la
raison. Un module monté plus tôt dans la même passe reste monté : Odoo valide
sa transaction module par module.

Le contrôle porte sur les MÉTHODES, pas sur un numéro de version : c'est le
code du registre chargé (celui du disque) qui est interrogé, un numéro seul ne
dirait rien d'une copie retouchée. Un script `pre` est joué après le
chargement des dépendances du module : `privacy.consent` est donc déjà là.
"""

from odoo.modules.registry import Registry

MODULE = "bf_calendar_privacy"
# Ce que le code de cette version appelle sur `privacy.consent`.
REQUISES = (
    "_privacy_standing_refusals",
    "_privacy_latest_decisions",
    "_privacy_grant_implied",
    "_privacy_decision_date",
)


def methodes_absentes(modele):
    """Les méthodes requises que cette classe de modèle n'offre pas."""
    return [nom for nom in REQUISES if not callable(getattr(modele, nom, None))]


def migrate(cr, version):
    modele = Registry(cr.dbname).models.get("privacy.consent")
    absentes = list(REQUISES) if modele is None else methodes_absentes(modele)
    if absentes:
        raise RuntimeError(
            "%s : montée refusée avant toute écriture de ce module. Le module privacy_consent "
            "sur le disque est trop ancien pour cette version : privacy.consent "
            "n'offre pas %s. Poser d'abord privacy_consent 18.0.6.5.0 ou plus "
            "récent, puis rejouer la montée." % (MODULE, ", ".join(absentes)))
