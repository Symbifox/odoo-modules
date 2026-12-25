from . import models


def uninstall_hook(env):
    """Sans ce module, ses règles globales disparaissent et un canal d'équipe redevient
    lisible par tout le groupe autorisé (les internes), historique compris. On les
    archive et on les réserve aux administrateurs."""
    canaux = env["discuss.channel"].sudo().with_context(active_test=False).search(
        [("bf_equipe_source", "!=", False)])
    sous_fils = env["discuss.channel"].sudo().with_context(active_test=False).search(
        [("parent_channel_id", "in", canaux.ids)])
    canaux.write({"active": False, "group_public_id": env.ref("base.group_system").id})
    # Un fil n'a jamais de groupe à lui (contrainte du cœur `sub_channel_no_group_public_id`) :
    # il suit celui de son parent.
    sous_fils.write({"active": False})
