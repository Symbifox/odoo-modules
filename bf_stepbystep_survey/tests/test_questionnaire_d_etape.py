"""Le questionnaire déclaré sur l'étape (18.0.1.4.0).

Ce qui compte : tout mandat qui passe par l'étape reçoit le bouton, à cette
étape, et garde SA réponse ; le champ du mandat l'emporte ; un mandat qui le
retire ne le voit plus, et la route le refuse ; un seul questionnaire par
mandat, le premier du parcours ; et tout ce qui lisait le seul champ du mandat
(la reprise, la garde du payeur, l'avis) suit le questionnaire SERVI.
"""
from odoo.exceptions import AccessError, ValidationError
from odoo.tests import HttpCase, TransactionCase, tagged

# ⚠️ Le MODULE, pas la classe : une classe d'essai importée dans l'espace de
# noms d'un fichier d'essais y serait ramassée et rejouée une seconde fois.
from . import test_questionnaire as tq
from .test_questionnaire import BOUTON, _AvecQuestionnaire


def _mandat_sur(env, colonnes, client, nom="Autre mandat"):
    """Un second mandat qui PARTAGE les colonnes du premier, à la même étape
    en cours (2) : c'est la forme des étapes partagées (une étape d'ouverture
    sert une quinzaine de mandats)."""
    projet = env["project.project"].create({"name": nom, "partner_id": client.id})
    projet.type_ids = colonnes
    Tache = env["project.task"]
    Tache.create({"name": "Ouvert", "project_id": projet.id,
                  "stage_id": colonnes[0].id, "state": "1_done"})
    Tache.create({"name": "En cours", "project_id": projet.id,
                  "stage_id": colonnes[1].id})
    Tache.create({"name": "Plus tard", "project_id": projet.id,
                  "stage_id": colonnes[3].id})
    return projet


