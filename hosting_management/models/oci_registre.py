# -*- coding: utf-8 -*-
"""Lire ce qu'une image publiee dit d'elle-meme, SANS la tirer.

🔴 Pourquoi ce fichier existe. Une chaine d'images peut rester gelee des
semaines : ses republications echouent, et RIEN ne le dit. Le seul juge etait
`systemctl show`, qui repond
`Result=success` des que l'unite est dechargee, et `is-enabled`, qui repond
`enabled` d'une minuterie arretee. Le temoin devait donc se poser ailleurs : sur
l'ARTEFACT que la chaine produit, et depuis une machine qui ne doit rien a elle.

⚠️ Une image de systeme pese plusieurs gigaoctets : la tirer pour la dater serait absurde. Le
registre sert la date et les etiquettes dans son blob de configuration, quelques
kilo-octets, et les paquets GHCR sont PUBLICS en lecture — aucun secret n'entre
ici, par construction.

🔴 **Le contrat de ce module, et il a ete casse une fois.** `lire_image_publiee`
rend un enregistrement PROPRE — un `datetime` naif en UTC, des chaines — ou leve
`ImageIllisible`, et JAMAIS rien d'autre. La premiere version se contentait de
tronquer la fraction de l'horodatage et de le rendre tel quel : un `created` au
format de `time.Time.String()` de Go, un `"unknown"`, un fuseau nomme, un mois
13, ou une etiquette de revision servie comme un NOMBRE faisaient lever
`ValueError` ou `TypeError` chez l'appelant, hors de son filet par reference —
donc la passe de sante entiere mourait, pour toutes les fiches du
parc, a chaque minute. Le registre ne valide
pas ce blob : GHCR sert les octets qu'on y a pousses. Tout ce qui en sort est
donc verifie ICI, et converti ICI.
"""

import json
import re
from datetime import datetime, timezone

# Les types de media qu'un registre peut servir pour « latest » : index OCI,
# liste de manifestes Docker, ou manifeste simple. Les trois sont demandes
# ensemble, sinon le registre sert un v1 schema historique.
ACCEPT_MANIFESTE = (
    "application/vnd.oci.image.index.v1+json, "
    "application/vnd.docker.distribution.manifest.list.v2+json, "
    "application/vnd.oci.image.manifest.v1+json, "
    "application/vnd.docker.distribution.manifest.v2+json"
)

# ⚠️ Seul ghcr.io est lu. Un registre inconnu est REFUSE au lieu d'etre tente a
# moitie : une lecture qui echoue toujours vaudrait un temoin toujours muet.
HOTE = "ghcr.io"

# `created` d'un blob de configuration OCI porte jusqu'a NEUF chiffres de
# fraction (nanosecondes, podman/bluebuild). `datetime.fromisoformat` en accepte
# trois ou six : au-dela elle leve. On tronque a six.
_FRACTION = re.compile(r"\.(\d{1,9})")

# ⚠️ Delai PAR REQUETE, et il y en a jusqu'a quatre par image. Mesure reelle sur
# GHCR : 0,09 s pour le jeton, 0,13 s pour l'index, 0,19 s pour le manifeste,
# 0,35 s pour le blob — la chaine complete tient en 0,70 a 0,76 s. Cinq secondes
# laissent donc plus de dix fois la marge observee, et bornent le pire cas d'une
# panne lente du registre a vingt secondes par image dans un cron qui bat a la
# minute.
DELAI_S = 5


class ImageIllisible(ValueError):
    """Le registre n'a pas rendu ce qu'il faut pour dater l'image.

    ⚠️ C'est la SEULE levee que ce module promet a son appelant. Tout ce qui
    vient du reseau ou du JSON d'un tiers est rattrape et retraduit ici.
    """


def _objet(valeur, quoi):
    """Exiger un objet JSON, et le dire quand ce n'en est pas un."""
    if not isinstance(valeur, dict):
        raise ImageIllisible(
            "%s is not a JSON object but a %s" % (quoi, type(valeur).__name__))
    return valeur


def normaliser_horodatage(brut):
    """Rendre un `datetime` NAIF en UTC a partir de ce que le registre sert.

    🔴 Leve `ImageIllisible` sur tout ce qui ne se lit pas comme une date. Un
    horodatage suppose, ou rendu tel quel a un appelant qui le parsera plus
    loin, est exactement ce qui reste vert et faux pendant des semaines —
    puis ce qui a failli tuer la passe de sante du parc entier.
    """
    if not brut:
        raise ImageIllisible("the image declares no build date")
    if not isinstance(brut, str):
        raise ImageIllisible(
            "the build date is a %s, not a string" % type(brut).__name__)
    texte = _FRACTION.sub(lambda m: "." + m.group(1)[:6], brut.strip(), count=1)
    if texte.endswith("Z"):
        texte = texte[:-1] + "+00:00"
    try:
        quand = datetime.fromisoformat(texte)
    except ValueError as exc:
        raise ImageIllisible(
            "unreadable build date %r (%s)" % (brut[:60], exc)) from exc
    if quand.tzinfo is not None:
        quand = quand.astimezone(timezone.utc).replace(tzinfo=None)
    # ⚠️ Une date qui n'a pas de sens pour une image de conteneur se refuse
    # ICI : plus loin, elle ne serait qu'un age aberrant a interpreter.
    if not 2000 <= quand.year <= 2100:
        raise ImageIllisible("absurd build date %r" % brut[:60])
    return quand


