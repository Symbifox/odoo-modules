# -*- coding: utf-8 -*-
"""Gen dans les livraisons : note par élément, synthèse en tête."""
import json

from odoo.tests.common import tagged

from odoo.addons.bf_flux.tests.test_livraison import LivraisonCase

from .test_jugement import FauxModele, JugementCase


def synthese(texte, points):
    def repondre(message):
        return {"error": None, "text": json.dumps({"synthese": texte, "points": points(message)
                                                   if callable(points) else points})}
    return repondre


@tagged("post_install", "-at_install")
class TestLivraisonIA(LivraisonCase, JugementCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.cat.write({"role_gen": "synthese", "tri": "note",
                       "consigne_gen": "Ce qui compte pour l'atelier.",
                       "bloc_ids": [(0, 0, {"sequence": 0, "bloc": "synthese_gen"})]})

    def test_synthese_en_tete(self):
        forte = self._retenir(self.liste_a, "Forte", note=90, raison="Très utile.")
        self._retenir(self.liste_a, "Faible", note=10, raison="Bruit.")
        self._pref(self.liste_a, categorie_id=self.cat.id)

        def points(message):
            ids = [e["id"] for e in json.loads(message.split("Éléments :\n", 1)[1])]
            self.assertEqual(ids[0], forte.id, "les mieux notés d'abord")
            return [{"id": forte.id, "pourquoi": "À lire ce matin."},
                    {"id": 999999, "pourquoi": "Identifiant étranger."}]
        modele = FauxModele(synthese("Une semaine calme <b>sauf</b> un point.", points))
        with self.modele(modele):
            mail = self._envoyer()
        self.assertEqual(len(modele.appels), 1)
        self.assertIn("Ce qui compte pour l'atelier.", modele.appels[0]["message"])
        corps = mail.body_html
        self.assertIn("La synthèse de Gen", corps)
        self.assertIn("Une semaine calme &lt;b&gt;sauf&lt;/b&gt; un point.", corps,
                      "le texte du modèle est échappé, jamais du HTML")
        self.assertIn("À lire ce matin.", corps)
        self.assertNotIn("Identifiant étranger", corps)
        self.assertIn("Gen : Très utile.", corps, "la raison sur la carte")
        self.assertIn("Note 90", corps)
        self.assertLess(corps.index("Forte"), corps.index("Faible"))

    def test_panne_le_courriel_part_quand_meme(self):
        self._retenir(self.liste_a, "Titre", note=50, raison="Moyen.")
        self._pref(self.liste_a, categorie_id=self.cat.id)
        with self.modele(FauxModele({"error": "pont injoignable", "text": ""})):
            mail = self._envoyer()
        self.assertEqual(len(mail), 1)
        self.assertIn("Synthèse indisponible", mail.body_html)
        self.assertIn("Titre", mail.body_html)

    def test_note_minimale_garde_les_non_juges(self):
        self._retenir(self.liste_a, "Bien noté", note=80, raison="Oui.")
        self._retenir(self.liste_a, "Mal noté", note=20, raison="Non.")
        self._retenir(self.liste_a, "Pas encore jugé")
        self.cat.write({"note_min": 50, "role_gen": "note"})
        self._pref(self.liste_a, categorie_id=self.cat.id)
        mail = self._envoyer()
        self.assertIn("Bien noté", mail.body_html)
        self.assertNotIn("Mal noté", mail.body_html)
        self.assertIn("Pas encore jugé", mail.body_html, "une panne ne fait pas taire la veille")

    def test_urgence_minimale_par_la_note(self):
        self._retenir(self.liste_a, "Importante", note=65, raison="Oui.")
        self._retenir(self.liste_a, "Ordinaire", note=40, raison="Bof.")
        self._retenir(self.liste_a, "Alerte", note=30, raison="Vite.", urgence="alerte")
        self.cat.write({"niveau_min": "a_lire", "role_gen": "aucun"})
        self._pref(self.liste_a, categorie_id=self.cat.id)
        mail = self._envoyer()
        self.assertIn("Importante", mail.body_html)
        self.assertIn("Alerte", mail.body_html)
        self.assertNotIn("Ordinaire", mail.body_html)
        self.assertNotIn("Gen : ", mail.body_html, "rôle aucun : pas de raison sur les cartes")

    def test_categories_de_depart(self):
        for xmlid in ("categorie_top5", "categorie_revue_gen", "categorie_veille_concurrentielle",
                      "categorie_veille_reglementaire", "categorie_appels_offres",
                      "categorie_sante_fournisseurs"):
            cat = self.env.ref(f"bf_flux_ia.{xmlid}")
            self.assertTrue(cat.bloc_ids, xmlid)
            self.assertIn(cat.frequence_defaut, cat._flux_frequences(), xmlid)


@tagged("post_install", "-at_install")
class TestModelesIA(LivraisonCase):

    def test_modele_pose_la_consigne(self):
        modele = self.env.ref("bf_flux_ia.modele_reglementaire")
        liste = self.env["bf.flux.liste"].browse(modele.with_user(self.u_gestion).action_creer_liste()["res_id"])
        self.assertTrue(liste.ia_actif)
        self.assertEqual(liste.ia_seuil, 40)
        self.assertIn("Loi 25", liste.ia_consigne)
        self.assertEqual(len(liste.sources_entieres_ids), 3, "la Gazette passe par les termes")
