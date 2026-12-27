# -*- coding: utf-8 -*-
"""Le site parle sa langue par défaut quand rien ne dit le contraire.

🔴 Le défaut : Odoo prend la langue de la SESSION en troisième recours, et pour
un visiteur sans compte elle vient de l'en-tête `Accept-Language`, ou vaut
`en_US` quand il n'y en a pas. Un navigateur réglé en anglais, ou muet, était
donc renvoyé en 303 vers `/en/…` avec un témoin `en_CA`. Vécu le 2026-11-29 :
toute une réservation de démo faite en anglais par un prospect montréalais.

Ce que ces essais exigent, chacun avec un en-tête qui contredit le résultat
attendu (sans quoi un essai vert ne mesure rien) :

* navigateur anglais, aucun témoin : la page nue reste dans la langue du site ;
* aucun en-tête : idem (la session partait sur `en_US`) ;
* préfixe `/en/` : l'anglais, même sur un navigateur français ;
* témoin anglais : Odoo renvoie vers `/en/`, le choix est respecté ;
* témoin de la langue par défaut : il tient contre un navigateur anglais ;
* personne connectée : la langue de sa fiche d'usager décide encore ;
* robot : la langue du site, comme avant.

⚠️ Le verdict se lit sur le CORPS et sur `html lang`, pas sur l'un des deux : une
page de l'essai porte un libellé traduit, « Bonjour visiteur » / « Hello visitor ».
⚠️ Et jamais `self.opener.cookies.clear()` : il retirerait le témoin de curseur
d'essai, et les requêtes ne verraient plus la page créée par l'essai.
"""

from odoo.tests import HttpCase, new_test_user, tagged

FR = "fr-CA,fr;q=0.9"
EN = "en-US,en;q=0.9"
NAVIGATEUR = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
              "(KHTML, like Gecko) Chrome/130.0.0.0 Safari/537.36")
ROBOT = "Mozilla/5.0 (compatible; Googlebot/2.1; +http://www.google.com/bot.html)"
LIBELLE_FR = "Bonjour visiteur"
LIBELLE_EN = "Hello visitor"


