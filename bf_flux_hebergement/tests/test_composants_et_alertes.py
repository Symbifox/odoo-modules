# -*- coding: utf-8 -*-
"""Composants relevés, alerte sur « touché », objet, tâche, modèle de la pile."""
import json

from odoo.exceptions import AccessError, UserError
from odoo.tests.common import tagged

from odoo.addons.bf_flux_ia.tests.test_jugement import FauxModele

from .test_exposition import PileCase


GROUPE_HEB = "hosting_management.group_hosting_manager"


@tagged("post_install", "-at_install")
class TestComposants(PileCase):

    def _expo(self, titre, resume=""):
        ret = self._retenir(self.liste_a, titre)
        ret.element_id.resume = resume
        return ret._flux_evaluer_exposition()

    def test_composant_releve_tranche_l_alias(self):
        self.env["hosting.service"]._flux_poser_composants({self.srv_npm.id: {"nginx": "1.25.3"}})
        ret = self._expo("nginx: request smuggling", "Affects nginx before 1.27.4.")
        self.assertEqual(ret.exposition, "touche")
        self.assertEqual(ret.exposition_service_ids, self.srv_npm)
        self.assertIn("(nginx 1.25.3)", ret.exposition_detail)
        corrige = self._expo("nginx: old flaw", "Affects nginx before 1.20.0.")
        self.assertEqual(corrige.exposition, "corrige")

    def test_composant_autre_branche_reste_possible(self):
        """L'avis PostgreSQL AV26-1211 visait psqlODBC « jusqu'à 18.00.0006 » :
        un serveur 15.19 n'est pas touché pour autant."""
        self.env["hosting.service"]._flux_poser_composants({self.srv_npm.id: {"nginx": "1.25.3"}})
        ret = self._expo("Bulletin nginx", "nginx est touché : ngx-odbc, versions jusqu'à la version 18.00.0006")
        self.assertEqual(ret.exposition, "possible")

    def test_releve_perime_ne_tranche_plus(self):
        from datetime import timedelta
        self.env["hosting.service"]._flux_poser_composants({self.srv_npm.id: {"nginx": "1.25.3"}})
        self.srv_npm.flux_composant_ids.releve_le -= timedelta(days=4)
        ret = self._expo("nginx: request smuggling", "Affects nginx before 1.27.4.")
        self.assertEqual(ret.exposition, "possible")

    def test_notes_de_version_ne_sont_pas_une_faille(self):
        self.nextcloud.github_repo = "nextcloud/server"
        src = self.env["bf.flux.source"].create({
            "name": "Versions", "url": "https://github.com/nextcloud/server/releases.atom"})
        ret = self._retenir(self.liste_a, "Nextcloud Essai v34.0.6")
        ret.element_id.write({"resume": "Upgrade to 34.0.6 for the fix.", "source_ids": [(6, 0, src.ids)]})
        self.assertEqual(ret._flux_evaluer_exposition().exposition, "possible")

    def test_sans_releve_reste_possible(self):
        ret = self._expo("nginx: request smuggling", "Affects nginx before 1.27.4.")
        self.assertEqual(ret.exposition, "possible")
        self.assertIn("nginx, version inconnue", ret.exposition_detail)

    def test_poser_composants(self):
        Service = self.env["hosting.service"]
        self.assertEqual(Service._flux_poser_composants(
            {self.srv_npm.id: {"NGINX": "1.25.3", "openssl": "pas une version"}, 999999: {"x": "1.0"}}), 1)
        self.assertEqual(self.srv_npm.flux_composant_ids.mapped("nom"), ["nginx"], "nom normalisé, version refusée")
        self.assertEqual(Service._flux_poser_composants({self.srv_npm.id: {"nginx": "1.25.3"}}), 0)
        Service._flux_poser_composants({self.srv_npm.id: {"openssl": "3.0.15"}})
        self.assertEqual(len(self.srv_npm.flux_composant_ids), 2, "un relevé partiel n'efface rien")

    def test_a_relever(self):
        self.srv_npm.write({"docker_container": "npm-essai", "docker_host": "essai-flux.exemple.test"})
        self.assertNotIn("npm-essai", str(self.env["hosting.service"]._flux_a_relever("ailleurs")))
        a_relever = self.env["hosting.service"]._flux_a_relever("essai-flux")
        self.assertIn({"service": self.srv_npm.id, "conteneur": "npm-essai", "noms": ["nginx", "openresty"]},
                      a_relever)


