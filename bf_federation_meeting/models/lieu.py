"""Le lieu et le lien de visio d'une rencontre, tels qu'ils voyagent.

`bf_meeting` 18.0.3.77.0 range le lien de visio à part du lieu. La carte, elle,
garde son unique clé `location` : un pair encore en 3.76.1 la lit telle quelle.
Le lien y voyage donc REPLIÉ (« Salle 3 — https://… », ou l'adresse seule), et
un pair qui a le champ le déplie à la réception.

Tout passe par `"videocall_location" in model._fields` : ce module peut tourner
sur une base dont `bf_meeting` n'a pas encore le champ.
"""

import re

_URL_SEULE = re.compile(r"""^https?://[^\s<>"'`]+$""", re.IGNORECASE)
SEPARATEUR = " — "


def _a_le_champ(model):
    return "videocall_location" in model._fields


def _queue(lieu):
    """L'adresse repliée au bout d'un lieu (« Salle 3 — https://… »), ou ''."""
    if SEPARATEUR not in lieu:
        return ''
    queue = lieu.rsplit(SEPARATEUR, 1)[1].strip()
    return queue if _URL_SEULE.match(queue) else ''


def lieu_carte(record):
    """Le lieu qui part dans la carte : le lien de visio replié dedans."""
    lieu = (record.location or "").strip()
    lien = (record.videocall_location or "").strip() if _a_le_champ(record) else ""
    # Pas une sous-chaîne : « …/room12 » au lieu ne contient pas le lien « …/room1 ».
    if not lien or lieu == lien or _queue(lieu) == lien:
        return lieu
    return f"{lieu}{SEPARATEUR}{lien}" if lieu else lien


def lieu_recu(model, valeur):
    """Les valeurs d'un miroir pour le lieu reçu d'une carte.

    Les DEUX champs sont écrits : le miroir reflète la carte, et un lien retiré
    chez l'émetteur doit disparaître chez le pair.
    """
    valeur = (valeur or "").strip()
    if not _a_le_champ(model):
        return {"location": valeur}
    if _URL_SEULE.match(valeur):
        return {"location": False, "videocall_location": valeur}
    if SEPARATEUR in valeur:
        lieu, lien = valeur.rsplit(SEPARATEUR, 1)
        if _URL_SEULE.match(lien.strip()):
            return {"location": lieu.strip() or False, "videocall_location": lien.strip()}
    return {"location": valeur or False, "videocall_location": False}