@tagged("post_install", "-at_install")
class TestQuestionnaireDEtape(HttpCase, _AvecQuestionnaire):
    """Les outils de la page sont EMPRUNTÉS à la classe des essais du bouton,
    pas hérités : hériter rejouait ses cinquante essais une seconde fois."""

    def setUp(self):
        # ⚠️ Pas emprunté : son `super()` sans argument vise la classe mère, que
        # cette classe-ci n'est pas.
        super().setUp()
        self.projet, self.colonnes = self._mandat(self.env)
        self.projet.action_progression_portal_publish()
        self.sondage = self._questionnaire(self.env)
        self.Reponses = self.env["survey.user_input"]
        # 🔴 La langue de la page ne se suppose pas : une base qui met tout
        # contact neuf en français (`ir.default`) rendait la page
        # en fr-CA, chaque `assertIn(BOUTON)` échouait et chaque
        # `assertNotIn(BOUTON)` passait sans rien mesurer.
        self.env["res.lang"]._activate_lang("en_US")
        self.projet.partner_id.lang = "en_US"

    jeton = tq.TestBoutonDuQuestionnaire.jeton
    _page = tq.TestBoutonDuQuestionnaire._page
    _csrf = tq.TestBoutonDuQuestionnaire._csrf
    _cliquer = tq.TestBoutonDuQuestionnaire._cliquer
    _reponses = tq.TestBoutonDuQuestionnaire._reponses
    _deja_envoyee = tq.TestBoutonDuQuestionnaire._deja_envoyee

    @property
    def Element(self):
        return self.env["bf.progression.document"]

    def _element(self, colonne=None, sondage=None, **valeurs):
        return self.Element.create(dict({
            "kind": "survey", "name": "Questionnaire d'ouverture",
            "survey_id": (sondage or self.sondage).id,
            "stage_id": (colonne or self.colonnes[1]).id,
        }, **valeurs))

    def _bloc(self, page):
        """Le bloc du questionnaire, quelle que soit la langue."""
        return "o_progression_portal_survey" in page

    def _porteurs(self, page):
        blocs = page.split("o_progression_portal_step o_progression_portal_step_")
        return [b for b in blocs[1:] if BOUTON in b]

    # ------------------------------------------------------------------
    # Le bouton
    # ------------------------------------------------------------------

    def test_l_element_d_etape_pose_le_bouton_a_son_etape(self):
        self._element()
        self.assertFalse(self.projet.progression_survey_id, "prémisse : rien sur le mandat")
        page = self._page()
        self.assertEqual(page.count(BOUTON), 1)
        porteurs = self._porteurs(page)
        self.assertEqual(len(porteurs), 1)
        self.assertIn("Pièces du client", porteurs[0])

    def test_le_geste_cree_la_reponse_du_mandat_sur_le_questionnaire_de_l_etape(self):
        self._element()
        geste = self._cliquer()
        self.assertEqual(geste.status_code, 303)
        reponse = self._reponses()
        self.assertEqual(len(reponse), 1)
        self.assertEqual(self.projet.sudo().progression_survey_answer_id, reponse)
        self.assertIn("/survey/%s/%s" % (self.sondage.access_token, reponse.access_token),
                      geste.headers["Location"])
        # Le second geste reprend la même : `_progression_survey_reponse` juge
        # la réponse sur le questionnaire SERVI, pas sur le champ vide du mandat.
        self._cliquer()
        self.assertEqual(self._reponses(), reponse)

    def test_une_reponse_finie_dit_recu(self):
        self._element()
        self._cliquer()
        self.projet.sudo().progression_survey_answer_id.state = "done"
        page = self._page()
        self.assertNotIn(BOUTON, page)
        self.assertIn("Questionnaire received", page)

    def test_deux_mandats_qui_partagent_l_etape_ont_chacun_leur_reponse(self):
        """🔴 La raison d'être de l'élément : déclaré une fois, il sert chaque
        mandat de l'étape — et chacun garde SA réponse, même au même payeur."""
        self._element()
        autre = _mandat_sur(self.env, self.colonnes, self.projet.partner_id)
        autre.action_progression_portal_publish()
        self.assertEqual(self._cliquer().status_code, 303)
        self.assertEqual(self._cliquer(project_id=autre.id,
                                       jeton=autre.sudo().progression_portal_token).status_code, 303)
        mienne = self.projet.sudo().progression_survey_answer_id
        sienne = autre.sudo().progression_survey_answer_id
        self.assertTrue(mienne and sienne)
        self.assertNotEqual(mienne, sienne)
        self.assertIn(BOUTON, self._page(projet=autre, jeton=autre.sudo().progression_portal_token))

    def test_le_champ_du_mandat_l_emporte_sur_l_etape(self):
        self._element()
        autre_sondage = self._questionnaire(self.env, title="Questionnaire du mandat")
        self.projet.write({"progression_survey_id": autre_sondage.id,
                           "progression_survey_stage_id": self.colonnes[0].id})
        page = self._page()
        self.assertEqual(page.count(BOUTON), 1)
        self.assertIn("Ouverture du dossier", self._porteurs(page)[0])
        self._cliquer()
        self.assertEqual(self.projet.sudo().progression_survey_answer_id.survey_id, autre_sondage)
        self.assertFalse(self._reponses())

    def test_un_mandat_qui_retire_l_element_n_a_ni_bouton_ni_route(self):
        element = self._element()
        self.projet.progression_hidden_element_ids = element
        self.assertFalse(self._bloc(self._page()))
        self.assertEqual(self._cliquer().status_code, 404)
        self.assertFalse(self._reponses())

    def test_retirer_chez_l_un_laisse_l_autre_intact(self):
        element = self._element()
        autre = _mandat_sur(self.env, self.colonnes, self.projet.partner_id)
        autre.action_progression_portal_publish()
        self.projet.progression_hidden_element_ids = element
        self.assertIn(BOUTON, self._page(projet=autre, jeton=autre.sudo().progression_portal_token))
        self.assertEqual(element.stage_id, self.colonnes[1], "l'étape n'est pas touchée")

    def test_le_premier_questionnaire_du_parcours_est_servi(self):
        """Un mandat sert UN questionnaire : celui de l'étape la plus tôt du
        parcours, quel que soit l'ordre de création des éléments."""
        plus_tard = self._questionnaire(self.env, title="Bilan de fin")
        self._element(colonne=self.colonnes[3], sondage=plus_tard)
        self._element(colonne=self.colonnes[1])
        source = self.projet._progression_survey_source()
        self.assertEqual(source, (self.sondage, self.colonnes[1]))
        self.assertEqual(self._page().count(BOUTON), 1)

    def test_retirer_le_premier_sert_le_suivant(self):
        plus_tard = self._questionnaire(self.env, title="Bilan de fin")
        tard = self._element(colonne=self.colonnes[3], sondage=plus_tard)
        tot = self._element(colonne=self.colonnes[1])
        self.projet.progression_hidden_element_ids = tot
        self.assertEqual(self.projet._progression_survey_source(), (plus_tard, tard.stage_id))
        # L'étape 4 est à venir : rien sur la page, et la route refuse d'avance.
        self.assertFalse(self._bloc(self._page()))
        self.assertEqual(self._cliquer().status_code, 404)

    def test_un_element_archive_ne_passe_pas_devant_son_successeur(self):
        """🔴 Remplacer le questionnaire de l'étape, comme la
        contrainte le demande (« archivez d'abord l'autre »), laissait l'ancien
        servi sous `active_test=False` — le contexte de la garde du payeur —
        dès qu'il avait la plus petite séquence."""
        ancien = self._element(sequence=1)
        ancien.active = False
        neuf_sondage = self._questionnaire(self.env, title="Version 2")
        self._element(sondage=neuf_sondage, sequence=10)
        for projet in (self.projet, self.projet.with_context(active_test=False)):
            self.assertEqual(projet._progression_survey_source()[0], neuf_sondage)

    def test_une_colonne_archivee_ne_sert_rien(self):
        """Sous `active_test=False` (la garde du payeur), `type_ids` rend aussi
        les colonnes ARCHIVÉES, que la page ne montre plus : leur questionnaire
        ne doit pas passer devant celui d'une étape vivante."""
        self._element()
        plus_tard = self._questionnaire(self.env, title="Bilan de fin")
        self._element(colonne=self.colonnes[3], sondage=plus_tard)
        self.colonnes[1].active = False
        for projet in (self.projet, self.projet.with_context(active_test=False)):
            self.assertEqual(projet._progression_survey_source()[0], plus_tard)

    def test_la_garde_du_payeur_ignore_l_element_archive(self):
        """Le même cas, mesuré là où il mord : l'autre mandat du payeur sert le
        NOUVEAU questionnaire, et doit bloquer la reprise."""
        if "bf_beneficiary_id" not in self.env["project.project"]._fields:
            self.skipTest("bf_stepbystep_beneficiary absent : tout autre mandat bloque déjà")
        # L'ANCIEN porte un autre sondage : servi à tort, il ferait dire que
        # l'autre mandat ne « porte pas ce même questionnaire ».
        ancien = self._element(sequence=1, sondage=self._questionnaire(self.env, title="Version 1"))
        ancien.active = False
        self._element(sequence=10, name="Questionnaire, version courante")
        envoyee = self._deja_envoyee()
        _mandat_sur(self.env, self.colonnes, self.projet.partner_id)
        self._cliquer()
        self.assertNotEqual(self.projet.sudo().progression_survey_answer_id, envoyee)

    def test_une_colonne_interne_ne_sert_rien_et_ne_masque_rien(self):
        """La colonne 3 est interne : son questionnaire ne sortirait jamais. Il
        ne doit pas non plus passer devant celui d'une étape visible."""
        interne = self._questionnaire(self.env, title="Interne")
        self._element(colonne=self.colonnes[2], sondage=interne)
        self.assertEqual(self.projet._progression_survey_source()[0], self.env["survey.survey"])
        plus_tard = self._questionnaire(self.env, title="Bilan de fin")
        self._element(colonne=self.colonnes[3], sondage=plus_tard)
        self.assertEqual(self.projet._progression_survey_source()[0], plus_tard)

    def test_un_element_archive_ne_sert_rien(self):
        self._element(active=False)
        self.assertFalse(self._bloc(self._page()))
        self.assertEqual(self._cliquer().status_code, 404)

    def test_un_element_d_une_etape_a_venir_ne_sort_pas_d_avance(self):
        self._element(colonne=self.colonnes[3])
        self.assertFalse(self._bloc(self._page()))
        self.assertEqual(self._cliquer().status_code, 404)
        self.assertFalse(self._reponses())

    def test_l_element_n_est_ni_une_piece_ni_un_lien(self):
        element = self._element()
        page = self._page()
        self.assertNotIn("doc-%s" % element.id, page)
        self.assertNotIn("/deposit/%s" % element.id, page)
        etape = {"state": "current", "stage_ids": [self.colonnes[1].id]}
        self.assertEqual(self.projet._progression_portal_documents(etape), [])
        self.assertEqual(self.projet._progression_portal_liens(etape), [])
        reponse = self.url_open(
            "/progression/%s/%s/deposit/%s" % (self.projet.id, self.jeton, element.id),
            data={"csrf_token": self._csrf()}, files={"file": ("a.pdf", b"%PDF-1.4")},
            allow_redirects=False)
        self.assertEqual(reponse.status_code, 404)

    def test_changer_le_questionnaire_de_l_etape_detache_la_reponse(self):
        element = self._element()
        self._cliquer()
        ancienne = self.projet.sudo().progression_survey_answer_id
        element.survey_id = self._questionnaire(self.env, title="Nouvelle version")
        self.assertFalse(self.projet._progression_survey_reponse())
        self._cliquer()
        self.assertNotEqual(self.projet.sudo().progression_survey_answer_id, ancienne)

    # ------------------------------------------------------------------
    # La reprise suit le questionnaire servi
    # ------------------------------------------------------------------

    def test_la_reprise_vaut_pour_un_questionnaire_d_etape(self):
        envoyee = self._deja_envoyee()
        self._element()
        geste = self._cliquer()
        self.assertIn(envoyee.access_token, geste.headers["Location"])
        self.assertEqual(self.projet.sudo().progression_survey_answer_id, envoyee)

    def test_un_autre_mandat_du_payeur_sur_la_meme_etape_bloque_la_reprise(self):
        """🔴 La garde du payeur cherchait « un autre mandat qui porte ce même
        questionnaire » dans le seul champ du mandat. Configuré par l'étape,
        l'autre mandat du payeur ne la trahissait plus comme donneur d'ordre,
        et la page d'un volet reprenait la réponse d'un contact du payeur."""
        if "bf_beneficiary_id" not in self.env["project.project"]._fields:
            self.skipTest("bf_stepbystep_beneficiary absent : tout autre mandat bloque déjà")
        envoyee = self._deja_envoyee()
        self._element()
        _mandat_sur(self.env, self.colonnes, self.projet.partner_id)
        self._cliquer()
        self.assertNotEqual(self.projet.sudo().progression_survey_answer_id, envoyee)
        self.assertEqual(len(self._reponses()), 2)

    def test_l_avis_part_pour_un_questionnaire_d_etape(self):
        """`_mark_done` retrouve la réponse servie : sans le questionnaire de
        l'étape, `_progression_survey_reponse` la disait détachée et l'avis au
        responsable ne partait pas."""
        self._element()
        self._cliquer()
        reponse = self.projet.sudo().progression_survey_answer_id
        Avis = self.env["bf.progression.notice"].sudo()
        avant = Avis.search_count([("project_id", "=", self.projet.id)])
        reponse._mark_done()
        self.assertEqual(Avis.search_count([("project_id", "=", self.projet.id)]), avant + 1)

    # ------------------------------------------------------------------
    # Le lien direct d'une réponse dont le mandat retire l'élément (18.0.1.4.2)
    # ------------------------------------------------------------------

    def _gabarit_refus(self):
        # ⚠️ Odoo rend son « accès refusé » en 200 : seul le gabarit rendu dit
        # si la clé est reconnue, quelle que soit la langue.
        return 'data-main-object="ir.ui.view(%s,)"' % self.env.ref(
            "survey.survey_access_error").id

    def _liens(self, reponse):
        return (
            "/survey/%s/%s" % (reponse.survey_id.access_token, reponse.access_token),
            "/survey/print/%s?answer_token=%s" % (
                reponse.survey_id.access_token, reponse.access_token),
        )

    def _refuse(self, adresse):
        return self._gabarit_refus() in self.url_open(adresse, allow_redirects=False).text

    def test_retirer_l_element_ferme_le_lien_de_la_reponse_ouverte(self):
        """🔴 Le client a ouvert sa réponse, puis le mandat retire
        l'élément. Son lien direct la laissait finir, sans avis. Il est refusé,
        la réponse reste au mandat, et remettre l'élément la ressert telle
        quelle."""
        element = self._element()
        self.assertEqual(self._cliquer().status_code, 303)
        reponse = self.projet.sudo().progression_survey_answer_id
        self.assertTrue(reponse, "prémisse : une réponse au mandat")
        cle = reponse.access_token
        for adresse in self._liens(reponse):
            self.assertFalse(self._refuse(adresse), "prémisse : %s" % adresse)
        self.projet.progression_hidden_element_ids = element
        self.env.invalidate_all()
        for adresse in self._liens(reponse):
            self.assertTrue(self._refuse(adresse), adresse)
        self.assertEqual(self.projet.sudo().progression_survey_answer_id, reponse)
        self.assertEqual(reponse.sudo().access_token, cle, "la clé ne change pas")
        # Remettre l'élément rouvre le lien et ressert la MÊME réponse.
        self.projet.progression_hidden_element_ids = False
        self.env.invalidate_all()
        for adresse in self._liens(reponse):
            self.assertFalse(self._refuse(adresse), adresse)
        self.assertEqual(self._cliquer().status_code, 303)
        self.assertEqual(self._reponses(), reponse)

    def test_une_reponse_finie_d_un_element_retire_reste_lisible(self):
        """Finie, le client y relit ce qu'il a remis et n'y change plus rien :
        le retrait ne la ferme pas."""
        element = self._element()
        self._cliquer()
        reponse = self.projet.sudo().progression_survey_answer_id
        reponse.sudo().state = "done"
        self.projet.progression_hidden_element_ids = element
        self.env.invalidate_all()
        for adresse in self._liens(reponse):
            self.assertFalse(self._refuse(adresse), adresse)

    def test_le_meme_questionnaire_servi_par_une_autre_etape_reste_ouvert(self):
        """Le mandat retire l'élément de l'étape 1, mais celui de l'étape 2
        pose le MÊME questionnaire : la page sert encore la réponse, son lien
        reste ouvert."""
        premier = self._element(colonne=self.colonnes[0])
        self._element(colonne=self.colonnes[1])
        self._cliquer()
        reponse = self.projet.sudo().progression_survey_answer_id
        self.assertTrue(reponse, "prémisse")
        self.projet.progression_hidden_element_ids = premier
        self.env.invalidate_all()
        self.assertEqual(self.projet._progression_survey_reponse(), reponse, "prémisse : servie")
        for adresse in self._liens(reponse):
            self.assertFalse(self._refuse(adresse), adresse)

    def test_un_element_retire_puis_archive_garde_le_lien_ferme(self):
        element = self._element()
        self._cliquer()
        reponse = self.projet.sudo().progression_survey_answer_id
        self.projet.progression_hidden_element_ids = element
        element.active = False
        self.env.invalidate_all()
        self.assertTrue(self._refuse(self._liens(reponse)[0]))
        # 🔴 Le contrôleur appelle sous `active_test=False`,
        # qui masquait l'oubli du contexte dans la méthode. Appelée sous le
        # contexte par défaut, elle doit voir l'élément archivé elle-même.
        self.assertTrue(self.projet._progression_survey_reponse_retiree(reponse))

    def test_retirer_chez_l_un_ne_ferme_pas_la_reponse_de_l_autre(self):
        """L'étape est partagée : le mandat qui retire l'élément ne ferme que
        SA réponse, jamais celle d'un autre mandat de la même étape."""
        element = self._element()
        autre = _mandat_sur(self.env, self.colonnes, self.projet.partner_id)
        autre.action_progression_portal_publish()
        self._cliquer()
        self._cliquer(project_id=autre.id, jeton=autre.sudo().progression_portal_token)
        mienne = self.projet.sudo().progression_survey_answer_id
        sienne = autre.sudo().progression_survey_answer_id
        self.assertTrue(mienne and sienne and mienne != sienne, "prémisse")
        self.projet.progression_hidden_element_ids = element
        self.env.invalidate_all()
        self.assertTrue(self._refuse(self._liens(mienne)[0]))
        self.assertFalse(self._refuse(self._liens(sienne)[0]))
        # La méthode ne juge que la réponse que CE mandat porte.
        self.assertFalse(self.projet._progression_survey_reponse_retiree(sienne))

    def test_un_mandat_archive_garde_le_lien_ferme(self):
        element = self._element()
        self._cliquer()
        reponse = self.projet.sudo().progression_survey_answer_id
        self.projet.active = False
        self.env.invalidate_all()
        # Prémisse : archiver seul ne ferme rien (ni la garde de l'adresse périmée, ni celle-ci).
        self.assertFalse(self._refuse(self._liens(reponse)[0]), "prémisse")
        self.projet.progression_hidden_element_ids = element
        self.env.invalidate_all()
        self.assertEqual(self.projet.sudo().progression_survey_answer_id, reponse, "prémisse")
        self.assertTrue(self._refuse(self._liens(reponse)[0]))

    def test_changer_de_questionnaire_ne_ferme_pas_l_ancienne_reponse(self):
        """La portée de la garde : seul le RETRAIT de l'élément ferme le lien.
        Le mandat qui choisit un autre questionnaire ne sert plus l'ancienne
        réponse, mais son lien reste ouvert, comme avant (non décidé)."""
        self._element()
        self._cliquer()
        reponse = self.projet.sudo().progression_survey_answer_id
        self.projet.progression_survey_id = self._questionnaire(self.env, title="Autre")
        self.env.invalidate_all()
        self.assertEqual(self.projet.sudo().progression_survey_answer_id, reponse, "prémisse")
        self.assertFalse(self.projet._progression_survey_reponse(), "prémisse : plus servie")
        self.assertFalse(self._refuse(self._liens(reponse)[0]))


