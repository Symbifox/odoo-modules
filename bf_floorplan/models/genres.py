# -*- coding: utf-8 -*-
"""Ce qu'on peut poser sur un plan, et de quelle couleur.

Un seul endroit pour les natures de zones et d'éléments : le modèle, le
rendu à l'écran, le PDF et l'export diagrams.net lisent tous cette table.
"""

# (code, libellé, fond pastel). Le fond est pensé pour du papier blanc et
# une encre #2E3132 : le plan reste une feuille, quel que soit le thème.
GENRES_ZONE = [
    ("bureau", "Private office", "#DCEFF9"),
    ("reunion", "Meeting room", "#E7F6EC"),
    ("ouvert", "Open area", "#FFF8E1"),
    ("technique", "Technical room", "#FEECE9"),
    ("entreposage", "Storage", "#ECECEC"),
    ("accueil", "Reception", "#F3E8F9"),
    ("repos", "Kitchen and break area", "#FFF1E0"),
    ("sanitaire", "Washrooms", "#E0F5F8"),
    ("circulation", "Circulation", "#FAFAFA"),
    ("autre", "Other", "#F4F4F4"),
]

# (code, libellé, largeur cm, hauteur cm). Les tailles sont celles d'un
# objet courant, pour qu'une forme posée soit déjà à l'échelle.
GENRES_ELEMENT = [
    ("poste", "Workstation", 160.0, 80.0),
    ("table", "Table", 180.0, 90.0),
    ("imprimante", "Printer", 60.0, 60.0),
    ("ecran", "Wall display", 120.0, 15.0),
    ("commutateur", "Network switch", 45.0, 25.0),
    ("borne", "Wi-Fi access point", 30.0, 30.0),
    ("serveur", "Server", 60.0, 80.0),
    ("baie", "Network rack", 60.0, 100.0),
    ("prise", "Network jack", 15.0, 15.0),
    ("telephone", "Phone", 20.0, 20.0),
    ("camera", "Camera", 20.0, 20.0),
    # Le mobilier d'un commerce de détail, pour que le plan d'un magasin se pose ici
    # comme celui d'un bureau. Les tailles sont celles du commerce : une section de
    # gondole fait 48 pouces de large, une chambre froide est plus profonde qu'un
    # comptoir. L'élévation de ces meubles (les tablettes, les façades, la capacité)
    # vit dans « Planogrammes » ; ici, c'est l'implantation au sol, vue de dessus.
    # ⚠️ Une nature ne s'ajoute QUE dans cette table : la sélection du champ, l'éditeur
    # (`edition.py` refuse de poser ce qui n'y est pas), la palette et la légende
    # (`rendu.py`), la taille par défaut et le libellé (`element.py`) la lisent tous.
    # Un `selection_add` depuis un module tiers donne une nature que l'éditeur refuse,
    # que la palette n'offre pas et que le rendu dessine en 50 × 50 sous son code.
    ("gondole", "Gondola", 122.0, 112.0),
    ("bout_gondole", "End cap", 122.0, 56.0),
    ("chambre_froide", "Walk-in cooler", 240.0, 150.0),
    ("congelateur", "Freezer", 180.0, 70.0),
    ("comptoir", "Counter", 200.0, 70.0),
    ("presentoir_caisse", "Checkout display", 60.0, 25.0),
    ("mur", "Wall shelving", 300.0, 45.0),
    ("autre", "Other", 50.0, 50.0),
]

GENRES_LIEN = [
    ("reseau", "Network (copper)"),
    ("fibre", "Optical fibre"),
    ("electrique", "Electrical"),
    ("autre", "Other"),
]

ROTATIONS = [("0", "0°"), ("90", "90°"), ("180", "180°"), ("270", "270°")]

# Ce que le plan peut signaler sur un élément. Le module seul n'en pose
# aucune ; un pont (hébergement, par exemple) en pose d'après ce qu'il sait.
TEINTES = ("", "alerte", "attention", "ok")


def selection_zones():
    return [(c, n) for c, n, _f in GENRES_ZONE]


def selection_elements():
    return [(c, n) for c, n, _w, _h in GENRES_ELEMENT]


def couleur_zone(code):
    return dict((c, f) for c, _n, f in GENRES_ZONE).get(code, "#F4F4F4")


def taille_element(code):
    return dict((c, (w, h)) for c, _n, w, h in GENRES_ELEMENT).get(code, (50.0, 50.0))


def libelle_zone(code):
    return dict(selection_zones()).get(code, code)


def libelle_element(code):
    return dict(selection_elements()).get(code, code)


def libelles(env, modele, champ="genre"):
    """Les libellés d'une liste, TRADUITS, lus par l'ORM.

    🔴 Les tables de ce fichier sont des chaînes brutes. Elles ne sont traduites
    que là où elles servent de liste à un champ (`fields.Selection`) : c'est
    l'ORM qui range alors chaque libellé dans le jsonb du champ, et le catalogue
    du module les porte sous `model:ir.model.fields.selection`. Lues en direct
    (`libelle_element`, `libelle_zone`, `dict(GENRES_LIEN)`), elles rendent la
    SOURCE -- française avant 18.0.1.2.1, ANGLAISE depuis : un francophone a donc lu
    « Workstation » sur son plan, dans son infobulle et dans sa légende, alors
    que la colonne « Type » juste à côté disait « Poste de travail ».

    On passe donc par le champ partout où un humain lit le libellé. Les lectures
    brutes restent bonnes pour ce qui n'est pas du texte (couleur, taille).
    """
    return dict(env[modele]._fields[champ]._description_selection(env))
