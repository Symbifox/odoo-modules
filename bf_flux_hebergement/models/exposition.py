# -*- coding: utf-8 -*-
"""L'exposition d'un élément de veille à notre pile.

Une CVE ou un avis de sécurité nomme un logiciel, parfois des versions. On
croise ce nom avec les logiciels d'Hébergement (nom, code long, image Docker,
composants déclarés) et les services qui tournent vraiment (état actif ou à
déconnecter), puis la version installée de chaque service avec ce que le
texte dit des versions touchées :

* **touché** : au moins un service actif a une version dans la plage touchée ;
* **possible** : un service actif porte le logiciel, mais le texte ne permet pas
  de trancher (pas de version, ou version installée inconnue) ;
* **corrigé** : tous les services actifs ont une version au-delà du correctif ;
* **retiré** : le logiciel est connu, mais plus aucun service ne le fait tourner ;
* **hors pile** : aucun de nos logiciels n'est nommé.

Un **produit voisin** porte notre nom dans le sien (« NGINX Unit » pour nginx,
« ONLYOFFICE Workspace » pour OnlyOffice Docs). Ses noms sont retirés du texte
avant qu'on y cherche le nôtre : si le nôtre n'y figure plus, l'avis ne nous
nomme pas ; s'il y figure encore, le logiciel est au plus « possible », jamais
« touché » (l'avis parle peut-être de l'autre produit). Sauf quand le TITRE
nomme le voisin sans nous nommer et que le texte ne nous trouve que par un
composant : l'avis porte alors sur le voisin, et ce que son corps dit du nginx
que NGINX Gateway Fabric embarque ne nous vise pas. Hors pile. Un corps qui
nomme notre logiciel lui-même est toujours lu.

C'est une lecture déterministe, faite en Python : elle se relit et se
corrige. Gen la reçoit avec l'élément et s'en sert pour sa note ; il ne la
remplace pas.
"""
import re
import unicodedata

NIVEAUX = ["touche", "possible", "corrige", "retire", "hors_pile"]
RANG = {n: i for i, n in enumerate(NIVEAUX)}

# Segments d'une image Docker qui ne nomment pas un logiciel.
SEGMENTS_GENERIQUES = {
    "server", "app", "web", "backend", "frontend", "docker", "release", "core",
    "latest", "stable", "community", "official", "library", "ghcr.io", "docker.io",
    "quay.io", "image", "images", "service", "worker",
}
# Un segment d'image Docker plus court est un sigle d'éditeur ; un nom de
# logiciel, lui, peut faire trois signes (« n8n »).
NOM_MIN = 4
NOM_LOGICIEL_MIN = 3

_VERSION = r"v?(\d+(?:\.\d+){1,3})"
# Une version suivie d'une autre (« versions A, B et C ») n'est pas une borne :
# lue seule, A rendait « corrigé » une version touchée de la branche de C. Sans
# borne, le verdict reste « possible ». `(?!\.?\d)` empêche le moteur de se
# rabattre sur un préfixe (« 8.3 » dans « 8.3.38, … »). Une branche citée
# ensuite (« avant 6.1.14 et 6.2.x avant 6.2.7 ») n'est pas une liste.
_PAS_UNE_LISTE = r"(?!\.?\d)(?!\s*(?:,|\band\b|\bor\b|\bet\b|\bou\b)\s*v?\d+(?:\.\d+){1,3}(?![.\dx]))"
# (motif, sens) : « avant » = la version citée est la première corrigée ;
# « jusqu'à » = la dernière touchée.
BORNES = [
    (re.compile(r"(?:before|prior to|avant(?: la)?|ant[ée]rieures? [àa](?: la)?|<)\s*(?:versions?\s*)?" + _VERSION + _PAS_UNE_LISTE, re.I), "avant"),
    (re.compile(r"(?:fixed in|corrig[ée]e?s? (?:dans|en)|patched in|upgrade to|mettre [àa] jour vers)\s*(?:la\s+)?(?:version\s*)?" + _VERSION + _PAS_UNE_LISTE, re.I), "avant"),
    (re.compile(r"(?:through|up to|jusqu'[àa](?: la)?|<=)\s*(?:version\s*)?" + _VERSION + _PAS_UNE_LISTE, re.I), "jusqua"),
    (re.compile(_VERSION + r"\s*(?:and|or|et)\s*(?:earlier|older|below|ant[ée]rieures?)", re.I), "jusqua"),
]


def plat(texte):
    texte = unicodedata.normalize("NFD", texte or "")
    return "".join(c for c in texte if unicodedata.category(c) != "Mn").lower()


def version_tuple(texte):
    """La version en tête d'une étiquette : « 18.0-20260630 » → (18, 0, 20260630),
    « 7.2.4-alpine3.19 » → (7, 2, 4), « v2.38.2 » → (2, 38, 2) ; rien → None.

    Le suffixe d'une image (« -alpine3.19 ») n'est pas une version : lu comme
    un quatrième nombre, il faisait passer 7.2.4 pour plus récente que 7.2.4.
    La date d'une étiquette Odoo (« 18.0-AAAAMMJJ ») est gardée : c'est sa version.
    """
    m = re.match(r"\D*?(\d+(?:\.\d+){0,3})(?:-(\d{8}))?(?!\d)", (texte or "").strip())
    if not m:
        return None
    nombres = [int(n) for n in m.group(1).split(".")]
    if m.group(2):
        nombres.append(int(m.group(2)))
    return tuple(nombres)