@tagged("post_install", "-at_install", "bf_website_seo_langue")
class TestLangueParDefaut(HttpCase):

    def setUp(self):
        super().setUp()
        site = self.env["website"].search([], limit=1)
        site.domain = self.base_url()
        self.site = site
        self.defaut = site.default_lang_id
        self.autre = (site.language_ids - self.defaut)[:1]
        if not self.autre:
            self.skipTest("site d'une seule langue : rien à résoudre")
        page = site.new_page("Langue essai", add_menu=False)
        self.url = page["url"]
        vue = self.env["ir.ui.view"].browse(page["view_id"])
        vue.arch = (
            '<t t-name="website.langue_essai"><t t-call="website.layout">'
            '<div id="wrap"><p class="langue-essai">%s</p></div></t></t>' % LIBELLE_FR)
        # La source est le texte de la langue par défaut ; l'autre langue reçoit
        # sa traduction. Une langue sans traduction retomberait sur la source,
        # ce qui rendrait l'essai aveugle : la précondition est donc MESURÉE.
        vue.update_field_translations("arch_db", {
            self.autre.code: {LIBELLE_FR: LIBELLE_EN},
            self.defaut.code: {LIBELLE_FR: LIBELLE_FR},
        })
        self.env["website.page"].search(
            [("url", "=", self.url), ("website_id", "=", site.id)]).is_published = True
        self.env.cr.flush()
        self.url_autre = "/%s%s" % (self.autre.url_code, self.url)

    # -- outils --------------------------------------------------------------

    def _oublier(self):
        for nom in ("frontend_lang", "session_id"):
            del self.opener.cookies[nom]

    def _get(self, url, entete=None, temoin=None, agent=NAVIGATEUR, suivre=False):
        entetes = {"User-Agent": agent}
        if entete:
            entetes["Accept-Language"] = entete
        if temoin:
            self.opener.cookies.set("frontend_lang", temoin)
        # 60 s : une personne connectée reçoit les actifs de l'éditeur, que le
        # premier rendu reconstruit (dix secondes ne suffisent pas au banc).
        return self.url_open(url, headers=entetes, allow_redirects=suivre, timeout=60)

    def _langue(self, reponse):
        self.assertEqual(reponse.status_code, 200,
                         "%s %s" % (reponse.status_code, reponse.headers.get("Location")))
        texte = reponse.text
        fr, en = LIBELLE_FR in texte, LIBELLE_EN in texte
        self.assertNotEqual(fr, en, "la page doit parler une seule langue")
        rendue = self.defaut if fr else self.autre
        self.assertIn('<html lang="%s"' % rendue.iso_code.replace("_", "-"), texte,
                      "`html lang` contredit le corps")
        return rendue

    # -- précondition ----------------------------------------------------------

    def test_la_mise_en_scene_distingue_les_deux_langues(self):
        self._oublier()
        self.assertEqual(self._langue(self._get(self.url_autre, entete=FR)), self.autre)
        self._oublier()
        self.assertEqual(self._langue(self._get(self.url, entete=FR)), self.defaut)

    # -- le défaut corrigé ---------------------------------------------------

    def test_un_navigateur_anglais_sans_temoin_lit_la_langue_du_site(self):
        self._oublier()
        reponse = self._get(self.url, entete=EN)
        self.assertEqual(self._langue(reponse), self.defaut,
                         "renvoyé vers %s" % reponse.headers.get("Location"))
        self.assertEqual(self.opener.cookies.get("frontend_lang"), self.defaut.code,
                         "le témoin posé doit nommer la langue du site")
        # Et la visite continue dans cette langue : la session garde l'anglais
        # du navigateur, c'est le témoin qui doit l'emporter désormais.
        self.assertEqual(self._langue(self._get(self.url, entete=EN)), self.defaut)

    def test_un_navigateur_muet_lit_la_langue_du_site(self):
        """Sans en-tête, la session d'Odoo part sur `en_US`."""
        self._oublier()
        self.assertEqual(self._langue(self._get(self.url)), self.defaut)

    # -- ce qui doit continuer de décider --------------------------------------

    def test_le_prefixe_de_l_url_decide(self):
        self._oublier()
        self.assertEqual(self._langue(self._get(self.url_autre, entete=FR)), self.autre)
        self.assertEqual(self.opener.cookies.get("frontend_lang"), self.autre.code)

    def test_un_temoin_de_l_autre_langue_renvoie_vers_son_prefixe(self):
        self._oublier()
        saut = self._get(self.url, entete=FR, temoin=self.autre.code)
        self.assertIn(saut.status_code, (301, 302, 303))
        self.assertTrue(saut.headers["Location"].endswith(self.url_autre),
                        saut.headers["Location"])

    def test_le_temoin_de_la_langue_par_defaut_tient_contre_un_navigateur_anglais(self):
        self._oublier()
        self.assertEqual(
            self._langue(self._get(self.url, entete=EN, temoin=self.defaut.code)), self.defaut)

    def test_un_temoin_illisible_vaut_un_temoin_absent(self):
        self._oublier()
        self.assertEqual(self._langue(self._get(self.url, entete=EN, temoin="xx_XX")), self.defaut)

    def test_la_bascule_du_selecteur_vers_l_autre_langue_tient(self):
        """Le parcours d'un anglophone : page du site, clic sur l'autre langue,
        retour sur l'adresse nue."""
        self._oublier()
        self.assertEqual(self._langue(self._get(self.url, entete=EN)), self.defaut)
        bascule = self._get("/website/lang/%s?r=%s" % (self.autre.url_code, self.url), entete=EN)
        self.assertIn(bascule.status_code, (301, 302, 303))
        self.assertEqual(self.opener.cookies.get("frontend_lang"), self.autre.code)
        self.assertEqual(self._langue(self._get(self.url, entete=EN, suivre=True)), self.autre)

    def test_une_personne_connectee_garde_la_langue_de_sa_fiche(self):
        new_test_user(self.env, login="langue-essai", lang=self.autre.code,
                      groups="base.group_user")
        self._oublier()
        self.authenticate("langue-essai", "langue-essai")
        self.assertEqual(self._langue(self._get(self.url, entete=FR, suivre=True)), self.autre)

    def test_un_robot_lit_la_langue_du_site(self):
        self._oublier()
        self.assertEqual(self._langue(self._get(self.url, entete=EN, agent=ROBOT)), self.defaut)
