"""Deux correctifs du code d'accès (18.0.2.12.1).

L'expéditeur : le code d'un mandat sans société partait sous l'adresse par
défaut de l'instance, celle d'aucune société. Il suit maintenant la société que
la page montre, comme celui d'un mandat qui en a une.

La langue : sur une instance à deux langues, un navigateur hors de la langue
par défaut était renvoyé vers `/<langue>/progression/…`, où le témoin
d'appareil ne suivait pas. Les routes à page ne prennent plus de préfixe, et
une adresse déjà préfixée (un signet) est ramenée sans préfixe.

Et l'expéditeur du responsable (18.0.2.13.1) : sans société, le code part de la
boîte du responsable du mandat quand un serveur sortant la garde telle quelle.
Sous l'adresse de la société seule, Odoo la remplaçait par l'adresse de
notification de l'instance, et le client ne voyait jamais son code.
"""
import re
from unittest.mock import patch
from urllib.parse import urlsplit

from odoo.tests import HttpCase, tagged

from odoo.addons.bf_stepbystep_clients.controllers.portal import ProgressionPortail

from .test_portail import ACTION_ENVOYER, _Mandat, demander_le_code

CODE = "123456"


class _CodeEnVol(_Mandat):
    """Un mandat publié dont la page demande un code, et le courriel du code."""

    def setUp(self):
        super().setUp()
        self.projet, _colonnes = self._mandat(self.env)
        self.projet.partner_id.email = "client@essai.invalid"
        self.projet.action_progression_portal_publish()
        self.projet.progression_otp_required = True
        # Le code ne naît pas quand la file de courriel est éteinte ; les essais
        # éteignent les crons, on la rallume comme en production.
        self.env.ref("mail.ir_cron_mail_scheduler_action").sudo().active = True
        self.env.company.partner_id.email = "bureau@maison-fictive.invalid"
        # ⚠️ Là où `bf_mail_company_voice` est installé, il comble déjà
        # l'expéditeur vide d'un message système par la société courante, et
        # masquait le défaut. Le module ne compte pas sur lui : l'essai l'éteint.
        Message = type(self.env["mail.message"])
        if hasattr(Message, "_bf_company_voice"):
            self.startPatcher(patch.object(Message, "_bf_company_voice", lambda *a, **k: None))
        # Client et instance dans la même langue : ces essais mesurent
        # l'expéditeur, pas le préfixe de langue (essai à part, plus bas).
        self.env["ir.default"].set("res.partner", "lang", "en_US")
        self.projet.partner_id.lang = "en_US"

    def _demander(self):
        # charger la page, puis cliquer « Send me a code ».
        return demander_le_code(self, self.projet, code=CODE)

    def _courriel(self):
        codes = self.env["bf.progression.otp"].sudo().search(
            [("project_id", "=", self.projet.id)])
        self.assertEqual(len(codes), 1, "un code, et un seul, est né")
        courriel = codes.mail_id
        self.assertTrue(courriel, "le code a son courriel")
        return courriel


@tagged("post_install", "-at_install")
class TestExpediteurDuCode(_CodeEnVol, HttpCase):

    def test_sans_societe_le_code_part_sous_l_adresse_de_la_societe_courante(self):
        # Sans responsable : la société courante (le responsable passe devant
        # depuis 18.0.2.13.1, essais plus bas).
        self.projet.company_id = False
        self.projet.user_id = False
        reponse = self._demander()
        self.assertEqual(reponse.status_code, 200, reponse.headers.get("Location"))
        self.assertIn("bureau@maison-fictive.invalid", self._courriel().email_from or "")

    def test_avec_societe_le_code_part_sous_l_adresse_de_la_societe_du_mandat(self):
        # La société du mandat passe AVANT la société courante : le correctif
        # ne doit pas couvrir celle-là de celle-ci.
        autre = self.env["res.company"].create({
            "name": "Autre Maison Fictive", "email": "autre@maison-fictive.invalid"})
        self.projet.company_id = autre
        reponse = self._demander()
        self.assertEqual(reponse.status_code, 200, reponse.headers.get("Location"))
        expediteur = self._courriel().email_from or ""
        self.assertIn("autre@maison-fictive.invalid", expediteur)
        self.assertNotIn("bureau@maison-fictive.invalid", expediteur)

    def test_avec_societe_le_de_du_gabarit_est_respecte(self):
        """Avec une société, le gabarit garde la main sur l'expéditeur."""
        gabarit = self.env.ref("bf_stepbystep_clients.mail_template_progression_otp")
        gabarit.email_from = "Sans réponse <ne-pas-repondre@maison-fictive.invalid>"
        autre = self.env["res.company"].create({
            "name": "Autre Maison Fictive", "email": "autre@maison-fictive.invalid"})
        self.projet.company_id = autre
        self._demander()
        self.assertEqual(self._courriel().email_from,
                         "Sans réponse <ne-pas-repondre@maison-fictive.invalid>")


