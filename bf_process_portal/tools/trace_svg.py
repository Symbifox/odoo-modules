# -*- coding: utf-8 -*-
"""Le tracé d'un niveau, en primitives SVG, calculées côté serveur.

Portage du constructeur d'éléments du visualiseur OWL de `bf_process`. Le
choix de le refaire en Python plutôt que de servir le composant au frontend
n'est pas une préférence de style :

* le visualiseur est un **éditeur**. Il tire `useService`, le registre des
  vues et les dialogues de confirmation, tous du paquet backend. Le porter
  au frontend traînerait ce paquet, et sa politique de sécurité de contenu,
  sur une page publique ;
* il ne calcule de toute façon **aucune géométrie**. Le serveur lui envoie
  déjà les coordonnées exactes, les mêmes qui partent dans le PDF, dans le
  `.bpmn` et dans le `.drawio`. Refaire le dessin ici ne duplique donc pas
  un calcul, il déplace un parcours de liste ;
* une page sans JavaScript s'imprime, se lit sur un téléphone d'atelier et
  survit à un bloqueur de scripts.

La seule différence assumée avec le visualiseur : le retour à la ligne. Le
navigateur mesure au canevas, ici on mesure avec les largeurs Lexend
étalonnées de `bf_process.generateur.mesure` — celles du PDF. Les deux
donnent la même police à la même taille ; celles-ci sont en plus exactement
ce que le papier rendra.
"""
from odoo.addons.bf_process.generateur import mesure

INK = "#2E3132"
GRIS = "#73787A"
FILET = "#C0C4C6"
BLEU = "#29ABE2"
AMBRE = "#E8A33D"
BLEU_DOUX = "#EAF6FC"
AMBRE_DOUX = "#FDF3E3"
POOL_HDR = "#EDEFF0"
LANE_BG = "#F6F7F8"
BLANC = "#FFFFFF"

EV_R = 19.0
EVENEMENTS = ("start", "msgStart", "end", "timerCatch", "msgCatch")
PASSERELLES = ("xor", "and", "or")
VALIDATION = {"valide": "#4CAF50", "conteste": "#E8A33D"}


# --------------------------------------------------------------------- texte
def _lignes(texte, largeur, taille, gras=False):
    return mesure.wrap(texte or "", taille, largeur, gras)


def _bloc(x, y, texte, taille=9.2, couleur=INK, largeur=200.0, gras=False,
          ancre="middle", centre=False, haut=False):
    """Un bloc de texte devient ses lignes, prêtes à poser.

    Le gabarit ne doit pas avoir à couper : il reçoit des `texte` posés.
    """
    lignes = _lignes(texte, largeur, taille, gras)
    if not lignes:
        return []
    inter = taille * 1.22
    if centre:
        y0 = y - (len(lignes) * inter) / 2 + taille * 0.95
    elif haut:
        y0 = y + taille
    else:
        y0 = y + taille * 0.9
    return [{"t": "texte", "x": x, "y": y0 + i * inter, "s": s,
             "taille": taille, "gras": gras, "couleur": couleur,
             "ancre": ancre}
            for i, s in enumerate(lignes)]


def _vtexte(x, y, texte, taille=9.4, gras=True, max_largeur=None):
    """Une étiquette tournée de 90 degrés, dans le bandeau d'un pool.

    Elle est tronquée plutôt que repliée : un bandeau de pool n'a qu'une
    ligne, et un nom trop long qui déborde salit tout le tracé.
    """
    s = texte or ""
    if max_largeur:
        while s and mesure.text_length(s, taille, gras) > max_largeur:
            s = s[:-1]
        if s != (texte or ""):
            s = s[:-1] + "…" if len(s) > 1 else s
    return [{"t": "vtexte", "x": x, "y": y, "s": s, "taille": taille,
             "gras": gras}]


