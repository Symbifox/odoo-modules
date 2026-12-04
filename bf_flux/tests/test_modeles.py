# -*- coding: utf-8 -*-
"""Une ligne par CVE, modèles de listes."""
from odoo.exceptions import AccessError
from odoo.tests.common import tagged

from .test_livraison import LivraisonCase


@tagged("post_install", "-at_install")
class TestUneLigneParCve(LivraisonCase):

    def test_trois_avis_une_carte(self):
        premier = self._retenir(self.liste_a, "CVE-2026-123780 - Unbounded memory growth in ECH")
        premier.element_id.emetteur = "NVD"
        doublon = self._retenir(self.liste_a, "USN-9466-1: OpenSSL vulnerabilities")
        doublon.element_id.write({"resume": "Fixes cve-2026-123780 and CVE-2026-120665.",
                                  "emetteur": "Ubuntu"})
        tete = self._retenir(self.liste_a, "OpenSSL advisory: CVE-2026-120665")
        tete.element_id.emetteur = "OpenSSL"
        self._retenir(self.liste_a, "Sans CVE du tout")
        self._pref(self.liste_a, categorie_id=self.cat.id)
        mail = self._envoyer()
        corps = mail.body_html
        self.assertIn("2 éléments", corps, "deux cartes : la faille (et ses deux échos), puis l'autre")
        # La mieux placée (la plus récente) garde la carte ; l'avis Ubuntu, qui
        # cite les deux CVE, relie la première à la troisième.
        self.assertIn("OpenSSL advisory", corps)
        self.assertIn("Aussi chez : NVD, Ubuntu", corps)
        self.assertNotIn("USN-9466-1", corps)
        self.assertNotIn("Unbounded memory", corps)

    def test_un_bulletin_mensuel_n_avale_rien(self):
        self._retenir(self.liste_a, "CVE-2026-2001 exploitée activement")
        bulletin = self._retenir(self.liste_a, "Bulletin mensuel")
        bulletin.element_id.resume = "CVE-2026-2001, CVE-2026-2002, CVE-2026-2003, CVE-2026-2004."
        self._pref(self.liste_a, categorie_id=self.cat.id)
        corps = self._envoyer().body_html
        self.assertIn("CVE-2026-2001 exploitée activement", corps)
        self.assertIn("Bulletin mensuel", corps)
        self.assertNotIn("Aussi chez", corps)

    def test_un_element_de_deux_listes_une_carte(self):
        a = self._retenir(self.liste_a, "Avis partagé par deux listes")
        self.env["bf.flux.retenue"].create({
            "liste_id": self.liste_b.id, "element_id": a.element_id.id, "motifs": "toute la source"})
        self._retenir(self.liste_b, "Autre avis")
        self.cat.regroupement = "aucun"
        self._pref(self.liste_a, categorie_id=self.cat.id)
        self._pref(self.liste_b, categorie_id=self.cat.id)
        corps = self._envoyer().body_html
        self.assertIn("2 éléments", corps, "trois retenues, deux éléments")
        # Une carte dans « À lire en premier », une dans le groupe : pas quatre.
        self.assertEqual(corps.count(">Avis partagé par deux listes</a>"), 2)

    def test_par_sujet_la_retenue_au_sujet_garde_la_carte(self):
        sujet = self.env["bf.flux.sujet"].create({"name": "Sujet suivi", "liste_id": self.liste_b.id})
        a = self._retenir(self.liste_a, "Avis partagé par deux listes")
        b = self.env["bf.flux.retenue"].create({
            "liste_id": self.liste_b.id, "element_id": a.element_id.id, "motifs": "toute la source",
            "sujet_ids": [(6, 0, sujet.ids)]})
        self.cat.regroupement = "sujet"
        gardees = self.cat._flux_un_par_element(self.cat._flux_ordonner(a | b))
        self.assertEqual(gardees, b)

    def test_toute_la_source_dans_la_langue_de_qui_lit(self):
        from odoo.addons.bf_flux.models.flux_liste import TOUTE_LA_SOURCE
        if not self.env["res.lang"]._lang_get("en_CA"):
            self.env["res.lang"]._activate_lang("en_CA")
        self.env["ir.module.module"]._load_module_terms(["bf_flux"], ["en_CA"], overwrite=True)
        ret = self._retenir(self.liste_a, "Avis d'une source entière")
        ret.motifs = TOUTE_LA_SOURCE
        self.assertEqual(ret.with_context(lang="en_CA").motifs_affiches, "whole source")
        self.assertEqual(ret.with_context(lang="fr_CA").motifs_affiches, "toute la source")
        ret.motifs = "Lockheed"
        self.assertEqual(ret.with_context(lang="en_CA").motifs_affiches, "Lockheed")

    def test_par_liste_chaque_liste_garde_la_sienne(self):
        a = self._retenir(self.liste_a, "Avis partagé par deux listes")
        self.env["bf.flux.retenue"].create({
            "liste_id": self.liste_b.id, "element_id": a.element_id.id, "motifs": "toute la source"})
        self.cat.regroupement = "liste"
        self._pref(self.liste_a, categorie_id=self.cat.id)
        self._pref(self.liste_b, categorie_id=self.cat.id)
        corps = self._envoyer().body_html
        self.assertIn("2 éléments", corps)

    def test_le_resume_simple_ne_fond_rien(self):
        self.assertFalse(self.env.ref("bf_flux.categorie_resume_simple").fusionner_cve)
        self._retenir(self.liste_a, "CVE-2026-1111 premier")
        self._retenir(self.liste_a, "CVE-2026-1111 second")
        mail = self._envoyer()
        self.assertIn("CVE-2026-1111 premier", mail.body_html)
        self.assertIn("CVE-2026-1111 second", mail.body_html)