@tagged("post_install", "-at_install")
class TestExpediteurDuResponsable(_CodeEnVol, HttpCase):
    """18.0.2.13.1 : un mandat sans société envoie le code de la boîte de son
    responsable, si un serveur sortant la garde telle quelle.

    Les serveurs sont posés par l'essai, jamais lus de la base : ceux qu'elle
    porte déjà sont éteints, sinon un serveur réel couvrirait (ou non) les
    adresses fictives et l'essai mesurerait la base. Aucun n'envoie : ils ne
    servent qu'au choix de l'adresse (leur filtre d'expéditeur).
    """

    def setUp(self):
        super().setUp()
        self.env["ir.mail_server"].sudo().search([]).active = False
        self.projet.company_id = False
        self.responsable = self.env["res.users"].create({
            "name": "Responsable Fictif", "login": "responsable-fictif",
            "email": "responsable@maison-fictive.invalid",
            "groups_id": [(6, 0, [self.env.ref("base.group_user").id])],
        })
        self.projet.user_id = self.responsable

    def _serveur(self, nom, from_filter):
        return self.env["ir.mail_server"].sudo().create({
            "name": nom, "smtp_host": "smtp.essai.invalid", "from_filter": from_filter})

    def test_le_code_part_de_la_boite_du_responsable(self):
        """Le défaut d'origine : la société n'a pas de serveur, le code partait
        sous l'adresse de notification et le client ne le voyait pas."""
        self._serveur("Instance", "notifications@instance-fictive.invalid")
        self._serveur("Responsable", "responsable@maison-fictive.invalid")
        reponse = self._demander()
        self.assertEqual(reponse.status_code, 200, reponse.headers.get("Location"))
        expediteur = self._courriel().email_from or ""
        self.assertIn("responsable@maison-fictive.invalid", expediteur)
        self.assertNotIn("bureau@maison-fictive.invalid", expediteur)
        # Et Odoo le garde à l'envoi : c'est la promesse du correctif.
        Serveur = self.env["ir.mail_server"].sudo()
        serveur, _envoyee = Serveur._find_mail_server(expediteur)
        self.assertEqual(serveur.name, "Responsable")

    def test_aucun_serveur_ne_couvre_le_responsable_la_societe_reste(self):
        self._serveur("Société", "bureau@maison-fictive.invalid")
        self.responsable.email = "responsable@autre-domaine.invalid"
        self._demander()
        expediteur = self._courriel().email_from or ""
        self.assertIn("bureau@maison-fictive.invalid", expediteur)
        self.assertNotIn("responsable@", expediteur)

    def test_un_serveur_sans_filtre_ne_couvre_pas_le_responsable(self):
        """Un serveur sans filtre ferait partir le code usurpé, ou sous
        l'adresse de notification : ce n'est pas la boîte du responsable."""
        self._serveur("Relais", False)
        self._demander()
        expediteur = self._courriel().email_from or ""
        self.assertIn("bureau@maison-fictive.invalid", expediteur)
        self.assertNotIn("responsable@", expediteur)

    def test_sans_serveur_le_filtre_de_la_configuration_decide(self):
        self.env["ir.config_parameter"].sudo().set_param(
            "mail.default.from_filter", "maison-fictive.invalid")
        self._demander()
        self.assertIn("responsable@maison-fictive.invalid",
                      self._courriel().email_from or "")

    def test_responsable_sans_adresse_la_societe_reste(self):
        self._serveur("Responsable", "responsable@maison-fictive.invalid")
        self.responsable.email = False
        self._demander()
        expediteur = self._courriel().email_from or ""
        self.assertIn("bureau@maison-fictive.invalid", expediteur)

    def test_avec_societe_le_responsable_ne_passe_pas_devant(self):
        self._serveur("Responsable", "responsable@maison-fictive.invalid")
        autre = self.env["res.company"].create({
            "name": "Autre Maison Fictive", "email": "autre@maison-fictive.invalid"})
        self.projet.company_id = autre
        self._demander()
        expediteur = self._courriel().email_from or ""
        self.assertIn("autre@maison-fictive.invalid", expediteur)
        self.assertNotIn("responsable@", expediteur)