# --------------------------------------------------------------------- pools
def _cadre(p, entete, teinte, sw):
    return [
        {"t": "rect", "x": p["x"], "y": p["y"], "w": p["w"], "h": p["h"],
         "fill": BLANC, "stroke": INK, "sw": sw},
        {"t": "rect", "x": p["x"], "y": p["y"], "w": entete, "h": p["h"],
         "fill": teinte, "stroke": INK, "sw": sw},
    ] + _vtexte(p["x"] + entete - 8, p["y"] + p["h"] / 2, p["nom"],
                9.4, True, p["h"] - 12)


# --------------------------------------------------------------------- arêtes
def _fleche(pts, message):
    (ax, ay), (bx, by) = pts[-2], pts[-1]
    import math
    ang = math.atan2(by - ay, bx - ax)
    s = 8.0
    return {"t": "poly", "fill": BLANC if message else INK, "stroke": INK,
            "sw": 0.9,
            "pts": [[bx, by],
                    [bx - s * math.cos(ang - 0.42), by - s * math.sin(ang - 0.42)],
                    [bx - s * math.cos(ang + 0.42), by - s * math.sin(ang + 0.42)]]}


def _arete(f, association=False, message=False):
    pts = f["points"]
    out = [{"t": "ligne", "pts": pts,
            "stroke": GRIS if association else INK,
            "sw": 0.9 if association else 1.05,
            "tirets": "1 3" if association else ("4 3" if message else None)}]
    if not association:
        out.append(_fleche(pts, message))
    if f.get("etiquette"):
        # l'étiquette se pose sur le plus long segment : sur un coude, le
        # milieu géométrique tombe dans l'angle et devient illisible
        seg, meilleur = (pts[0], pts[1]), -1
        for i in range(len(pts) - 1):
            l = abs(pts[i][0] - pts[i + 1][0]) + abs(pts[i][1] - pts[i + 1][1])
            if l > meilleur:
                meilleur, seg = l, (pts[i], pts[i + 1])
        mx = seg[0][0] + (seg[1][0] - seg[0][0]) * 0.5
        my = seg[0][1] + (seg[1][1] - seg[0][1]) * 0.5
        dec = f.get("decalage") or [0, 0]
        out += _bloc(mx + dec[0], my + dec[1] - 9, f["etiquette"], 8.8, GRIS,
                     f.get("largeur_etiquette") or 116,
                     ancre="start" if message else "middle")
    return out


# --------------------------------------------------------------------- nœuds
def _enveloppe(cx, cy, w, plein):
    h = w * 0.68
    return [
        {"t": "rect", "x": cx - w / 2, "y": cy - h / 2, "w": w, "h": h,
         "fill": INK if plein else BLANC, "stroke": INK, "sw": 0.8},
        {"t": "ligne", "stroke": BLANC if plein else INK, "sw": 0.8,
         "pts": [[cx - w / 2, cy - h / 2], [cx, cy + h * 0.18],
                 [cx + w / 2, cy - h / 2]]},
    ]


