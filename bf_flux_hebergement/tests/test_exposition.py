# -*- coding: utf-8 -*-
"""Exposition d'un élément de veille à notre pile.

Les cas viennent d'un résumé réel : une CVE de n8n alors que le dernier
conteneur n8n était retiré, un avis Debian sur nginx (dans Nginx Proxy
Manager), une faille OpenSSL, une CVE de Laravel qui ne nous touche pas.
"""
import json

from odoo.tests.common import TransactionCase, tagged

from odoo.addons.bf_flux.tests.test_livraison import LivraisonCase
from odoo.addons.bf_flux_ia.tests.test_jugement import FauxModele, JugementCase

from ..models.exposition import bornes, noms_d_image, verdict_version, version_tuple


@tagged("post_install", "-at_install")
class TestLectureDesVersions(TransactionCase):

    def test_bornes(self):
        self.assertEqual(bornes("Swoole before 6.1.14 and 6.2.x before 6.2.7"),
                         [("avant", (6, 1, 14)), ("avant", (6, 2, 7))])
        self.assertEqual(bornes("Mixpost through 2.6.0 CSRF"), [("jusqua", (2, 6, 0))])
        self.assertEqual(bornes("Corrigée dans la version 34.0.6"), [("avant", (34, 0, 6))])
        self.assertEqual(bornes("Nextcloud 33.0.2 and earlier"), [("jusqua", (33, 0, 2))])
        self.assertEqual(bornes("CVE-2026-142650 - Laravel: SQL Injection"), [])

    def test_verdict_par_branche(self):
        lues = bornes("Swoole before 6.1.14 and 6.2.x before 6.2.7")
        self.assertEqual(verdict_version((6, 2, 5), lues), "touche")
        self.assertEqual(verdict_version((6, 2, 7), lues), "corrige")
        self.assertEqual(verdict_version((6, 1, 20), lues), "corrige")
        self.assertEqual(verdict_version((6, 1, 3), lues), "touche")
        self.assertEqual(verdict_version((5, 0, 0), lues), "touche", "plus vieille que toute borne")
        autres = bornes("7.x before 7.3.1 and 8.x before 8.1.2")
        self.assertIsNone(verdict_version((5, 0, 0), autres), "d'autres branches : indécidable")
        self.assertIsNone(verdict_version(None, lues))
        self.assertIsNone(verdict_version((1, 0), []))
        self.assertEqual(verdict_version((2, 6), bornes("through 2.6.0")), "touche", "2.6 = 2.6.0")

    def test_version_odoo_et_image(self):
        self.assertEqual(version_tuple("18.0-20260630"), (18, 0, 20260630))
        self.assertEqual(version_tuple("7.2.4-alpine3.19"), (7, 2, 4), "le suffixe d'image n'est pas une version")
        self.assertIsNone(version_tuple("latest"))
        self.assertEqual(noms_d_image("ghcr.io/goauthentik/server:2026.8"), {"goauthentik"})
        self.assertEqual(noms_d_image("jc21/nginx-proxy-manager:latest"), {"nginx-proxy-manager"})
        self.assertEqual(noms_d_image("ghcr.io/nextcloud/nextcloud-appapi-harp:release"),
                         {"nextcloud-appapi-harp"}, "l'éditeur ne nomme pas le logiciel")


