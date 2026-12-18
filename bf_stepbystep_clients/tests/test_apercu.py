"""La page client vue depuis le tableau : l'aperçu du personnel.

Ce qui compte : l'aperçu montre au personnel la page du client sans jeton ni
code, n'envoie aucun courriel, rend ses formulaires inertes, ne s'ouvre qu'à
qui peut publier ; et la page du client, elle, n'a pas bougé : un membre du
personnel connecté qui ouvre l'adresse à jeton d'un mandat à code se fait
demander le code comme tout le monde.
"""
import re

from odoo.exceptions import AccessError, UserError
from odoo.tests import HttpCase, TransactionCase, new_test_user, tagged

from .test_otp import TITRE_FERME
from .test_portail import NOM_INTERNE, _Mandat, demander_le_code

BANDEAU = "Internal preview"
FIELDSET = re.compile(r'<fieldset class="o_progression_portal_body"([^>]*)>')


def _apercu(projet):
    return "/progression/preview/%s" % projet.id


@tagged("post_install", "-at_install")
class TestApercuDuPortail(HttpCase, _Mandat):

    def setUp(self):
        super().setUp()
        self.projet, self.colonnes = self._mandat(self.env)
        self.projet.partner_id.email = "client@essai.invalid"
        # La page suit la langue du CLIENT : sans elle, celle de la base (le
        # français sur nos locataires) et les textes attendus ne se trouvent pas.
        # Les DEUX langues s'activent : la bascule ne va que vers une langue
        # installée.
        self.env["res.lang"]._activate_lang("fr_CA")
        self.env["res.lang"]._activate_lang("en_US")
        self.projet.partner_id.lang = "en_US"
        self.env["bf.progression.document"].create({
            "name": "Certificat de localisation", "stage_id": self.colonnes[1].id})
        self.projet.action_progression_portal_publish()
        self.projet.progression_otp_required = True
        # La file de courriel tourne en production : éteinte (certains
        # environnements d'essai éteignent les crons), la page refuserait de
        # créer un code, et l'absence de code ne prouverait plus rien.
        self.env.ref("mail.ir_cron_mail_scheduler_action").sudo().active = True
        self.chef = new_test_user(
            self.env, "apercu_chef", groups="project.group_project_manager")

    def _codes(self):
        return self.env["bf.progression.otp"].sudo().search(
            [("project_id", "=", self.projet.id)])

    def _ouvrir(self, url):
        return self.url_open(url, allow_redirects=False)

    def test_l_apercu_montre_la_page_sans_code_ni_courriel(self):
        self.authenticate("apercu_chef", "apercu_chef")
        reponse = self._ouvrir(_apercu(self.projet))
        self.assertEqual(reponse.status_code, 200)
        page = reponse.text
        self.assertIn(BANDEAU, page)
        self.assertIn("Famille Essai", page)
        self.assertIn("Pièces du client", page)
        self.assertIn("Certificat de localisation", page)
        self.assertNotIn(TITRE_FERME, page)
        # Le dossier interne reste dehors, comme sur la page du client.
        self.assertNotIn(NOM_INTERNE, page)
        self.assertNotIn("CONSIGNE INTERNE", page)
        # Ni code, ni appareil retenu : l'aperçu n'écrit rien.
        self.assertFalse(self._codes())
        self.assertFalse(self.env["bf.progression.device"].sudo().search(
            [("project_id", "=", self.projet.id)]))
        self.assertEqual(reponse.headers.get("Referrer-Policy"), "no-referrer")
        self.assertIn("noindex", reponse.headers.get("X-Robots-Tag", ""))

    def test_l_apercu_parle_la_langue_du_client(self):
        self.env["ir.module.module"]._load_module_terms(["bf_stepbystep_clients"], ["fr_CA"])
        self.projet.partner_id.lang = "fr_CA"
        self.authenticate("apercu_chef", "apercu_chef")
        page = self._ouvrir(_apercu(self.projet)).text
        self.assertIn("Aperçu interne", page)
        self.assertIn("Suivi de votre mandat", page)
        self.assertNotIn(BANDEAU, page)

    def test_les_formulaires_de_l_apercu_sont_inertes(self):
        self.authenticate("apercu_chef", "apercu_chef")
        page = self._ouvrir(_apercu(self.projet)).text
        attributs = FIELDSET.search(page)
        self.assertTrue(attributs, "l'enveloppe de la page manque")
        self.assertIn('disabled="disabled"', attributs.group(1))
        # Le formulaire de dépôt est bien DANS l'enveloppe désactivée.
        debut = page.index(attributs.group(0))
        self.assertGreater(page.index("/deposit/"), debut)
        self.assertGreater(page.index("</fieldset>"), page.index("/deposit/"))

    def test_la_page_du_client_n_a_pas_bouge(self):
        """Sans code exigé, la page à jeton s'ouvre sans bandeau ni enveloppe
        désactivée ; avec, elle demande le code, même au personnel connecté."""
        adresse = "/progression/%s/%s" % (
            self.projet.id, self.projet.progression_portal_token)
        self.projet.progression_otp_required = False
        page = self._ouvrir(adresse).text
        self.assertNotIn(BANDEAU, page)
        attributs = FIELDSET.search(page)
        self.assertTrue(attributs)
        self.assertNotIn("disabled", attributs.group(1))

        self.projet.progression_otp_required = True
        self.authenticate("apercu_chef", "apercu_chef")
        page = self._ouvrir(adresse).text
        self.assertIn(TITRE_FERME, page)
        self.assertNotIn("Pièces du client", page)
        # le chargement n'envoie rien, le bouton est là.
        self.assertFalse(self._codes())
        self.assertIn("/envoyer", page)
        # 🔴 Le témoin positif : dans CE montage, le bouton fait bien naître un
        # code. Sans lui, « aucun code » après l'aperçu passerait aussi bien si
        # la création d'un code était impossible ici.
        demander_le_code(self, self.projet)
        self.assertTrue(self._codes())

    def test_l_apercu_ne_s_ouvre_qu_a_qui_peut_publier(self):
        url = _apercu(self.projet)
        # Sans session : la connexion, et rien du mandat.
        reponse = self._ouvrir(url)
        self.assertIn(reponse.status_code, (302, 303))
        self.assertIn("/web/login", reponse.headers.get("Location", ""))

        new_test_user(self.env, "apercu_usager", groups="project.group_project_user")
        self.authenticate("apercu_usager", "apercu_usager")
        self.assertEqual(self._ouvrir(url).status_code, 404)

        new_test_user(self.env, "apercu_portail", groups="base.group_portal")
        self.authenticate("apercu_portail", "apercu_portail")
        self.assertEqual(self._ouvrir(url).status_code, 404)

        self.authenticate("apercu_chef", "apercu_chef")
        self.assertEqual(self._ouvrir(_apercu(self.projet) + "0000").status_code, 404)
        self.assertFalse(self._codes())

    def test_l_apercu_refuse_l_administrateur_d_une_autre_societe(self):
        """Le groupe ne dit rien de la société : sans le droit d'écrire CE
        projet, l'aperçu ne s'ouvre pas."""
        autre = self.env["res.company"].create({"name": "Autre société d'essai"})
        new_test_user(
            self.env, "apercu_chef_autre", groups="project.group_project_manager",
            company_id=autre.id, company_ids=[(6, 0, [autre.id])])
        self.projet.company_id = self.env.company
        self.authenticate("apercu_chef_autre", "apercu_chef_autre")
        self.assertEqual(self._ouvrir(_apercu(self.projet)).status_code, 404)
        self.assertFalse(self._codes())

    def test_page_depubliee_ou_mandat_archive(self):
        self.authenticate("apercu_chef", "apercu_chef")
        self.projet.action_progression_portal_unpublish()
        self.assertEqual(self._ouvrir(_apercu(self.projet)).status_code, 404)
        self.projet.action_progression_portal_publish()
        self.projet.active = False
        self.assertEqual(self._ouvrir(_apercu(self.projet)).status_code, 404)