@tagged("post_install", "-at_install")
class TestGardesDeLElement(TransactionCase, _AvecQuestionnaire):

    def setUp(self):
        super().setUp()
        self.projet, self.colonnes = self._mandat(self.env)
        self.sondage = self._questionnaire(self.env)
        self.Element = self.env["bf.progression.document"]

    def _element(self, **valeurs):
        return self.Element.create(dict({
            "kind": "survey", "name": "Questionnaire", "survey_id": self.sondage.id,
            "stage_id": self.colonnes[1].id}, **valeurs))

    def test_un_element_questionnaire_exige_un_questionnaire(self):
        with self.assertRaises(ValidationError):
            self._element(survey_id=False)

    def test_un_questionnaire_a_compte_est_refuse(self):
        self.sondage.users_login_required = True
        with self.assertRaises(ValidationError):
            self._element()

    def test_une_etape_ne_porte_qu_un_questionnaire(self):
        self._element()
        with self.assertRaises(ValidationError):
            self._element(name="Second")

    def test_un_questionnaire_archive_libere_l_etape(self):
        self._element(active=False)
        self._element(name="Second")

    def test_reactiver_un_second_questionnaire_est_refuse(self):
        self._element()
        archive = self._element(name="Second", active=False)
        with self.assertRaises(ValidationError):
            archive.active = True

    def test_une_piece_qui_a_recu_des_depots_ne_devient_pas_un_questionnaire(self):
        piece = self.Element.create({"name": "Bilan", "stage_id": self.colonnes[1].id})
        self.env["bf.progression.deposit"]._creer_depot(
            self.projet, piece, "bilan.pdf", 10, contenu=b"%PDF-1.4 x")
        with self.assertRaises(ValidationError):
            piece.write({"kind": "survey", "survey_id": self.sondage.id})

    def test_la_fiche_dit_quel_questionnaire_la_page_sert(self):
        self._element()
        self.projet.invalidate_recordset()
        self.assertEqual(self.projet.progression_survey_effective_id, self.sondage)
        self.assertEqual(self.projet.progression_survey_effective_stage_id, self.colonnes[1])

    def test_le_questionnaire_servi_est_reserve_aux_administrateurs(self):
        self._element()
        utilisateur = self.env["res.users"].create({
            "name": "Usager projet", "login": "essai_usager",
            "groups_id": [(6, 0, [self.env.ref("project.group_project_user").id])]})
        with self.assertRaises(AccessError):
            self.projet.with_user(utilisateur).read(["progression_survey_effective_id"])

    def test_desinstaller_le_pont_retire_les_elements(self):
        """`ondelete` de la sélection : sans le pont, un élément questionnaire
        n'a plus de rendu. Mesuré sur la déclaration, la désinstallation ne se
        joue pas dans un essai."""
        champ = self.Element._fields["kind"]
        self.assertEqual(champ.ondelete.get("survey"), "cascade")