class PileCase(LivraisonCase, JugementCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        # La base d'essai peut porter une vraie pile (une copie d'une base
        # réelle) : on ne croise que les logiciels de l'essai.
        cls.env["hosting.software"].search([]).write({"flux_ignorer": True})
        cls.u_atelier.groups_id = [(4, cls.env.ref("hosting_management.group_hosting_manager").id)]
        cls.client = cls.env["res.partner"].create({"name": "Client Exposé"})
        cls.serveur = cls.env["hosting.server"].create({
            "name": "essai-flux", "code": "SRV-FLUX", "hostname": "essai-flux.invalid"})
        Logiciel = cls.env["hosting.software"]
        Version = cls.env["hosting.software.version"]
        cls.nextcloud = Logiciel.create({"name": "Nextcloud Essai", "code": "NCE", "latest_version": "34.0.6"})
        cls.npm = Logiciel.create({"name": "Proxy Essai", "code": "PXE",
                                   "docker_image": "jc21/nginx-proxy-manager:latest",
                                   "flux_alias": "nginx\nopenresty"})
        cls.n8n = Logiciel.create({"name": "n8n", "code": "N8NE"})
        cls.v_nc = Version.create({"software_id": cls.nextcloud.id, "version": "34.0.5"})
        cls.srv_nc = cls._service("Nextcloud du client", cls.nextcloud, cls.v_nc)
        cls.srv_npm = cls._service("Proxy", cls.npm, False)
        cls._service("n8n retiré", cls.n8n, False, state="expired")

    @classmethod
    def _service(cls, nom, logiciel, version, state="active"):
        return cls.env["hosting.service"].create({
            "name": nom, "partner_id": cls.client.id, "server_id": cls.serveur.id,
            "software_id": logiciel.id, "installed_version_id": version and version.id,
            "state": state})


@tagged("post_install", "-at_install")
class TestExposition(PileCase):

    def _expo(self, titre, resume=""):
        ret = self._retenir(self.liste_a, titre)
        ret.element_id.resume = resume
        return ret._flux_evaluer_exposition()

    def test_touche_version_installee(self):
        ret = self._expo("Nextcloud Essai: XSS in Files", "Affects Nextcloud Essai before 34.0.6.")
        self.assertEqual(ret.exposition, "touche")
        self.assertEqual(ret.exposition_service_ids, self.srv_nc)
        self.assertEqual(ret.exposition_partner_ids, self.client)
        self.assertIn("34.0.5", ret.exposition_detail)

    def test_corrige(self):
        ret = self._expo("Nextcloud Essai: old bug", "Fixed in 34.0.2.")
        self.assertEqual(ret.exposition, "corrige")
        self.assertFalse(ret.exposition_service_ids)

    def test_possible_sans_version(self):
        ret = self._expo("DSA-6677-1 nginx - security update")
        self.assertEqual(ret.exposition, "possible", "nginx est dans le proxy, version inconnue")
        self.assertEqual(ret.exposition_logiciel_ids, self.npm)

    def test_alias_jamais_compare_a_la_version_de_l_hote(self):
        """nginx 1.22 sous un proxy en 2.12 : l'alias rend « possible », jamais « corrigé »."""
        v = self.env["hosting.software.version"].create({"software_id": self.npm.id, "version": "2.12.1"})
        self.srv_npm.installed_version_id = v
        ret = self._expo("nginx: request smuggling", "Affects nginx before 1.22.1.")
        self.assertEqual(ret.exposition, "possible")

    def test_reservee_au_groupe_hebergement(self):
        from odoo.exceptions import ValidationError
        cat = self.env.ref("bf_flux_hebergement.categorie_threat_matrix")
        cat.liste_ids = False
        self.u_atelier.groups_id = [(3, self.env.ref("hosting_management.group_hosting_manager").id)]
        with self.assertRaises(ValidationError):
            self._pref(self.liste_a, categorie_id=cat.id, frequence="biquotidien")
        self.assertFalse(cat._flux_permise_a(self.u_atelier))

    def test_retire(self):
        ret = self._expo("CVE-2026-142025 - n8n-io n8n Webhook publish toctou")
        self.assertEqual(ret.exposition, "retire")
        self.assertIn("aucun service", ret.exposition_detail)

    def test_hors_pile(self):
        ret = self._expo("CVE-2026-142650 - Laravel: SQL Injection in Laravel PostgreSQL Query Grammar")
        self.assertEqual(ret.exposition, "hors_pile")

    def test_ignorer(self):
        self.npm.flux_ignorer = True
        self.assertEqual(self._expo("DSA-6677-1 nginx - security update").exposition, "hors_pile")

    def test_mot_entier(self):
        self.assertEqual(self._expo("nginxfoo is not nginx-like").exposition, "hors_pile")

    def test_gen_lit_l_exposition(self):
        self.liste_a.write({"ia_actif": True, "ia_seuil": 0})
        ret = self._retenir(self.liste_a, "Nextcloud Essai flaw", etat="retenu")
        ret.element_id.resume = "before 34.0.6"
        modele = FauxModele(lambda m: {"error": None, "text": json.dumps({"elements": [
            {"id": e["id"], "note": 90, "raison": "Touché."}
            for e in json.loads(m.split("Éléments :\n", 1)[1])]})})
        with self.modele(modele):
            ret._flux_juger()
        self.assertIn("exposition_a_notre_pile", modele.appels[0]["message"])
        self.assertIn("Touché", modele.appels[0]["message"])


@tagged("post_install", "-at_install")
class TestThreatMatrix(PileCase):

    def test_threat_matrix(self):
        cat = self.env.ref("bf_flux_hebergement.categorie_threat_matrix")
        cat.liste_ids = False
        touche = self._retenir(self.liste_a, "Nextcloud Essai: RCE", note=90, raison="Grave.")
        touche.element_id.resume = "before 34.0.6"
        self._retenir(self.liste_a, "DSA-6677-1 nginx - security update", note=75, raison="Proxy.")
        self._retenir(self.liste_a, "Laravel flaw", note=5, raison="Hors pile.")
        self._pref(self.liste_a, categorie_id=cat.id, frequence="biquotidien")
        modele = FauxModele(lambda m: {"error": None, "text": json.dumps({
            "synthese": "Nextcloud est touché.", "points": []})})
        with self.modele(modele):
            mail = self._envoyer()
        self.assertEqual(len(mail), 1)
        corps = mail.body_html
        self.assertIn("Threat Matrix", mail.subject)
        self.assertIn("Nextcloud est touché.", corps)
        self.assertIn("Hors pile ou corrigé", corps, "la matrice a ses colonnes")
        self.assertIn("Notre pile dans ce courriel", corps)
        self.assertIn("Proxy Essai", corps)
        # Le touché d'abord, le possible ensuite, le hors pile en dernier.
        self.assertLess(corps.rindex("Nextcloud Essai: RCE"), corps.rindex("DSA-6677-1"))
        self.assertLess(corps.rindex("DSA-6677-1"), corps.rindex("Laravel flaw"))

    def test_bulletin_ne_garde_que_la_pile(self):
        cat = self.env.ref("bf_flux_hebergement.categorie_bulletin_pile")
        self._retenir(self.liste_a, "DSA-6677-1 nginx - security update")
        self._retenir(self.liste_a, "Laravel flaw")
        self._pref(self.liste_a, categorie_id=cat.id)
        mail = self._envoyer()
        self.assertIn("DSA-6677-1", mail.body_html)
        self.assertNotIn("Laravel flaw", mail.body_html)
        self.assertIn("Versions en retard", mail.body_html, "Nextcloud 34.0.5 contre 34.0.6")

    def test_vue_par_client(self):
        cat = self.env.ref("bf_flux_hebergement.categorie_vue_client")
        ret = self._retenir(self.liste_a, "Nextcloud Essai: RCE")
        ret.element_id.resume = "before 34.0.6"
        self._retenir(self.liste_a, "Laravel flaw")
        self._pref(self.liste_a, categorie_id=cat.id, frequence="hebdomadaire")
        mail = self._envoyer()
        self.assertIn("Client Exposé", mail.body_html)
        self.assertIn("Nextcloud Essai: RCE", mail.body_html)
        self.assertNotIn("Laravel flaw", mail.body_html)
