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

    def test_bornes_des_avis_du_centre_canadien(self):
        """La formule de tous les bulletins du Centre canadien pour la cybersécurité.

        « antérieures à la version X » ne se lisait pas : des centaines de bornes
        perdues, et chaque avis PHP restait « possible » (AV26-1299)."""
        php = ("PHP\nVersions antérieures à la version 8.2.37\n"
               "Versions antérieures à la version 8.5.14\nVersions antérieures à la version 8.6.1")
        self.assertEqual(bornes(php), [("avant", (8, 2, 37)), ("avant", (8, 5, 14)), ("avant", (8, 6, 1))])
        self.assertEqual(verdict_version((8, 5, 14), bornes(php), branche_exigee=True), "corrige")
        self.assertEqual(verdict_version((8, 5, 12), bornes(php), branche_exigee=True), "touche")
        self.assertEqual(verdict_version((8, 1, 30), bornes(php), branche_exigee=True), "touche",
                         "branche 8.1 non listée, plus vieille que toute borne")
        self.assertEqual(bornes("Versions antérieures à la versions 4.2.1"), [("avant", (4, 2, 1))])

    def test_liste_de_versions_jamais_lue_comme_corrigee(self):
        """« aux versions A, B et C » : lire A seul rendait « corrigé » une version
        vulnérable de la branche de C. Tant que la liste n'est pas lue en entier,
        rien n'est tranché : « possible »."""
        liste = "PHP\nVersions antérieures aux versions 8.3.38, 8.4.29 et 8.5.14"
        self.assertNotEqual(verdict_version((8, 5, 12), bornes(liste), branche_exigee=True), "corrige")
        self.assertNotEqual(verdict_version((8, 4, 20), bornes(liste), branche_exigee=True), "corrige")
        for liste in ("PHP prior to versions 8.3.38, 8.4.29 and 8.5.14",
                      "PHP before version 8.3.38, 8.4.29 and 8.5.14",
                      "PHP\nVersions antérieures à la version 8.3.38, 8.4.29 et 8.5.14",
                      "PHP fixed in 8.3.38, 8.5.14",
                      "PHP up to 8.3.37 or 8.5.13"):
            self.assertEqual(bornes(liste), [], liste)
            self.assertNotEqual(verdict_version((8, 5, 12), bornes(liste), branche_exigee=True), "corrige", liste)
        # Une branche citée ensuite n'est pas une liste : les deux bornes restent lues.
        self.assertEqual(bornes("Swoole before 6.1.14 and 6.2.x before 6.2.7"),
                         [("avant", (6, 1, 14)), ("avant", (6, 2, 7))])
        egales = "Odoo\nVersions antérieures ou égales à la version 18.0"
        self.assertNotEqual(verdict_version(version_tuple("18.0-20260119"), bornes(egales)), "corrige")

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