def _noeud(n):
    cx, cy = n["x"] + n["w"] / 2, n["y"] + n["h"] / 2
    genre = n["genre"]
    out = []
    if genre in EVENEMENTS:
        out.append({"t": "cercle", "cx": cx, "cy": cy, "r": EV_R,
                    "fill": BLANC, "stroke": INK,
                    "sw": 2.6 if genre == "end" else 1.1})
        if genre in ("timerCatch", "msgCatch"):
            out.append({"t": "cercle", "cx": cx, "cy": cy, "r": EV_R - 3.4,
                        "fill": "none", "stroke": INK, "sw": 1})
        if genre in ("msgStart", "msgCatch"):
            out += _enveloppe(cx, cy, 15, False)
        if genre == "timerCatch":
            out.append({"t": "cercle", "cx": cx, "cy": cy, "r": 10,
                        "fill": BLANC, "stroke": INK, "sw": 0.9})
            out.append({"t": "ligne", "pts": [[cx, cy], [cx, cy - 6.2]],
                        "stroke": INK, "sw": 0.9})
            out.append({"t": "ligne", "pts": [[cx, cy], [cx + 4.8, cy + 2]],
                        "stroke": INK, "sw": 0.9})
        out += _bloc(cx, n["y"] + n["h"] + 22, n["nom"], 8.8, INK, 150,
                     gras=(genre == "end"))
    elif genre in PASSERELLES:
        out.append({"t": "poly", "fill": BLANC, "stroke": INK, "sw": 1,
                    "pts": [[cx, n["y"]], [n["x"] + n["w"], cy],
                            [cx, n["y"] + n["h"]], [n["x"], cy]]})
        if genre == "and":
            out.append({"t": "ligne", "pts": [[cx - 11, cy], [cx + 11, cy]],
                        "stroke": INK, "sw": 1.7})
            out.append({"t": "ligne", "pts": [[cx, cy - 11], [cx, cy + 11]],
                        "stroke": INK, "sw": 1.7})
        elif genre == "or":
            out.append({"t": "cercle", "cx": cx, "cy": cy, "r": 12,
                        "fill": "none", "stroke": INK, "sw": 2})
        else:
            out.append({"t": "ligne", "pts": [[cx - 8, cy - 8], [cx + 8, cy + 8]],
                        "stroke": INK, "sw": 1.7})
            out.append({"t": "ligne", "pts": [[cx - 8, cy + 8], [cx + 8, cy - 8]],
                        "stroke": INK, "sw": 1.7})
        if n["nom"]:
            out += _bloc(cx, n["y"] - 18, n["nom"], 8.8, GRIS, 150)
    elif genre == "note":
        ton = n.get("ton") or ""
        couleur = AMBRE if ton == "risk" else (BLEU if ton == "ai" else GRIS)
        if ton:
            out.append({"t": "rect", "x": n["x"], "y": n["y"], "w": n["w"],
                        "h": n["h"],
                        "fill": AMBRE_DOUX if ton == "risk" else BLEU_DOUX,
                        "stroke": "none", "sw": 0})
        out.append({"t": "ligne", "stroke": couleur, "sw": 1.4 if ton else 1,
                    "pts": [[n["x"] + 9, n["y"]], [n["x"], n["y"]],
                            [n["x"], n["y"] + n["h"]],
                            [n["x"] + 9, n["y"] + n["h"]]]})
        out += _bloc(n["x"] + 14, n["y"] + 13, n["nom"], 8.6, couleur,
                     n["w"] - 20, ancre="start", haut=True)
    elif genre == "store":
        out.append({"t": "rect", "x": n["x"], "y": n["y"] + 6, "w": n["w"],
                    "h": n["h"] - 10, "fill": BLANC, "stroke": INK, "sw": 0.9})
        out.append({"t": "ligne", "stroke": INK, "sw": 0.9,
                    "pts": [[n["x"], n["y"] + 6], [n["x"] + n["w"], n["y"] + 6]]})
        out += _bloc(cx, n["y"] + n["h"] + 14, n["nom"], 8.6, GRIS, 120)
    else:
        out.append({"t": "rect", "x": n["x"], "y": n["y"], "w": n["w"],
                    "h": n["h"], "r": 9, "fill": BLANC, "stroke": INK, "sw": 1})
        if genre in ("send", "receive"):
            out += _enveloppe(n["x"] + 15, n["y"] + 13, 13, genre == "send")
        elif genre == "user":
            out.append({"t": "cercle", "cx": n["x"] + 14, "cy": n["y"] + 9.6,
                        "r": 3.2, "fill": BLANC, "stroke": INK, "sw": 0.8})
            out.append({"t": "poly", "fill": BLANC, "stroke": INK, "sw": 0.8,
                        "pts": [[n["x"] + 8.6, n["y"] + 19],
                                [n["x"] + 9.8, n["y"] + 13.5],
                                [n["x"] + 18.2, n["y"] + 13.5],
                                [n["x"] + 19.4, n["y"] + 19]]})
        elif genre == "sub":
            out.append({"t": "rect", "x": cx - 7, "y": n["y"] + n["h"] - 15,
                        "w": 14, "h": 14, "fill": BLANC, "stroke": INK, "sw": 0.9})
            out.append({"t": "ligne", "stroke": INK, "sw": 0.9,
                        "pts": [[cx - 4, n["y"] + n["h"] - 8],
                                [cx + 4, n["y"] + n["h"] - 8]]})
            out.append({"t": "ligne", "stroke": INK, "sw": 0.9,
                        "pts": [[cx, n["y"] + n["h"] - 12],
                                [cx, n["y"] + n["h"] - 4]]})
        pad = 5 if genre in ("send", "receive", "user") else 0
        out += _bloc(cx, cy + pad - (3 if genre == "sub" else 0), n["nom"],
                     9.6 if genre == "sub" else 9.2, INK, n["w"] - 20,
                     gras=(genre == "sub"), centre=True)
    return out