def bornes(texte):
    """[(sens, tuple de version)] lues dans le texte."""
    sortie = []
    for motif, sens in BORNES:
        for m in motif.finditer(texte or ""):
            v = version_tuple(m.group(1))
            if v and (sens, v) not in sortie:
                sortie.append((sens, v))
    return sortie


def verdict_version(installee, lues, branche_exigee=False):
    """'touche', 'corrige' ou None (indécidable) pour UNE version installée.

    Plusieurs bornes (« avant 6.1.14, et 6.2.x avant 6.2.7 ») : on ne garde que
    celles de la même branche majeure quand il y en a, sinon toutes.

    `branche_exigee` : sans borne de la même branche majeure, rien à dire. Pour
    un composant nommé par un alias, une borne d'une autre branche vise souvent
    un autre produit du même éditeur (« PostgreSQL : psqlODBC jusqu'à 18.00 »
    n'est pas le serveur PostgreSQL 15).
    """
    if not installee or not lues:
        return None
    meme_branche = [b for b in lues if b[1][0] == installee[0]]
    if branche_exigee and not meme_branche:
        return None
    if meme_branche:
        # Plus précis encore : même majeure et même mineure.
        meme_mineure = [b for b in meme_branche if b[1][:2] == installee[:2]]
        lues = meme_mineure or meme_branche
    elif len({b[1][0] for b in lues}) > 1:
        # Les bornes visent d'autres branches que la nôtre : rien à dire.
        return None
    for sens, v in lues:
        n = max(len(v), len(installee))
        v_n, i_n = v + (0,) * (n - len(v)), installee + (0,) * (n - len(installee))
        if (sens == "avant" and i_n < v_n) or (sens == "jusqua" and i_n <= v_n):
            return "touche"
    return "corrige"


def motif_nom(nom):
    """Le nom cherché comme un mot entier, sans égard aux accents ni à la casse."""
    return re.compile(r"(?<![\w-])" + re.escape(plat(nom)) + r"(?![\w-])")


def motif_voisin(nom):
    """Le nom d'un produit voisin, cherché comme une suite de mots entiers :
    « NGINX Unit » trouve aussi « nginx-unit » et « nginx  unit »."""
    mots = plat(nom).split()
    if not mots:
        return None
    return re.compile(r"(?<![\w-])" + r"[\s_-]+".join(re.escape(m) for m in mots) + r"(?![\w-])")


def retirer_voisins(texte, voisins):
    """(texte sans les noms voisins, [noms voisins trouvés]).

    Un produit voisin porte notre nom dans le sien (« NGINX Unit » pour nginx,
    « ONLYOFFICE Workspace » pour OnlyOffice Docs). On le retire du texte avant
    d'y chercher le nôtre : ce qui reste dit si l'avis nous nomme AILLEURS.
    Le plus long d'abord : « ONLYOFFICE Workspace Server » avant « ONLYOFFICE
    Workspace »."""
    trouves = []
    for nom, motif in sorted(voisins, key=lambda v: -len(v[0])):
        texte, n = motif.subn(" ", texte)
        if n:
            trouves.append(nom)
    return texte, trouves


def titre_du_voisin(titre, voisins, motifs):
    """Vrai si le titre nomme un produit voisin et, ce voisin retiré, aucun de
    nos noms : l'avis porte sur le voisin. Son corps peut alors parler de notre
    composant (« the NGINX proxy process » d'une CVE de NGINX Gateway Fabric) sans
    que l'avis nous vise : il est hors pile.

    `titre` est déjà aplati ; `motifs` = nos noms et nos alias. Un titre sans
    voisin ne décide rien : le corps est lu comme avant. L'appelant ne la consulte
    que si le texte ne nomme pas notre logiciel lui-même (seulement un alias)."""
    reste, trouves = retirer_voisins(titre, voisins)
    return bool(trouves) and not any(m.search(reste) for m in motifs)


def noms_d_image(image):
    """« jc21/nginx-proxy-manager:latest » → {'nginx-proxy-manager'}.

    Le dernier segment nomme le logiciel ; le dossier nomme l'éditeur, qui en
    publie d'autres (« nextcloud/nextcloud-appapi-harp » n'est pas Nextcloud).
    On ne remonte au dossier que si le dernier segment est générique
    (« goauthentik/server »).
    """
    if not image:
        return set()
    chemin = image.split("@")[0].split(":")[0]
    for seg in reversed(chemin.split("/")):
        seg = seg.strip().lower()
        if "." in seg or seg in SEGMENTS_GENERIQUES or len(seg) < NOM_MIN:
            continue
        return {seg}
    return set()