@tagged("post_install", "-at_install")
class TestProduitsVoisins(PileCase):
    """Un produit voisin porte notre nom dans le sien.

    Textes réels : trois CVE ONLYOFFICE Workspace (alertées « touché » sur
    un ONLYOFFICE Docs 10.0.0), le paquet OnlyOffice de Zimbra et NGINX Unit."""

    WS_118 = ("CVE-2026-142118 - Authentication Token Forgery Due to a Shared Default Signing Key",
              "Description : ONLYOFFICE Workspace versions 12.8.0 and earlier use a shared default key "
              "to sign authentication tokens. An unauthenticated remote attacker who knows this key can "
              "forge authentication tokens and obtain administrator-level access to the Workspace portal.")
    WS_119 = ("CVE-2026-142119 - Unauthenticated Remote Code Execution Through ASP.NET ViewState",
              "Description : ONLYOFFICE Workspace versions 12.8 and earlier running on Mono do not "
              "validate the integrity of ViewState data on the affected authentication page.")
    WS_121 = ("CVE-2026-142121 - Privilege Escalation from the ONLYOFFICE Service Account to Container Root",
              "Description : ONLYOFFICE Workspace Docker deployments version 12.8 and earlier allow the "
              "onlyoffice service account to execute service-management commands with excessive "
              "passwordless sudo privileges.")
    ZIMBRA = ("CVE-2026-137853 - Zimbra Collaboration Suite OnlyOffice Package Local Privilege "
              "Escalation via Service-Writable zmonlyofficeconfig Helper",
              "A local privilege escalation vulnerability in the OnlyOffice packaging of Zimbra "
              "Collaboration Suite (ZCS) allows the Unix zimbra account to execute arbitrary commands "
              "as root. Affects Zimbra 10.1.x before 10.1.9.")
    UNIT = ("CVE-2026-144468 - NGINX Unit 1.29.0 through 1.35.0 and FreeUnit before 1.37.2 Local "
            "Privilege Escalation via setup-unit Spoofed unitd Process Title",
            "NGINX Unit 1.29.0 through 1.35.0 and the FreeUnit fork before 1.37.2 contain an OS command "
            "injection vulnerability in the tools/setup-unit helper.")

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.oo = cls.env["hosting.software"].create({
            "name": "ONLYOFFICE", "code": "OOE", "docker_image": "onlyoffice/documentserver:latest"})
        v = cls.env["hosting.software.version"].create({"software_id": cls.oo.id, "version": "10.0.0"})
        cls.srv_oo = cls._service("Docs", cls.oo, v)

    def _expo(self, titre, resume=""):
        ret = self._retenir(self.liste_a, titre)
        ret.element_id.resume = resume
        return ret._flux_evaluer_exposition()

    def _voisins(self, *noms):
        self.oo.flux_voisins = "\n".join(noms)

    def test_temoin_sans_voisin_declare(self):
        """Sans voisin déclaré, le défaut d'origine : touché."""
        self.assertEqual(self._expo(*self.WS_121).exposition, "touche")
        self.assertEqual(self._expo(*self.WS_118).exposition, "touche")

    def test_workspace_seul_hors_pile(self):
        self._voisins("ONLYOFFICE Workspace", "Community Server", "Zimbra")
        for titre, resume in (self.WS_118, self.WS_119):
            ret = self._expo(titre, resume)
            self.assertEqual(ret.exposition, "hors_pile", titre)
            self.assertFalse(ret.exposition_service_ids)

    def test_nom_seul_ailleurs_plafonne_a_possible(self):
        """142121 nomme « the ONLYOFFICE Service Account » hors du nom voisin."""
        self._voisins("ONLYOFFICE Workspace")
        ret = self._expo(*self.WS_121)
        self.assertEqual(ret.exposition, "possible")
        self.assertEqual(ret.exposition_service_ids, self.srv_oo)
        self.assertIn("ONLYOFFICE Workspace", ret.exposition_detail)
        self.assertIn("10.0.0", ret.exposition_detail)

    def test_zimbra_plafonne_a_possible(self):
        self._voisins("Zimbra")
        self.assertEqual(self._expo(*self.ZIMBRA).exposition, "possible")

    def test_avis_mixte_plafonne_sans_perdre(self):
        """Un bulletin qui nomme les deux produits : ni touché, ni perdu."""
        texte = "ONLYOFFICE Docs before 10.0.1 and ONLYOFFICE Workspace through 12.8 are affected."
        self.assertEqual(self._expo("Bulletin A", texte).exposition, "touche", "témoin")
        self._voisins("ONLYOFFICE Workspace")
        ret = self._expo("Bulletin B", texte)
        self.assertEqual(ret.exposition, "possible")

    def test_notre_produit_seul_reste_touche(self):
        self._voisins("ONLYOFFICE Workspace", "Zimbra")
        ret = self._expo("ONLYOFFICE Docs: XSS", "ONLYOFFICE Docs before 10.0.1 is affected.")
        self.assertEqual(ret.exposition, "touche")
        self.assertNotIn("voisin", ret.exposition_detail)

    def test_corrige_reste_corrige(self):
        self._voisins("ONLYOFFICE Workspace")
        ret = self._expo("ONLYOFFICE bulletin", "ONLYOFFICE Workspace and ONLYOFFICE Docs, fixed in 9.2.0.")
        self.assertEqual(ret.exposition, "corrige")

    def test_graphies_du_nom_voisin(self):
        self._voisins("ONLYOFFICE Workspace")
        for texte in ("onlyoffice-workspace 12.8 and earlier", "OnlyOffice  Workspace 12.8 and earlier",
                      "ONLYOFFICE_Workspace 12.8 and earlier"):
            self.assertEqual(self._expo(texte).exposition, "hors_pile", texte)
        self.assertEqual(self._expo("ONLYOFFICE Workspaces 12.8 and earlier").exposition, "touche",
                         "mot entier : Workspaces n'est pas le voisin")

    def test_alias_nginx_unit(self):
        self.npm.flux_voisins = "NGINX Unit\nFreeUnit"
        self.assertEqual(self._expo(*self.UNIT).exposition, "hors_pile")
        mixte = self._expo("F5 quarterly", "NGINX Unit before 1.35.1 and nginx before 1.31.9 are affected.")
        self.assertEqual(mixte.exposition, "possible")
        self.assertIn("NGINX Unit", mixte.exposition_detail)

    def test_alias_sans_voisin_temoin(self):
        self.assertEqual(self._expo(*self.UNIT).exposition, "possible",
                         "sans voisin, nginx est trouvé dans « NGINX Unit »")

    def test_voisin_ne_peut_etre_notre_nom(self):
        from odoo.exceptions import ValidationError
        for nom in ("OnlyOffice", "  onlyoffice ", "documentserver", "ab"):
            with self.assertRaises(ValidationError, msg=nom), self.cr.savepoint():
                self.oo.flux_voisins = nom
        # Une PARTIE de notre nom effacerait notre nom de chaque texte (relecture adverse).
        for nom in ("nginx", "Proxy", "proxy  essai", "nginx-proxy manager"):
            with self.assertRaises(ValidationError, msg=nom), self.cr.savepoint():
                self.npm.flux_voisins = nom
        self.npm.flux_voisins = "NGINX Unit\nFreeUnit\nMbed TLS"
        self.oo.flux_voisins = "ONLYOFFICE Workspace\nCommunity Server\nZimbra"

    def test_plafond_n_expose_que_les_services_touches(self):
        """Relecture adverse : le plafond exposait aussi le service déjà corrigé,
        ce qui faisait sauter un « Corrigé chez nous » tranché sur l'autre."""
        v2 = self.env["hosting.software.version"].create({"software_id": self.oo.id, "version": "10.0.2"})
        srv_b = self._service("Docs B", self.oo, v2)
        texte = "ONLYOFFICE Docs before 10.0.1 and ONLYOFFICE Workspace through 12.8 are affected."
        ret = self._expo("Bulletin C", texte)
        self.assertEqual(ret.exposition, "touche")
        self.assertEqual(ret.exposition_service_ids, self.srv_oo)
        ret._flux_trancher("Rétroporté sur A.")
        self.assertEqual(ret.exposition, "corrige")
        self._voisins("ONLYOFFICE Workspace")
        ret._flux_evaluer_exposition()
        self.assertEqual(ret.exposition, "corrige", "la décision tient : B n'est pas exposé")
        autre = self._expo("Bulletin D", texte)
        self.assertEqual(autre.exposition, "possible")
        self.assertEqual(autre.exposition_service_ids, self.srv_oo, "B (10.0.2) n'est pas exposé")
        self.assertNotIn(srv_b, autre.exposition_service_ids)

    # CVE de NGINX Gateway Fabric : le corps parle du nginx que le produit embarque.
    NGF = ("CVE-2026-133570 - NGINX Gateway Fabric Vulnerability",
           "A vulnerability in NGINX Gateway Fabric may allow an authenticated attacker to inject "
           "arbitrary NGINX directives into that Gateway's data-plane configuration. An authenticated "
           "attacker may execute code with the privileges of the NGINX proxy process.")

    def test_titre_du_voisin_seul_hors_pile(self):
        """Le titre ne nomme que le voisin : hors pile, même si le corps nomme nginx."""
        ret = self._expo(*self.NGF)
        self.assertEqual(ret.exposition, "possible", "témoin sans voisin")
        self.npm.flux_voisins = "NGINX Gateway Fabric"
        ret._flux_evaluer_exposition()
        self.assertEqual(ret.exposition, "hors_pile")
        self.assertFalse(ret.exposition_service_ids)
        self.assertFalse(ret.exposition_logiciel_ids)

    def test_titre_qui_nous_nomme_aussi_reste_plafonne(self):
        """Le titre nomme le voisin ET le nôtre : le corps décide, au plus « possible »."""
        self.npm.flux_voisins = "NGINX Gateway Fabric"
        ret = self._expo("NGINX Gateway Fabric and nginx: request smuggling",
                         "NGINX Gateway Fabric before 2.9.2 and nginx before 1.31.9 are affected.")
        self.assertEqual(ret.exposition, "possible")
        self.assertIn("NGINX Gateway Fabric", ret.exposition_detail)

    def test_titre_sans_voisin_lit_le_corps(self):
        """Un bulletin d'éditeur (« Bulletin de sécurité F5 ») : le titre ne décide rien."""
        self.npm.flux_voisins = "NGINX Gateway Fabric"
        corps = "NGINX Gateway Fabric before 2.9.2. The NGINX proxy process may crash."
        self.assertEqual(self._expo("Bulletin de sécurité F5 (A)", corps).exposition, "possible")
        self.assertEqual(self._expo("Bulletin de sécurité F5 (B)",
                                    "BIG-IP; NGINX Gateway Fabric before 2.9.2.").exposition, "hors_pile")

    def test_titre_du_voisin_ne_masque_pas_les_autres_logiciels(self):
        """Le voisin de NPM n'écarte que NPM : ONLYOFFICE nommé au titre reste lu."""
        self.npm.flux_voisins = "NGINX Gateway Fabric"
        ret = self._expo("NGINX Gateway Fabric and ONLYOFFICE Docs: XSS",
                         "ONLYOFFICE Docs before 10.0.1 is affected.")
        self.assertEqual(ret.exposition, "touche")
        self.assertEqual(ret.exposition_logiciel_ids, self.oo)

    def test_titres_onlyoffice_inchanges(self):
        """142121 nomme ONLYOFFICE seul au titre, Zimbra y nomme OnlyOffice : la règle
        du titre ne les touche pas, ils restent « possible »."""
        self._voisins("ONLYOFFICE Workspace", "Zimbra")
        self.assertEqual(self._expo(*self.WS_121).exposition, "possible")
        self.assertEqual(self._expo(*self.ZIMBRA).exposition, "possible")

    def test_corps_qui_nomme_notre_logiciel_jamais_ecarte_par_le_titre(self):
        """Retirer « ONLYOFFICE Workspace » du titre emporte le
        préfixe, et « and Docs » ne nous nomme plus. Le corps nomme notre logiciel
        avec une version touchée : l'avis reste « possible », comme avant la règle."""
        self._voisins("ONLYOFFICE Workspace", "Zimbra")
        ret = self._expo("ONLYOFFICE Workspace and Docs: stored XSS",
                         "ONLYOFFICE Docs before 10.0.1 and ONLYOFFICE Workspace through 12.8 are affected.")
        self.assertEqual(ret.exposition, "possible")
        self.assertEqual(ret.exposition_service_ids, self.srv_oo)
        zimbra = self._expo("Zimbra Collaboration 10.1.10 Security Update",
                            "Fixes the bundled ONLYOFFICE Docs before 10.0.1.")
        self.assertEqual(zimbra.exposition, "possible")
        ws = self._expo("ONLYOFFICE Workspace: XSS",
                        "ONLYOFFICE Workspace 12.8 and the ONLYOFFICE service account are affected.")
        self.assertEqual(ws.exposition, "possible", "notre nom propre reste dans le corps")

    def test_titre_du_voisin_graphie_a_tirets(self):
        self.npm.flux_voisins = "NGINX Gateway Fabric"
        ret = self._expo("nginx-gateway-fabric: data-plane injection", self.NGF[1])
        self.assertEqual(ret.exposition, "hors_pile")

    def test_gen_lit_le_voisin(self):
        self._voisins("ONLYOFFICE Workspace")
        ret = self._expo(*self.WS_121)
        self.assertIn("ONLYOFFICE Workspace", ret._flux_donnees_ia()["exposition_a_notre_pile"])