@tagged("post_install", "-at_install")
class TestBoutonDuTableau(TransactionCase, _Mandat):

    def setUp(self):
        super().setUp()
        self.tableau = self.env["bf.stepbystep.dashboard"]
        self.projet, _colonnes = self._mandat(self.env)
        self.chef = new_test_user(
            self.env, "tableau_chef", groups="project.group_project_manager")
        self.usager = new_test_user(
            self.env, "tableau_usager", groups="project.group_project_user")

    def _carte(self, usager):
        donnees = self.tableau.with_user(usager).get_dashboard_data()
        carte = next(p for p in donnees["projects"] if p["id"] == self.projet.id)
        return donnees, carte

    def test_la_carte_dit_si_la_page_existe(self):
        donnees, carte = self._carte(self.chef)
        self.assertFalse(carte["portal_published"])
        self.assertTrue(donnees["can_view_client_portal"])
        self.projet.action_progression_portal_publish()
        _donnees, carte = self._carte(self.chef)
        self.assertTrue(carte["portal_published"])
        detail = self.tableau.with_user(self.chef).get_client_detail(self.projet.id)
        self.assertTrue(detail["project"]["portal_published"])
        self.assertTrue(detail["project"]["can_view_client_portal"])

    def test_le_bouton_n_est_offert_qu_a_qui_peut_publier(self):
        self.projet.action_progression_portal_publish()
        donnees, _carte = self._carte(self.usager)
        self.assertFalse(donnees["can_view_client_portal"])
        detail = self.tableau.with_user(self.usager).get_client_detail(self.projet.id)
        self.assertFalse(detail["project"]["can_view_client_portal"])

    def test_voir_ouvre_l_apercu_jamais_l_adresse_a_jeton(self):
        self.projet.action_progression_portal_publish()
        action = self.tableau.with_user(self.chef).action_open_client_portal(self.projet.id)
        self.assertEqual(action["type"], "ir.actions.act_url")
        self.assertEqual(action["target"], "new")
        self.assertEqual(action["url"], "/progression/preview/%s" % self.projet.id)
        self.assertNotIn(self.projet.progression_portal_token, action["url"])

    def test_copier_rend_l_adresse_du_client(self):
        self.projet.action_progression_portal_publish()
        adresse = self.tableau.with_user(self.chef).get_client_portal_url(self.projet.id)
        self.assertTrue(adresse.endswith(
            "/progression/%s/%s" % (self.projet.id, self.projet.progression_portal_token)))

    def test_les_deux_gestes_sont_gardes(self):
        """Le bouton masqué ne ferme rien : les méthodes sont publiques, donc
        appelables par RPC. Sans le droit, l'adresse privée ne sort pas."""
        self.projet.action_progression_portal_publish()
        for geste in ("action_open_client_portal", "get_client_portal_url"):
            with self.assertRaises(AccessError):
                getattr(self.tableau.with_user(self.usager), geste)(self.projet.id)
        portail = new_test_user(self.env, "tableau_portail", groups="base.group_portal")
        with self.assertRaises(AccessError):
            self.tableau.with_user(portail).get_client_portal_url(self.projet.id)

    def test_les_deux_gestes_refuses_a_une_autre_societe(self):
        self.projet.company_id = self.env.company
        self.projet.action_progression_portal_publish()
        autre = self.env["res.company"].create({"name": "Autre société d'essai"})
        chef_autre = new_test_user(
            self.env, "tableau_chef_autre", groups="project.group_project_manager",
            company_id=autre.id, company_ids=[(6, 0, [autre.id])])
        for geste in ("action_open_client_portal", "get_client_portal_url"):
            with self.assertRaises(AccessError):
                getattr(self.tableau.with_user(chef_autre), geste)(self.projet.id)

    def test_page_non_publiee_refusee(self):
        for geste in ("action_open_client_portal", "get_client_portal_url"):
            with self.assertRaises(UserError):
                getattr(self.tableau.with_user(self.chef), geste)(self.projet.id)
        self.assertFalse(self.projet.sudo().progression_portal_token)
