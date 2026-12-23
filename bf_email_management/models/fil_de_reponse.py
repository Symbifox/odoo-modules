"""Le fil d'une réponse : les Message-ID qu'elle cite.

Le cœur d'Odoo 18 ne pose JAMAIS d'``In-Reply-To``. Son ``References`` est fait
des derniers messages de la fiche où l'on poste (``_notify_by_email_get_base_mail_values``),
pas du courriel auquel on répond. Une réponse postée sur la fiche d'un contact
citait donc d'autres échanges du dossier, et Gmail la rangeait dans une nouvelle
conversation : vu sur une base réelle, où des réponses à un client sortaient du
fil de ses propres courriels.

Le fil voyage dans le champ ``mail.message.bf_references_reponse`` (une chaîne,
du plus ancien au plus récent, le dernier étant le message répondu), et non dans
le contexte : ``mail_post_defer`` reporte la notification de trente secondes et
le cron la rejoue SANS le contexte de l'envoi.

Module de fonctions pures, sans modèle : rien à inscrire dans ``models/__init__``.
"""
import re

#: Un Message-ID qu'on recopie dans un en-tête : entre chevrons, sans espace,
#: sans retour de ligne, sans chevron de plus. Ce qui ne passe pas est écarté :
#: la chaîne vient d'en-têtes REÇUS, donc de l'extérieur.
#: ASCII imprimable seulement : un Message-ID non ASCII serait encodé (RFC 2047)
#: dans l'en-tête et ne désignerait plus rien.
MESSAGE_ID_SUR = re.compile(r"<[\x21-\x3b\x3d\x3f-\x7e]{1,250}>")

#: Combien de Message-ID la chaîne garde. La RFC 5322 n'en fixe pas ; Odoo en lit
#: 32 à l'arrivée. On garde la racine et les plus proches, comme Thunderbird.
CHAINE_MAX = 20

#: Et en caractères. 🔴 Odoo ne replie JAMAIS `References` ni `In-Reply-To`
#: (`ir_mail_server`, `_noFoldPolicy`) : la ligne doit tenir sous les 998
#: caractères de la RFC 5322 (§2.1.1), avec « References: » et le propre
#: Message-ID du message, que `mail.thread` ajoute en queue. Au-delà, un relais
#: coupe la ligne au milieu d'un identifiant, et la signature DKIM tombe.
CHAINE_CAR = 850


def ids_surs(texte):
    """Les Message-ID sûrs de ``texte``, dans l'ordre, sans doublon."""
    vus, sortie = set(), []
    for mid in MESSAGE_ID_SUR.findall(texte or ""):
        if mid not in vus:
            vus.add(mid)
            sortie.append(mid)
    return sortie


def borner(ids, max_ids=CHAINE_MAX, max_car=CHAINE_CAR):
    """La racine et les plus proches, dans les deux bornes.

    Le DERNIER (le courriel répondu, futur In-Reply-To) est toujours gardé :
    s'il ne tient pas avec la racine, il reste seul.
    """
    ids = list(ids)
    if len(ids) <= 1:
        return ids
    racine, dernier = ids[0], ids[-1]
    if len(racine) + 1 + len(dernier) > max_car:
        return [dernier]
    garde, longueur = [dernier], len(racine) + 1 + len(dernier)
    for mid in reversed(ids[1:-1]):
        if len(garde) + 2 > max_ids or longueur + 1 + len(mid) > max_car:
            break
        garde.append(mid)
        longueur += 1 + len(mid)
    return [racine, *reversed(garde)]
