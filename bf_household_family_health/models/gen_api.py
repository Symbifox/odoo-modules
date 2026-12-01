"""À l'API externe, les gestes de la famille qui changent le titulaire des
fiches santé sont refusés.

Ces gestes vivent sur des modèles NON sensibles (l'enfant, le membre, le
départ), mais réécrivent en superutilisateur l'auteur des fiches de Healthy Fox
(``health.dependent._bf_changer_parents``) : le verrou de Gen, qui borne Gen
aux fiches dont la personne est titulaire, ne les voit pas. Par l'API externe
(le MCP de Gen, un script), ils sont donc refusés AVANT toute écriture, jeton
de tour ou non. L'écran et le téléphone de la personne ne changent pas.

* ``bf.household.child.write`` quand il touche le prénom ou un parent ;
* ``bf.household.child.action_swap_parents`` ;
* ``bf.household.member.action_remove`` (un ado ou un compte jamais utilisé) ;
* ``bf.household.leave.action_leave`` (quitter le foyer) ;
* ``bf.household.member.removal.action_schedule`` (un retrait que la tâche
  planifiée des départs applique plus tard).

Ce pont ne dépend pas de Gen : sans ``bf_claude_chat`` (son verrou marque les
appels de l'API externe), rien n'est refusé.
"""
from odoo.exceptions import AccessError

#: Les champs de l'enfant dont l'écriture réécrit les fiches santé.
CHAMPS_DU_TITULAIRE = frozenset({"name", "primary_parent_id", "second_parent_id"})


def api_externe(env):
    """Vrai pour un appel de l'API externe d'Odoo, tel que le voit le verrou de
    Gen. Faux sans Gen, en superutilisateur, à l'écran et au téléphone."""
    if env.su or "bf.gen.consent" not in env:
        return False
    try:
        from odoo.addons.bf_claude_chat.models.gen_sensitive import api_externe as par_gen
    except ImportError:
        return False
    return par_gen(env)


def refuser_a_l_api_externe(env):
    if api_externe(env):
        raise AccessError(env._(
            "Through the external API, the parents of a child and the members of the "
            "household do not change: this call is refused. Do it on screen."))
