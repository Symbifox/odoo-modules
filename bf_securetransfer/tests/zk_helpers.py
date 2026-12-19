"""Aide des essais d'avant 18.0.1.28.0.

Depuis la 18.0.1.28.0, un message SANS fichier n'arrive plus en clair à
l'assistant d'envoi : le navigateur le chiffre et n'envoie que le chiffré, plus
la clé dans le contexte de l'appel quand Odoo doit envoyer le lien complet. Les
essais d'avant composaient leur « message seul » en clair ; cette aide le
chiffre comme le ferait le navigateur, pour que ces essais continuent de
mesurer ce qu'ils mesuraient (droits, marque, quota, audience…).

Un message accompagné de fichiers reste en clair, comme avant : l'aide n'y
touche pas.

Depuis la 18.0.1.29.0, l'assistant n'accepte plus que les copies téléversées
par l'usager lui-même (`composer_copies_only`). Les essais créent leurs pièces
en superusager avant de savoir qui enverra ; `televerse_par` les rend à
l'usager, comme le widget de téléversement les aurait créées.
"""
from ..models import zk


def televerse_par(user, commands):
    """Les pièces des commandes ``(6, 0, ids)`` deviennent celles de ``user``,
    comme si son navigateur les avait téléversées ; rend les commandes."""
    ids = [i for cmd in commands or [] if cmd[0] == 6 for i in cmd[2]]
    if ids:
        user.env.cr.execute(
            "UPDATE ir_attachment SET create_uid = %s WHERE id IN %s",
            (user.id, tuple(ids)))
        user.env["ir.attachment"].invalidate_model(["create_uid"])
    return commands


def as_browser(model, vals):
    """``(model, vals)`` tels que le navigateur les enverrait."""
    vals = dict(vals)
    televerse_par(model.env.user, vals.get("attachment_ids"))
    # Comme le navigateur : un message vide ou fait d'espaces ne se chiffre pas.
    if (vals.get("message") or "").strip() and not vals.get("attachment_ids") \
            and not vals.get("origin_attachment_ids"):
        ciphertext, key = zk.seal(vals.pop("message"))
        vals["zk_ciphertext"] = ciphertext
        model = model.with_context(st_zk_key=key)
    return model, vals
