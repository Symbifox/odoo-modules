"""Aide des essais d'avant 18.0.1.28.0.

Depuis la 18.0.1.28.0, un message SANS fichier n'arrive plus en clair à
l'assistant d'envoi : le navigateur le chiffre et n'envoie que le chiffré, plus
la clé dans le contexte de l'appel quand Odoo doit envoyer le lien complet. Les
essais d'avant composaient leur « message seul » en clair ; cette aide le
chiffre comme le ferait le navigateur, pour que ces essais continuent de
mesurer ce qu'ils mesuraient (droits, marque, quota, audience…).

Un message accompagné de fichiers reste en clair, comme avant : l'aide n'y
touche pas.
"""
from ..models import zk


def as_browser(model, vals):
    """``(model, vals)`` tels que le navigateur les enverrait."""
    vals = dict(vals)
    # Comme le navigateur : un message vide ou fait d'espaces ne se chiffre pas.
    if (vals.get("message") or "").strip() and not vals.get("attachment_ids"):
        ciphertext, key = zk.seal(vals.pop("message"))
        vals["zk_ciphertext"] = ciphertext
        model = model.with_context(st_zk_key=key)
    return model, vals