def decouper_reference(reference):
    """`ghcr.io/proprio/nom:etiquette` -> (chemin, etiquette)."""
    if not isinstance(reference, str):
        raise ImageIllisible(
            "the image reference is a %s, not a string" % type(reference).__name__)
    ref = reference.strip()
    if not ref:
        raise ImageIllisible("empty image reference")
    if "@" in ref:
        # Une reference par digest est FIGEE : la dater ne dirait rien de ce que
        # la chaine publie aujourd'hui. On refuse plutot que de mesurer a cote.
        raise ImageIllisible("a digest reference is pinned: nothing to measure")
    if not ref.startswith(HOTE + "/"):
        raise ImageIllisible("only %s is read, not %r" % (HOTE, ref[:60]))
    reste = ref[len(HOTE) + 1:]
    if ":" in reste:
        chemin, etiquette = reste.rsplit(":", 1)
    else:
        chemin, etiquette = reste, "latest"
    if "/" not in chemin or not etiquette:
        raise ImageIllisible("unreadable image reference %r" % ref[:60])
    return chemin, etiquette


def _lire_json(requests_mod, url, quoi, **kw):
    """Un GET dont la reponse est un objet JSON, ou `ImageIllisible`."""
    rep = requests_mod.get(url, timeout=DELAI_S, **kw)
    code = getattr(rep, "status_code", None)
    if code in (401, 403):
        # ⚠️ GHCR refuse le JETON, pas le manifeste, quand le paquet n'existe
        # pas ou n'est pas public : le code est 403, jamais 404. Dire « refus
        # de jeton » enverrait chercher une panne d'authentification la ou il
        # n'y a qu'un nom mal ecrit.
        raise ImageIllisible("unknown or non-public package (HTTP %s)" % code)
    if code != 200:
        raise ImageIllisible("%s is unreadable (HTTP %s)" % (quoi, code))
    try:
        charge = rep.json()
    except (ValueError, json.JSONDecodeError) as exc:
        raise ImageIllisible("%s is not JSON: %s" % (quoi, exc)) from exc
    except Exception as exc:  # noqa: BLE001 — la forme de `rep` vient d'un tiers
        raise ImageIllisible("%s could not be decoded: %s" % (quoi, exc)) from exc
    return _objet(charge, quoi)


def lire_image_publiee(requests_mod, reference, architecture="amd64"):
    """Rendre {reference, created, revision, version, base} d'une image publiee.

    `created` est un `datetime` NAIF en UTC ; les trois autres sont des chaines.
    Leve ``ImageIllisible`` — et rien d'autre — des que le registre ne rend pas
    ce qu'il faut. ⚠️ Jamais de repli sur une valeur par defaut : un horodatage
    suppose est exactement ce qui reste vert et faux pendant des semaines.
    """
    chemin, etiquette = decouper_reference(reference)
    base = "https://%s/v2/%s" % (HOTE, chemin)

    jetons = _lire_json(
        requests_mod, "https://%s/token" % HOTE, "the read token",
        params={"scope": "repository:%s:pull" % chemin, "service": HOTE})
    jeton = jetons.get("token")
    if not jeton or not isinstance(jeton, str):
        raise ImageIllisible("the registry returned no usable read token")
    entetes = {"Authorization": "Bearer %s" % jeton, "Accept": ACCEPT_MANIFESTE}

    manifeste = _lire_json(
        requests_mod, "%s/manifests/%s" % (base, etiquette),
        "tag %s" % etiquette, headers=entetes)

    # Un index renvoie a un manifeste par plateforme : descendre sur la notre.
    plateformes = manifeste.get("manifests")
    if plateformes:
        if not isinstance(plateformes, list):
            raise ImageIllisible(
                "tag %s lists its platforms as a %s"
                % (etiquette, type(plateformes).__name__))
        digest = None
        for entree in plateformes:
            if not isinstance(entree, dict):
                continue
            plate = entree.get("platform")
            if not isinstance(plate, dict):
                continue
            if (plate.get("architecture") == architecture
                    and plate.get("os") == "linux"):
                digest = entree.get("digest")
                break
        if not digest or not isinstance(digest, str):
            raise ImageIllisible(
                "tag %s declares no linux/%s image" % (etiquette, architecture))
        manifeste = _lire_json(
            requests_mod, "%s/manifests/%s" % (base, digest),
            "the linux/%s manifest" % architecture, headers=entetes)

    config = _objet(manifeste.get("config"), "the manifest configuration")
    digest_conf = config.get("digest")
    if not digest_conf or not isinstance(digest_conf, str):
        raise ImageIllisible("the manifest carries no configuration digest")

    blob = _lire_json(
        requests_mod, "%s/blobs/%s" % (base, digest_conf),
        "the configuration blob", headers=entetes)

    # ⚠️ `str()` sur chaque etiquette : elles viennent d'un JSON qu'on ne
    # controle pas, et une revision servie comme un NOMBRE faisait lever
    # `TypeError: 'int' object is not subscriptable` chez l'appelant qui la
    # tronque — hors de son filet, donc fatal a la passe entiere.
    # ⚠️ La DERNIERE descente, et elle manquait son `_objet()` : un `config`
    # servi comme chaine, liste ou nombre rendait `AttributeError`, hors du
    # contrat que ce module promet. Un `config` absent ou falsy, lui, est
    # legitime — une image peut n'avoir aucune etiquette.
    config_blob = blob.get("config")
    if config_blob:
        config_blob = _objet(config_blob, "the configuration blob's config")
    etiquettes = (config_blob or {}).get("Labels")
    etiquettes = etiquettes if isinstance(etiquettes, dict) else {}

    def dit(cle):
        valeur = etiquettes.get(cle)
        return "" if valeur is None else str(valeur)

    return {
        "reference": reference,
        "created": normaliser_horodatage(blob.get("created")),
        "revision": dit("org.opencontainers.image.revision"),
        "version": dit("org.opencontainers.image.version"),
        "base": dit("org.opencontainers.image.base.name"),
    }
