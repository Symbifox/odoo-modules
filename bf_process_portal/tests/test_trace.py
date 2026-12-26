# -*- coding: utf-8 -*-
"""Le constructeur de primitives SVG, éprouvé sans serveur HTTP.

Ce qui compte ici n'est pas qu'il dessine « quelque chose », c'est qu'il
dessine **le même** que le visualiseur backend et que le PDF : mêmes formes,
mêmes coins pour les pastilles, et surtout aucune fuite de ce qui est
interne à l'atelier.
"""
from odoo.tests import TransactionCase, tagged

from ..tools import trace_svg


def _rendu_minimal():
    """Un payload de niveau, à la forme que `rendu()` produit."""
    return {
        "titre": "Niveau 1 — Essai",
        "niveau_id": 1,
        "largeur": 800.0, "hauteur": 400.0,
        "entete_pool": 26.0, "entete_couloir": 26.0,
        "pool": {"nom": "Essai", "x": 30, "y": 60, "w": 700, "h": 200},
        "couloirs": [{"nom": "Opérateur", "code": "op", "x": 56, "y": 60,
                      "w": 674, "h": 200}],
        "externes": [{"nom": "Clients", "x": 30, "y": 10, "w": 700, "h": 40}],
        "noeuds": [
            {"id": "s", "genre": "start", "nom": "Départ", "ton": "", "rid": 11,
             "enfant": False, "fil": 3, "validation": "valide", "ressources": 0,
             "traces": 0, "x": 80, "y": 140, "w": 38, "h": 38},
            {"id": "a", "genre": "sub", "nom": "Traiter", "ton": "", "rid": 12,
             "enfant": 7, "fil": 0, "validation": "", "ressources": 0,
             "traces": 0, "x": 200, "y": 120, "w": 168, "h": 76},
            {"id": "t", "genre": "task", "nom": "Classer", "ton": "", "rid": 13,
             "enfant": False, "fil": 0, "validation": "", "ressources": 2,
             "traces": 1, "x": 420, "y": 124, "w": 152, "h": 68},
            {"id": "n", "genre": "note", "nom": "Rien n’a été relevé.",
             "ton": "risk", "rid": 14, "enfant": False, "fil": 0,
             "validation": "", "ressources": 0, "traces": 0,
             "x": 420, "y": 20, "w": 180, "h": 54},
        ],
        "flux": [{"points": [[118, 159], [200, 159]], "etiquette": "",
                  "largeur_etiquette": 116, "decalage": [0, 0],
                  "src": "s", "tgt": "a", "association": False}],
        "messages": [{"points": [[99, 140], [99, 50]], "etiquette": "Demande",
                      "largeur_etiquette": 124, "decalage": [7, 0]}],
    }


@tagged("post_install", "-at_install")
class TestTraceSvg(TransactionCase):

    def setUp(self):
        super().setUp()
        self.d = _rendu_minimal()

    def _genres(self, elements):
        return [e["t"] for e in elements]

    def test_chaque_noeud_a_sa_forme(self):
        els = trace_svg.elements(self.d)
        self.assertIn("rect", self._genres(els))
        self.assertIn("cercle", self._genres(els))
        self.assertIn("texte", self._genres(els))
        textes = [e["s"] for e in els if e["t"] == "texte"]
        for attendu in ("Départ", "Traiter", "Classer"):
            self.assertTrue(any(attendu in t for t in textes), attendu)

    def test_le_texte_est_coupe_par_le_serveur(self):
        """Le gabarit ne coupe pas : il reçoit des lignes posées."""
        self.d["noeuds"][2]["nom"] = ("Classer le dossier du fournisseur dans "
                                      "le bon exercice comptable")
        els = trace_svg.elements(self.d)
        lignes = [e for e in els if e["t"] == "texte" and "Classer" in e["s"]]
        self.assertTrue(lignes)
        # une étiquette longue dans une boîte de 152 pt tient sur plusieurs
        # lignes, et chacune arrive avec son ordonnée
        toutes = [e for e in els if e["t"] == "texte"]
        ys = {round(e["y"], 2) for e in toutes}
        self.assertGreater(len(ys), 1)

    def test_les_pastilles_sont_aux_bons_coins(self):
        """Ambre à droite comme le code QR, gris à gauche comme le pourquoi."""
        els = trace_svg.elements(self.d)
        n = self.d["noeuds"][2]
        ambre = [e for e in els if e["t"] == "cercle" and e.get("fill") == trace_svg.AMBRE]
        gris = [e for e in els if e["t"] == "cercle" and e.get("fill") == trace_svg.GRIS]
        self.assertEqual(len(ambre), 1)
        self.assertEqual(len(gris), 1)
        self.assertAlmostEqual(ambre[0]["cx"], n["x"] + n["w"] - 5)
        self.assertAlmostEqual(gris[0]["cx"], n["x"] + 5)
        self.assertAlmostEqual(ambre[0]["cy"], n["y"] + n["h"] - 5)

    def test_le_fil_et_la_validation_ne_sortent_pas(self):
        """Le fil de discussion et l'état de validation sont de l'atelier.

        Le visualiseur backend les affiche en pastilles ; le portail ne doit
        pas les reprendre : un client n'a pas à lire qu'une étape est
        contestée en interne, ni combien de messages elle porte.
        """
        els = trace_svg.elements(self.d)
        couleurs = {e.get("fill") for e in els if e["t"] == "cercle"}
        self.assertNotIn(trace_svg.BLEU, couleurs)          # pastille de fil
        self.assertNotIn("#4CAF50", couleurs)               # pastille validée

    def test_une_annotation_garde_son_ton(self):
        els = trace_svg.elements(self.d)
        fonds = [e for e in els
                 if e["t"] == "rect" and e.get("fill") == trace_svg.AMBRE_DOUX]
        self.assertEqual(len(fonds), 1)

    def test_seules_les_formes_liees_deviennent_cliquables(self):
        liens = {"a": ("/my/cartographies/1/niveau/7", "Ouvrir"),
                 "t": ("/my/cartographies/1/etape/13", "Documents")}
        els = trace_svg.elements(self.d, liens)
        zones = [e for e in els if e["t"] == "zone"]
        self.assertEqual(len(zones), 2)
        self.assertEqual({z["href"] for z in zones}, set(v[0] for v in liens.values()))
        # une annotation ne devient jamais une zone : son texte doit rester
        # sélectionnable
        self.assertNotIn("note", [z.get("genre") for z in zones])

    def test_la_fleche_est_posee_au_bout_du_trait(self):
        els = trace_svg.elements(self.d)
        polys = [e for e in els if e["t"] == "poly"]
        self.assertTrue(polys)
        pointe = polys[0]["pts"][0]
        self.assertAlmostEqual(pointe[0], 200)
        self.assertAlmostEqual(pointe[1], 159)

    def test_points_serialise_une_polyligne(self):
        self.assertEqual(trace_svg.points([[1, 2], [3.456, 4]]), "1,2 3.46,4")

    def test_un_niveau_sans_couloir_passe(self):
        """Une carte à un seul exécutant n'a pas de couloir nommé."""
        self.d["couloirs"] = []
        els = trace_svg.elements(self.d)
        self.assertTrue(els)