# ----------------------------------------------------------------- assemblage
def elements(d, liens=None):
    """Le niveau à plat, dans l'ordre d'empilement.

    `liens` associe l'identifiant de forme d'un nœud à `(adresse, infobulle)`.
    Une forme qui a une adresse devient cliquable ; les autres restent du
    dessin. Le portail ne montre ni le fil de discussion ni l'état de
    validation : ce sont des marques d'atelier interne.
    """
    liens = liens or {}
    out = []
    for e in d.get("externes", []):
        out += _cadre(e, d["entete_pool"], POOL_HDR, 1.1)
    out += _cadre(d["pool"], d["entete_pool"], POOL_HDR, 1.2)
    couloirs = d.get("couloirs") or []
    for i, c in enumerate(couloirs):
        out.append({"t": "rect", "x": c["x"], "y": c["y"],
                    "w": d["entete_couloir"], "h": c["h"],
                    "fill": LANE_BG, "stroke": INK, "sw": 0.9})
        out += _vtexte(c["x"] + d["entete_couloir"] - 8, c["y"] + c["h"] / 2,
                       c["nom"], 8.8, True, c["h"] - 14)
        if i < len(couloirs) - 1:
            out.append({"t": "ligne", "stroke": FILET, "sw": 0.9,
                        "pts": [[c["x"], c["y"] + c["h"]],
                                [c["x"] + c["w"], c["y"] + c["h"]]]})
    for f in d.get("flux", []):
        out += _arete(f, f.get("association"), False)
    for m in d.get("messages", []):
        out += _arete(m, False, True)
    for n in d.get("noeuds", []):
        out += _noeud(n)
    # les pastilles du bas : à droite ce que l'étape fait ouvrir, à gauche
    # d'où elle vient. Ce sont les deux mêmes coins qu'à l'impression.
    for n in d.get("noeuds", []):
        if n["genre"] == "note":
            continue
        if n.get("ressources"):
            out.append({"t": "cercle", "cx": n["x"] + n["w"] - 5,
                        "cy": n["y"] + n["h"] - 5, "r": 4, "fill": AMBRE,
                        "stroke": BLANC, "sw": 1})
        if n.get("traces"):
            out.append({"t": "cercle", "cx": n["x"] + 5,
                        "cy": n["y"] + n["h"] - 5, "r": 4, "fill": GRIS,
                        "stroke": BLANC, "sw": 1})
    for n in d.get("noeuds", []):
        cible = liens.get(n["id"])
        if not cible:
            continue
        adresse, infobulle = cible
        out.append({"t": "zone", "x": n["x"], "y": n["y"], "w": n["w"],
                    "h": n["h"], "href": adresse, "titre": infobulle})
    return out


def points(pts):
    """Une polyligne, au format attendu par l'attribut `points`."""
    return " ".join("%s,%s" % (round(x, 2), round(y, 2)) for x, y in pts)