@tagged("post_install", "-at_install")
class TestAlerteTouche(PileCase):

    def setUp(self):
        super().setUp()
        self.env["bf.flux.liste"].search([]).write({"alerte_active": False, "flux_alerte_touche": False})
        # Le plafond du locataire compte les vraies alertes d'une base copiée.
        self.env["ir.config_parameter"].sudo().set_param("bf_flux_ia.alertes_par_jour_max", "0")
        self.gestion_heb = self.env.ref("hosting_management.group_hosting_manager")
        # Une base copiée d'une base réelle porte ses vraies alertes : on ne
        # compte que celles de l'essai.
        self._dernier_courriel = self.env["mail.mail"].sudo().search([], order="id desc", limit=1).id or 0
        # u_atelier gère l'Hébergement ; u_gestion, non.
        for liste in (self.liste_a, self.liste_b):
            liste.write({"ia_actif": True, "ia_seuil": 0, "flux_alerte_touche": True,
                         "alerte_user_ids": [(6, 0, (self.u_atelier | self.u_gestion).ids)]})

    def _alertes(self):
        return super()._alertes().filtered(lambda m: m.id > self._dernier_courriel)

    def _juger(self, retenues, note=70, urgence="aucune"):
        modele = FauxModele(lambda m: {"error": None, "text": json.dumps({"elements": [
            {"id": e["id"], "note": note, "raison": "Peu urgent selon Gen.", "urgence": urgence}
            for e in json.loads(m.split("Éléments :\n", 1)[1])]})})
        with self.modele(modele):
            for ret in retenues:
                ret._flux_juger()

    def _touche(self, liste, titre="Nextcloud Essai: RCE (CVE-2026-5555)"):
        ret = self._retenir(liste, titre, etat="a_juger")
        ret.element_id.resume = "Affects Nextcloud Essai before 34.0.6."
        return ret

    def test_touche_alerte_sans_attendre_la_gestion_seulement(self):
        ret = self._touche(self.liste_a)
        self._juger(ret)
        self.assertEqual(ret.alerte_etat, "envoyee", "touché : alerte sans que Gen le dise urgent")
        alerte = self._alertes()
        self.assertEqual(len(alerte), 1)
        self.assertEqual(alerte.recipient_ids, self.u_atelier.partner_id,
                         "l'alerte dit notre pile : jamais à qui ne gère pas l'Hébergement")
        self.assertIn("Touche notre pile", alerte.body_html)
        self.assertIn("Peu urgent selon Gen.", alerte.body_html)

    def test_gen_a_le_veto(self):
        """Un avis Zimbra « OnlyOffice Package » : touché par la version de
        Zimbra, noté 30 par Gen qui lisait l'exposition. Aucune alerte, et un
        élément écarté le reste."""
        self.liste_a.write({"ia_seuil": 50, "alerte_active": True})
        ecarte = self._touche(self.liste_a)
        self._juger(ecarte, note=30, urgence="alerte")
        self.assertEqual(ecarte.etat, "ecarte")
        self.liste_a.ia_seuil = 0
        faible = self._touche(self.liste_a, "Nextcloud Essai: autre (CVE-2026-6666)")
        self._juger(faible, note=40)
        self.assertEqual(faible.etat, "retenu", "livré dans la Threat Matrix")
        self.assertFalse(faible.alerte_etat)
        self.assertFalse(self._alertes())

    def test_une_seule_alerte_par_personne_et_par_cve(self):
        a = self._touche(self.liste_a)
        b = self._touche(self.liste_b, "Debian: nextcloud essai CVE-2026-5555")
        self._juger(a | b)
        self.assertEqual(len(self._alertes()), 1)
        self.assertEqual(b.alerte_etat, "doublon")

    def test_une_autre_personne_est_alertee(self):
        self.u_projet.groups_id = [(4, self.gestion_heb.id)]
        self.liste_b.alerte_user_ids = [(6, 0, (self.u_atelier | self.u_projet).ids)]
        a = self._touche(self.liste_a)
        b = self._touche(self.liste_b, "Debian: nextcloud essai CVE-2026-5555")
        self._juger(a | b)
        self.assertEqual(b.alerte_etat, "envoyee")
        self.assertEqual(b.alerte_mail_id.recipient_ids, self.u_projet.partner_id,
                         "déjà alertée, l'atelier ne l'est pas deux fois")

    def test_sans_gestionnaire(self):
        self.liste_a.alerte_user_ids = [(6, 0, self.u_gestion.ids)]
        ret = self._touche(self.liste_a)
        self._juger(ret)
        self.assertEqual(ret.alerte_etat, "sans_destinataire")
        self.assertFalse(self._alertes())

    def test_produit_voisin_n_alerte_pas(self):
        """CVE-2026-142121 (ONLYOFFICE Workspace) alertait « touché » sur un
        ONLYOFFICE Docs 10.0.0. Témoin d'abord : sans voisin déclaré, elle alerte."""
        oo = self.env["hosting.software"].create({"name": "ONLYOFFICE", "code": "OOA"})
        v = self.env["hosting.software.version"].create({"software_id": oo.id, "version": "10.0.0"})
        self._service("Docs", oo, v)
        titre = "CVE-2026-142121 - Privilege Escalation from the ONLYOFFICE Service Account to Container Root"
        resume = ("ONLYOFFICE Workspace Docker deployments version 12.8 and earlier allow the "
                  "onlyoffice service account to execute service-management commands.")
        temoin = self._retenir(self.liste_a, titre, etat="a_juger")
        temoin.element_id.resume = resume
        self._juger(temoin, note=95)
        self.assertEqual(temoin.alerte_etat, "envoyee", "témoin : le défaut d'origine")
        oo.flux_voisins = "ONLYOFFICE Workspace"
        ret = self._retenir(self.liste_b, titre.replace("142121", "142199"), etat="a_juger")
        ret.element_id.resume = resume
        self._juger(ret, note=95)
        self.assertEqual(ret.exposition, "possible")
        self.assertFalse(ret.alerte_etat)

    def test_possible_n_alerte_pas(self):
        ret = self._retenir(self.liste_a, "DSA-6677-1 nginx - security update", etat="a_juger")
        self._juger(ret)
        self.assertFalse(self._alertes())

    def test_liste_qui_refuse(self):
        self.liste_a.flux_alerte_touche = False
        self._juger(self._touche(self.liste_a))
        self.assertFalse(self._alertes())

    def test_par_defaut_aucune_liste_n_alerte(self):
        self.assertFalse(self.env["bf.flux.liste"].create({"name": "Neuve"}).flux_alerte_touche)