@tagged("post_install", "-at_install")
class TestRoutesSansPrefixeDeLangue(HttpCase, _Mandat):

    def test_les_routes_a_page_refusent_le_prefixe_de_langue(self):
        for nom in ("progression_page", "progression_preview", "progression_code"):
            routage = getattr(ProgressionPortail, nom).original_routing
            self.assertIs(routage.get("multilang"), False, nom)

    def _deux_langues(self):
        """Une instance à deux langues dont la langue par défaut (fr_CA) n'est
        pas celle du navigateur de l'essai (sans `Accept-Language`, Odoo le
        prend en en_US)."""
        fr = self.env["res.lang"]._activate_lang("fr_CA")
        en = self.env["res.lang"]._activate_lang("en_US")
        # Sans `website`, la langue par défaut du routage est celle des contacts
        # (`ir.default`) ; avec lui, celle du site, parmi les langues du site.
        self.env["ir.default"].set("res.partner", "lang", "fr_CA")
        if "website" in self.env:
            self.env["website"].search([]).write({
                "language_ids": [(4, fr.id), (4, en.id)], "default_lang_id": fr.id})
        projet, _colonnes = self._mandat(self.env)
        projet.action_progression_portal_publish()
        return "/progression/%s/%s" % (projet.id, projet.progression_portal_token)

    def test_un_navigateur_hors_de_la_langue_par_defaut_n_est_pas_renvoye(self):
        """Le geste qui cassait le code : un navigateur hors de la langue par
        défaut de l'instance. Le routage d'Odoo le renvoyait en 303 vers
        `/<langue>/progression/…`, où le témoin d'appareil ne suivait pas. La
        décision se prend avant le contrôleur : la langue du client du mandat
        n'y joue aucun rôle."""
        chemin = self._deux_langues()
        reponse = self.url_open(chemin, allow_redirects=False)
        self.assertEqual(reponse.status_code, 200, reponse.headers.get("Location"))

    def test_une_adresse_deja_prefixee_est_ramenee_sans_prefixe(self):
        """Un signet d'avant le correctif, `/en/progression/…` : Odoo n'y trouve
        pas la route, retire le préfixe et servait la page en 200 sous cette
        adresse, où le témoin d'appareil ne suit pas."""
        chemin = self._deux_langues()
        reponse = self.url_open("/en" + chemin + "?message=x", allow_redirects=False)
        self.assertEqual(reponse.status_code, 303, reponse.headers.get("Location"))
        cible = urlsplit(reponse.headers["Location"])
        self.assertEqual(cible.path, chemin)
        self.assertEqual(cible.query, "message=x")
        # La cible ne rebondit pas : pas de boucle.
        self.assertEqual(self.url_open(chemin, allow_redirects=False).status_code, 200)

    def test_une_route_renommee_par_le_site_ne_boucle_pas(self):
        """Une réécriture 308 du site sert la page sous un autre chemin
        (`/suivi/…`) : le renvoi ne doit pas la prendre pour une adresse
        préfixée et la renvoyer vers elle-même."""
        if "website.rewrite" not in self.env:
            self.skipTest("module website absent : pas de réécriture de route")
        modele = "/progression/<int:project_id>/<string:token>"
        self.env["website.route"]._refresh()
        route = self.env["website.route"].search([("path", "=", modele)], limit=1)
        self.assertTrue(route, "la route de la page est recensée par le site")
        self.env["website.rewrite"].create({
            "name": "Suivi", "redirect_type": "308", "route_id": route.id,
            "url_from": modele, "url_to": "/suivi/<int:project_id>/<string:token>"})
        projet, _colonnes = self._mandat(self.env)
        projet.action_progression_portal_publish()
        reponse = self.url_open(
            "/suivi/%s/%s" % (projet.id, projet.progression_portal_token),
            allow_redirects=False)
        self.assertEqual(reponse.status_code, 200, reponse.headers.get("Location"))


