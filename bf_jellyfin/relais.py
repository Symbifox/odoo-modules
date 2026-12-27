"""Le relais : le navigateur demande à Odoo, Odoo demande à Jellyfin.

🔴 Une vidéo relayée d'un trait occuperait un travailleur Odoo pendant toute la
lecture : le navigateur remplit son tampon, puis lit la connexion au rythme du
média. Dix écrans, dix travailleurs, et un média de plus de vingt minutes tué
par `limit_time_real`. Chaque réponse est donc BORNÉE : une plage ouverte
(`bytes=0-`) devient une plage de quelques mégaoctets, et le navigateur
demande la suite. C'est ce que fait déjà tout lecteur devant un serveur qui
répond par morceaux.

Tiré du module de salle d'attente, où deux relectures adverses l'ont
éprouvé : la salle d'attente et le lecteur des employés partagent ce code.
"""

import logging
import re

from werkzeug.wrappers import Response
from werkzeug.wsgi import ClosingIterator

_logger = logging.getLogger(__name__)

MORCEAU = 4 * 1024 * 1024
# 🔴 Borné en octets n'est borné en TEMPS que pour la vidéo : 4 Mio d'une piste
# à 128 kb/s, ce sont quatre minutes d'écoute pendant lesquelles le navigateur
# cesse de lire et le travailleur attend dans son écriture (relecture adverse
# du 2026-12-03). Le son reçoit 1 Mio, environ une minute au pire débit.
MORCEAU_SON = 1024 * 1024
IMAGE_MAX = 16 * 1024 * 1024
BLOC = 64 * 1024
# Chiffres ASCII, quinze au plus : `int()` lève au-delà de 4 300 chiffres (500
# sur une route publique) et `\d` accepte les chiffres arabes ou devanagari.
PLAGE = re.compile(r"^bytes=([0-9]{1,15})-([0-9]{0,15})$")
SUFFIXE = re.compile(r"^bytes=-([0-9]{1,15})$")
RANGE_NON_SATISFAISABLE = re.compile(r"^bytes \*/[0-9]{1,15}$")
CHEMINS = {
    "audio": ("/Audio/{}/stream", {"static": "true"}),
    "video": ("/Videos/{}/stream", {"static": "true"}),
    "image": ("/Items/{}/Images/Primary", {}),
}
ENTETES_RELAYES = ("Content-Type", "Content-Length", "Content-Range", "Accept-Ranges",
                   "Last-Modified", "ETag")


def plage_bornee(entete, morceau=MORCEAU):
    """La plage à demander à Jellyfin pour du son ou de la vidéo : TOUJOURS bornée.

    🔴 Sans plage, avec une plage illisible, plusieurs plages ou un suffixe
    trop long, la première version relayait le fichier ENTIER : dix requêtes
    sur un film tenaient les dix travailleurs (relecture
    adverse). Désormais : pas de plage ou illisible → le début du fichier ;
    plusieurs plages → la première ; suffixe → au plus MORCEAU octets.
    """
    texte = (entete or "").replace(" ", "")
    if "," in texte:
        texte = texte.split(",", 1)[0]
    suffixe = SUFFIXE.match(texte)
    if suffixe:
        return f"bytes=-{max(1, min(int(suffixe.group(1)), morceau))}"
    trouve = PLAGE.match(texte)
    if not trouve:
        return f"bytes=0-{morceau - 1}"
    debut = int(trouve.group(1))
    fin = trouve.group(2)
    plafond = debut + morceau - 1
    fin = min(int(fin), plafond) if fin else plafond
    if fin < debut:
        return f"bytes=0-{morceau - 1}"
    return f"bytes={debut}-{fin}"


def _limite(amont, plafond):
    """Les octets de Jellyfin, coupés à `plafond` quoi que dise la réponse.

    La connexion se referme dès le dernier octet ; le `ClosingIterator` qui
    l'enveloppe couvre l'autre cas, le client parti avant le premier.
    """
    envoye = 0
    try:
        for bloc in amont.iter_content(BLOC):
            reste = plafond - envoye
            if reste <= 0:
                break
            bloc = bloc[:reste]
            envoye += len(bloc)
            yield bloc
    finally:
        amont.close()


def relayer(serveur, genre, identifiant, plage, types_admis, contexte="", params=None):
    """La réponse à rendre au navigateur, ou None (l'appelant rend alors un 404).

    `genre` : "audio", "video" ou "image" ; `identifiant` : déjà validé par
    l'appelant (IDENTIFIANT), il entre dans un chemin d'URL. `plage` : l'en-tête
    Range du navigateur, borné ici. `types_admis` : les débuts de Content-Type
    acceptés. `contexte` : ce qui nomme l'appelant dans le journal.
    🔴 Jamais le corps ni les en-têtes d'une erreur de Jellyfin vers le
    navigateur : ils peuvent nommer le serveur, l'usager, un chemin de disque.
    """
    chemin, params_genre = CHEMINS[genre]
    params = dict(params_genre, **(params or {}))
    # Jamais de compression : `iter_content` décompresserait, et la longueur
    # relayée serait celle du corps compressé.
    entetes = {"Accept-Encoding": "identity"}
    plafond = {"image": IMAGE_MAX, "audio": MORCEAU_SON}.get(genre, MORCEAU)
    if genre != "image":
        entetes["Range"] = plage_bornee(plage, plafond)
    try:
        amont = serveur._get(chemin.format(identifiant), params=params, headers=entetes, stream=True)
    except Exception as erreur:  # noqa: BLE001 — le navigateur passe au suivant
        _logger.warning("%s : Jellyfin injoignable (%s)", contexte, type(erreur).__name__)
        return None
    if amont.status_code == 416 and genre != "image":
        # Plage hors du fichier (sonde de fin, fichier remplacé plus court) : un
        # 416 nu, pas un 404 qui ferait sauter la piste au lecteur.
        etendue = amont.headers.get("Content-Range") or ""
        amont.close()
        reponse = Response(b"", status=416)
        if RANGE_NON_SATISFAISABLE.match(etendue):
            reponse.headers["Content-Range"] = etendue
        return reponse
    type_contenu = (amont.headers.get("Content-Type") or "").lower()
    longueur = amont.headers.get("Content-Length") or ""
    trop_long = not longueur.isdigit() or int(longueur) > plafond
    # Un mandataire devant Jellyfin qui compresse malgré `identity` : le corps
    # décompressé ne ferait plus la longueur annoncée.
    compresse = (amont.headers.get("Content-Encoding") or "identity").lower() != "identity"
    if (amont.status_code not in (200, 206) or not type_contenu.startswith(tuple(types_admis))
            or trop_long or compresse):
        _logger.warning("%s : Jellyfin rend %s (%s, %s octets)", contexte,
                        amont.status_code, type_contenu or "sans type", longueur or "?")
        amont.close()
        return None

    # ClosingIterator plutôt qu'un `finally` dans un générateur : un générateur
    # fermé avant son premier pas (client parti) ne joue pas son `finally`, et
    # la connexion vers Jellyfin attendait le ramasse-miettes.
    corps = ClosingIterator(_limite(amont, plafond), [amont.close])
    reponse = Response(corps, status=amont.status_code, direct_passthrough=True)
    for nom in ENTETES_RELAYES:
        if amont.headers.get(nom):
            reponse.headers[nom] = amont.headers[nom]
    reponse.headers["X-Content-Type-Options"] = "nosniff"
    # Un SVG relayé ne doit rien pouvoir exécuter sous l'origine d'Odoo.
    reponse.headers["Content-Security-Policy"] = "default-src 'none'; sandbox"
    return reponse