@tagged("post_install", "-at_install")
class TestObjetEtTache(PileCase):

    def test_objet_dit_l_essentiel(self):
        cat = self.env.ref("bf_flux_hebergement.categorie_bulletin_pile")
        ret = self._retenir(self.liste_a, "Nextcloud Essai: RCE")
        ret.element_id.resume = "before 34.0.6"
        self._retenir(self.liste_a, "DSA-6677-1 nginx - security update")
        self._retenir(self.liste_a, "DSA-6678-1 nginx - another update")
        self._pref(self.liste_a, categorie_id=cat.id)
        mail = self._envoyer()
        self.assertEqual(mail.subject, "Bulletin de la pile : 1 touché, 2 possibles (3 éléments)")

    def test_tache_de_mise_a_jour(self):
        ret = self._retenir(self.liste_a, "Nextcloud Essai: RCE (CVE-2026-5555)", raison="Grave.")
        ret.element_id.resume = "Affects Nextcloud Essai before 34.0.6."
        ret._flux_evaluer_exposition()
        self.u_atelier.groups_id = [(4, self.env.ref("project.group_project_user").id)]
        ICP = self.env["ir.config_parameter"].sudo()
        ICP.set_param("bf_flux_hebergement.projet_taches_id", "")
        with self.assertRaises(UserError):
            ret.with_user(self.u_atelier).action_creer_tache()
        ICP.set_param("bf_flux_hebergement.projet_taches_id", str(self.projet.id))
        action = ret.with_user(self.u_atelier).action_creer_tache()
        tache = self.env["project.task"].browse(action["res_id"])
        self.assertEqual(tache.project_id, self.projet)
        self.assertEqual(tache.name, "Mise à jour Nextcloud Essai : CVE-2026-5555")
        self.assertEqual(tache.partner_id, self.client)
        self.assertIn("34.0.6", tache.description)
        self.assertIn("Grave.", tache.description)
        self.assertEqual(ret.with_user(self.u_atelier).action_creer_tache()["res_id"], tache.id,
                         "une seule tâche par élément")

    def test_tache_ne_nomme_que_le_touche(self):
        """Umami : la tâche s'appelait « Odoo, PostgreSQL, Umami »,
        PostgreSQL n'étant que possible sous Odoo."""
        self.srv_npm.flux_composant_ids.unlink()
        ret = self._retenir(self.liste_a, "Nextcloud Essai and nginx: CVE-2026-7777", raison="Grave.")
        ret.element_id.resume = "Affects Nextcloud Essai before 34.0.6."
        ret._flux_evaluer_exposition()
        self.assertEqual(ret.exposition, "touche")
        self.assertEqual(ret.exposition_service_ids, self.srv_nc)
        self.assertEqual(ret.exposition_logiciel_ids, self.nextcloud | self.npm)
        self.env["ir.config_parameter"].sudo().set_param(
            "bf_flux_hebergement.projet_taches_id", str(self.projet.id))
        tache = self.env["project.task"].browse(ret.action_creer_tache()["res_id"])
        self.assertEqual(tache.name, "Mise à jour Nextcloud Essai : CVE-2026-7777")

    def test_corrige_chez_nous(self):
        """NPM 2.17.1 : correctifs de nginx 1.31.9 rétroportés sur un openresty
        qui affiche 1.31.8.1. La gestion tranche, pour toutes les listes."""
        a = self._retenir(self.liste_a, "Nextcloud Essai: RCE (CVE-2026-8888)")
        a.element_id.resume = "Affects Nextcloud Essai before 34.0.6."
        b = self.env["bf.flux.retenue"].create({
            "liste_id": self.liste_b.id, "element_id": a.element_id.id, "motifs": "toute la source"})
        (a | b)._flux_evaluer_exposition()
        self.assertEqual(a.exposition, "touche")
        with self.assertRaises(AccessError):
            a.with_user(self.u_gestion).action_marquer_corrige()
        action = a.with_user(self.u_atelier).action_marquer_corrige()
        Trancher = self.env[action["res_model"]].with_user(self.u_atelier).with_context(action["context"])
        with self.assertRaises(UserError):
            Trancher.create({"raison": "  "}).action_confirmer()
        assistant = Trancher.create({"raison": "Correctif rétroporté dans 34.0.5-2"})
        # L'assistant est à son auteur : un autre gestionnaire ne le lit pas.
        self.u_projet.groups_id = [(4, self.env.ref(GROUPE_HEB).id)]
        self.assertFalse(self.env["bf.flux.trancher"].with_user(self.u_projet).search(
            [("id", "=", assistant.id)]))
        # L'avis Debian de la même CVE est un autre élément : la décision vaut
        # pour la faille, lui aussi passe « corrigé ».
        debian = self._retenir(self.liste_a, "Debian DSA: nextcloud essai CVE-2026-8888")
        debian.element_id.resume = "Nextcloud Essai before 34.0.6 is affected."
        debian._flux_evaluer_exposition()
        self.assertEqual(debian.exposition, "touche")
        assistant.action_confirmer()
        self.assertEqual((a | b | debian).mapped("exposition"), ["corrige"] * 3)
        self.assertFalse(a.exposition_service_ids)
        self.assertEqual(a.flux_corrige_par, self.u_atelier)
        self.assertEqual(a.flux_corrige_raison, "Correctif rétroporté dans 34.0.5-2")
        # Ni la raison ni la personne ne partent à Gen.
        donnees = str(a._flux_donnees_ia())
        self.assertNotIn("rétroporté", donnees)
        self.assertNotIn(self.u_atelier.name, donnees)
        (a | b)._flux_evaluer_exposition()
        self.assertEqual(a.exposition, "corrige", "la relecture garde la décision")
        # Un service touché déployé après la décision la rend caduque.
        self._service("Nextcloud d'un nouveau client", self.nextcloud, self.v_nc)
        (a | debian)._flux_evaluer_exposition()
        self.assertEqual((a | debian).mapped("exposition"), ["touche", "touche"])
        self.env["hosting.service"].search([("name", "=", "Nextcloud d'un nouveau client")]).state = "expired"
        (a | debian)._flux_evaluer_exposition()
        self.assertEqual(debian.exposition, "corrige")
        # Rouvrir depuis l'avis Debian rouvre la décision prise sur l'autre avis.
        debian.with_user(self.u_atelier).action_rouvrir_exposition()
        self.assertEqual((a | b | debian).mapped("exposition"), ["touche"] * 3)
        self.assertFalse(a.flux_corrige_le)

    def test_matrice_en_anglais(self):
        """La Threat Matrix d'un destinataire anglais : libellés de la matrice et
        badges dans sa langue, pas en français."""
        if not self.env["res.lang"]._lang_get("en_CA"):
            self.env["res.lang"]._activate_lang("en_CA")
        self.env["ir.module.module"]._load_module_terms(["bf_flux_hebergement"], ["en_CA"], overwrite=True)
        ret = self._retenir(self.liste_a, "Nextcloud Essai: RCE (CVE-2026-9999)")
        ret.element_id.resume = "Affects Nextcloud Essai before 34.0.6."
        ret._flux_evaluer_exposition()
        self.u_atelier.lang = "en_CA"
        tm = self.env.ref("bf_flux_hebergement.categorie_threat_matrix")
        _sujet, corps = tm._flux_rendre(self.u_atelier, ret, "p", 25)
        self.assertIn("Off our stack or fixed", corps)
        self.assertIn("Affected", corps)
        self.assertNotIn("Hors pile ou corrigé", corps)
        # Le détail suit la langue de la société, pas celle de qui relit.
        ret.with_user(self.u_atelier).sudo()._flux_evaluer_exposition()
        self.assertIn("sur 1 service(s) : touché", ret.exposition_detail)
        self.env.company.partner_id.lang = "en_CA"
        ret._flux_evaluer_exposition()
        self.assertIn("affected", ret.exposition_detail)
        self.assertNotIn("touché", ret.exposition_detail)

    def test_tache_reservee(self):
        ret = self._retenir(self.liste_a, "Nextcloud Essai: RCE")
        with self.assertRaises(AccessError):
            ret.with_user(self.u_gestion).action_creer_tache()

    def test_modele_versions_de_la_pile(self):
        self.nextcloud.github_repo = "nextcloud/server"
        self.npm.github_repo = "https://github.com/NginxProxyManager/nginx-proxy-manager/"
        self.n8n.github_repo = "n8n-io/n8n"  # retiré : pas de service actif
        modele = self.env.ref("bf_flux_hebergement.modele_versions_pile")
        urls = [s["url"] for s in modele.with_user(self.u_atelier)._flux_sources()]
        self.assertEqual(urls, [
            "https://github.com/nextcloud/server/releases.atom",
            "https://github.com/NginxProxyManager/nginx-proxy-manager/releases.atom"])
        with self.assertRaises(AccessError):
            modele.with_user(self.u_gestion)._flux_sources()