TITRE_FERME = "Confirm that it is you"
TITRE_FERME_FR = "Confirmez que c'est bien vous"
JETON_CSRF = re.compile(r'name="csrf_token"\s+value="([^"]+)"')
ACTION_DU_CODE = re.compile(r'action="([^"]*/progression/\d+/[^"/]+/code)"')
NAVIGATEUR = {"en": "en-US,en;q=0.9", "fr": "fr-CA,fr;q=0.9"}


@tagged("post_install", "-at_install")
class TestCodeHorsDeLaLangueParDefaut(HttpCase, _Mandat):
    """Le geste du client tel qu'un navigateur le fait : redirections suivies,
    et le code posté à l'adresse que le formulaire porte."""

    def setUp(self):
        super().setUp()
        Lang = self.env["res.lang"]
        Lang._activate_lang("fr_CA")
        Lang._activate_lang("en_US")
        self.fr = Lang._lang_get("fr_CA")
        self.en = Lang._lang_get("en_US")
        self.env["ir.module.module"]._load_module_terms(["bf_stepbystep_clients"], ["fr_CA"])
        self.env["ir.default"].set("res.partner", "lang", "fr_CA")
        if "website" in self.env:
            self.env["website"].search([]).write({
                "language_ids": [(6, 0, (self.fr | self.en).ids)],
                "default_lang_id": self.fr.id})
        self.env.ref("mail.ir_cron_mail_scheduler_action").sudo().active = True

    def _parcours(self, langue_du_client, langue_du_navigateur):
        projet, _colonnes = self._mandat(self.env)
        projet.partner_id.write({"email": "client@essai.invalid", "lang": langue_du_client})
        projet.action_progression_portal_publish()
        projet.progression_otp_required = True
        self.opener.cookies.clear()
        entetes = {"Accept-Language": NAVIGATEUR[langue_du_navigateur]}
        page = "/progression/%s/%s" % (projet.id, projet.progression_portal_token)
        with patch("odoo.addons.bf_stepbystep_clients.models.progression_otp"
                   ".secrets.randbelow", return_value=int(CODE)):
            chargee = self.url_open(page, headers=entetes)
            self.assertEqual(chargee.status_code, 200)
            # le chargement n'envoie rien ; le client clique le bouton.
            envoyer = ACTION_ENVOYER.search(chargee.text)
            jeton = JETON_CSRF.search(chargee.text)
            self.assertTrue(envoyer and jeton, "bouton « Send me a code » introuvable")
            fermee = self.url_open(envoyer.group(1), headers=entetes,
                                   data={"csrf_token": jeton.group(1)})
        self.assertEqual(fermee.status_code, 200)
        action = ACTION_DU_CODE.search(fermee.text)
        csrf = JETON_CSRF.search(fermee.text)
        self.assertTrue(action and csrf, "formulaire du code introuvable")
        ouverte = self.url_open(action.group(1), headers=entetes,
                                data={"csrf_token": csrf.group(1), "code": CODE})
        codes = self.env["bf.progression.otp"].sudo().search([("project_id", "=", projet.id)])
        return projet, page, csrf.group(1), ouverte, codes

    def test_le_bon_code_ouvre_la_page_quelle_que_soit_la_langue(self):
        for client, navigateur in (("en_US", "en"), ("en_US", "fr"), ("fr_CA", "en"), ("fr_CA", "fr")):
            with self.subTest(client=client, navigateur=navigateur):
                _projet, _page, _csrf, ouverte, codes = self._parcours(client, navigateur)
                self.assertEqual(ouverte.status_code, 200)
                self.assertIn("Pièces du client", ouverte.text,
                              "la page redemande un code après un code juste (%s)" % ouverte.url)
                self.assertNotIn(TITRE_FERME, ouverte.text)
                self.assertNotIn(TITRE_FERME_FR, ouverte.text)
                self.assertEqual(len(codes), 1, "un courriel neuf est parti après le bon code")

    def test_le_temoin_suit_une_adresse_prefixee(self):
        """Le cas des formulaires des ponts (questionnaire), qui gardent leur
        préfixe : après le bon code, une requête sous `/<langue>/progression/…`
        doit porter le témoin. Mesuré sur la route du code elle-même : un
        appareil reconnu y est renvoyé vers la page (303) ; sans témoin, elle
        rend le formulaire « code expiré » (200)."""
        projet, page, csrf, _ouverte, _codes = self._parcours("en_US", "en")
        reponse = self.url_open("/%s%s/code" % (self.en.url_code, page),
                                data={"csrf_token": csrf, "code": "000000"},
                                allow_redirects=False)
        self.assertEqual(reponse.status_code, 303, "appareil non reconnu sous l'adresse préfixée")

    def test_un_appareil_reconnu_avant_recoit_ses_chemins_a_la_visite(self):
        """Un appareil reconnu avant 18.0.2.12.1 n'a que le témoin du chemin
        nu. Sa visite suivante de la page le repose sous chaque préfixe : le
        formulaire préfixé d'un pont le trouve ensuite."""
        projet, page, csrf, _ouverte, _codes = self._parcours("en_US", "en")
        temoin = "bf_progression_device_%s" % projet.id
        nu = "/progression/%s/" % projet.id
        for cookie in [c for c in self.opener.cookies if c.name == temoin and c.path != nu]:
            self.opener.cookies.clear(cookie.domain, cookie.path, cookie.name)
        self.assertEqual([c.path for c in self.opener.cookies if c.name == temoin], [nu])
        self.assertIn("Pièces du client", self.url_open(page).text)
        reponse = self.url_open("/%s%s/code" % (self.en.url_code, page),
                                data={"csrf_token": csrf, "code": "000000"},
                                allow_redirects=False)
        self.assertEqual(reponse.status_code, 303, "chemins non reposés à la visite")

    def test_sans_code_exige_la_page_ne_repose_aucun_temoin(self):
        """Un témoin présenté à un mandat qui ne demande pas de code n'est pas
        reposé : la visite ne prolonge pas un témoin orphelin."""
        projet, _colonnes = self._mandat(self.env)
        projet.action_progression_portal_publish()
        self.assertFalse(projet.progression_otp_required)
        reponse = self.url_open(
            "/progression/%s/%s" % (projet.id, projet.progression_portal_token),
            headers={"Cookie": "bf_progression_device_%s=orphelin" % projet.id})
        self.assertEqual(reponse.status_code, 200)
        self.assertNotIn("bf_progression_device_", reponse.headers.get("Set-Cookie", ""))

    def test_le_temoin_reste_borne_au_mandat(self):
        """Un chemin par langue active, et chacun sous CE mandat seulement."""
        projet, _page, _csrf, _ouverte, _codes = self._parcours("en_US", "en")
        temoin = "bf_progression_device_%s" % projet.id
        chemins = sorted(c.path for c in self.opener.cookies if c.name == temoin)
        attendus = sorted(["/progression/%s/" % projet.id]
                          + ["/%s/progression/%s/" % (lg.url_code, projet.id)
                             for lg in self.env["res.lang"].search([])])
        # Égalité EXACTE : chaque chemin finit par « /progression/<CE mandat>/ ».
        self.assertEqual(chemins, attendus)
