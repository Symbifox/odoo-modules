"""À l'installation du pont : si Gen porte déjà le verrou, les conversations
déjà rattachées à une fiche que le pont rend sensible (carte d'urgence, lien de
la gardienne) deviennent privées.

Gen calcule la portée d'une conversation à sa création seulement (elle ne
dépend que de `res_model`) : posé après Gen, le pont laissait ces
conversations lisibles par l'administration. Même geste que
`bf_health/migrations/18.0.2.5.0/end-migrate.py`.
"""
import logging

_logger = logging.getLogger(__name__)


def rafraichir_les_conversations_de_gen(env):
    """Rend le nombre de conversations rendues privées, ou None sans Gen."""
    if "claude.chat.session" not in env:
        return None
    Session = env["claude.chat.session"]
    if not hasattr(Session, "_bf_gen_rafraichir_portees"):
        return None  # Gen sans verrou : sa propre montée s'en chargera
    n = Session.sudo()._bf_gen_rafraichir_portees()
    _logger.info("bf_household_family_health : %s conversation(s) Gen sur une carte d'urgence "
                 "ou un lien rendue(s) privée(s)", n)
    return n


def post_init_hook(env):
    rafraichir_les_conversations_de_gen(env)