@tagged("post_install", "-at_install")
class TestModeles(LivraisonCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.modele = cls.env["bf.flux.modele"].create({
            "name": "Veille d'essai", "code": "essai_modele",
            "categorie_id": cls.cat.id,
            "sources": "# un commentaire\n"
                       f"Défense | {cls.src_defense.url} | entière\n"
                       "Neuve | https://flux.exemple.test/neuve.xml\n"
                       "ligne cassée sans adresse",
            "termes": "radar\nsonar",
            "sujets": "Concurrent Inc | concurrent\nSans nature",
        })

    def test_creer_la_liste(self):
        action = self.modele.with_user(self.u_gestion).action_creer_liste()
        liste = self.env["bf.flux.liste"].browse(action["res_id"])
        self.assertEqual(liste.modele_id, self.modele)
        self.assertEqual(liste.termes, "radar\nsonar")
        self.assertIn(self.src_defense, liste.source_ids, "une source existante est reprise, pas doublée")
        self.assertEqual(liste.sources_entieres_ids, self.src_defense)
        self.assertEqual(len(liste.source_ids.filtered(lambda s: not s.sujet_id)), 2,
                         "la ligne sans adresse est ignorée ; les sujets ont leurs propres recherches")
        self.assertEqual(sorted(liste.sujet_ids.mapped("nature")), ["client", "concurrent"])
        self.assertIn(self.u_gestion, liste.user_ids)
        pref = self.env["bf.flux.preference"].search(
            [("liste_id", "=", liste.id), ("user_id", "=", self.u_gestion.id)])
        self.assertEqual(pref.categorie_id, self.cat, "la catégorie suggérée est posée")

    def test_recreer_complete_au_lieu_de_doubler(self):
        premiere = self.modele.with_user(self.u_gestion).action_creer_liste()["res_id"]
        self.modele.sources += "\nAutre | https://flux.exemple.test/autre.xml"
        seconde = self.modele.with_user(self.u_gestion).action_creer_liste()["res_id"]
        self.assertEqual(premiere, seconde)
        liste = self.env["bf.flux.liste"].browse(premiere)
        self.assertEqual(len(liste.source_ids.filtered(lambda s: not s.sujet_id)), 3)
        self.assertEqual(len(liste.sujet_ids), 2, "un sujet déjà là n'est pas recréé")

    def test_une_categorie_ouverte_le_reste(self):
        self.assertFalse(self.cat.liste_ids)
        self.modele.with_user(self.u_gestion).action_creer_liste()
        self.assertFalse(self.cat.liste_ids, "nommer une liste fermerait la catégorie aux autres")

    def test_reserve_a_la_gestion(self):
        with self.assertRaises(AccessError):
            self.modele.with_user(self.u_atelier).action_creer_liste()

    def test_modeles_de_depart_bien_formes(self):
        for modele in self.env["bf.flux.modele"].search([]):
            for src in modele._flux_sources() if modele.generateur == "aucun" else []:
                self.assertTrue(src["url"].startswith("https://"), (modele.code, src))
            self.assertTrue(modele.categorie_id, modele.code)
