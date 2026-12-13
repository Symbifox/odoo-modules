# -*- coding: utf-8 -*-
"""Ce que Gen sait de l'exposition, et ce que son absence ne dit pas.

Des avis Microsoft absents de notre pile ont été notés 88 à 93
« touche directement les logiciels hébergés ». La consigne système le borne,
sans affirmer qu'un élément hors pile ne nous vise pas : l'inventaire ne
recense pas tout (Docker, OpenSSH, le noyau de l'hôte)."""
import json
import re

from odoo.tests.common import tagged

from odoo.addons.bf_flux_ia.models.flux_retenue import SYSTEME
from odoo.addons.bf_flux_ia.tests.test_jugement import FauxModele

from ..models.flux_retenue import SYSTEME_PILE
from .test_exposition import PileCase


@tagged("post_install", "-at_install")
class TestConsignePile(PileCase):

    def _expo(self, titre, resume=""):
        ret = self._retenir(self.liste_a, titre)
        ret.element_id.resume = resume
        return ret._flux_evaluer_exposition()

    def test_la_consigne_finit_par_la_pile(self):
        Retenue = self.env["bf.flux.retenue"]
        self.assertTrue(SYSTEME_PILE.strip())
        systeme = Retenue._flux_systeme(self.liste_a)
        self.assertTrue(systeme.startswith(SYSTEME), "la consigne de base reste en tête")
        self.assertTrue(systeme.endswith(SYSTEME_PILE))
        self.liste_a.alerte_active = True
        self.assertTrue(Retenue._flux_systeme(self.liste_a).endswith(SYSTEME_PILE),
                        "après la consigne d'alerte aussi")

    def test_gen_recoit_la_consigne(self):
        self.liste_a.write({"ia_actif": True, "ia_seuil": 0})
        ret = self._retenir(self.liste_a, "Microsoft Exchange Server flaw", etat="retenu")
        modele = FauxModele(lambda m: {"error": None, "text": json.dumps({"elements": [
            {"id": e["id"], "note": 10, "raison": "Hors pile."}
            for e in json.loads(m.split("Éléments :\n", 1)[1])]})})
        with self.modele(modele):
            ret._flux_juger()
        self.assertEqual(ret.sudo().exposition, "hors_pile")
        self.assertTrue(modele.appels[0]["system"].endswith(SYSTEME_PILE))
        self.assertNotIn("exposition_a_notre_pile", modele.appels[0]["message"])

    def test_hors_pile_n_envoie_pas_l_exposition(self):
        ret = self._expo("CVE-2026-142650 - Laravel: SQL Injection in Laravel PostgreSQL Query Grammar")
        self.assertEqual(ret.exposition, "hors_pile")
        self.assertNotIn("exposition_a_notre_pile", ret._flux_donnees_ia())

    def test_possible_envoie_l_exposition(self):
        ret = self._expo("DSA-6677-1 nginx - security update")
        self.assertEqual(ret.exposition, "possible")
        self.assertTrue(ret._flux_donnees_ia()["exposition_a_notre_pile"].startswith("Possible : "))

    def test_le_sens_de_la_consigne(self):
        """Hors pile = rien trouvé, pas « on ne s'en sert pas » ; la consigne prime."""
        texte = re.sub(r"\s+", " ", SYSTEME_PILE.lower())
        for absolu in ("ne vise aucun", "aucun logiciel que nous", "ne nous touche pas",
                       "ne touche aucun", "n'est pas utilisé", "nous n'utilisons pas",
                       # Ce qui ferait sous-noter un vrai avis (Docker, OpenSSH, noyau).
                       "note-le 0", "note basse", "note-le bas", "ne nous concerne pas",
                       "ne le note pas", "écarte-le", "ignore-le", "usage est inconnu"):
            self.assertNotIn(absolu, texte, f"affirmation absolue : « {absolu} »")
        self.assertIn("pas une preuve", texte)
        self.assertIn("exposition_a_notre_pile", texte)
        self.assertIn("c'est la consigne qui compte", texte)
        self.assertIn("sur son mérite", texte)
        self.assertIn("jamais sur ta note", texte)
        self.assertIn("ne baisse ni sa note ni son urgence", texte)
