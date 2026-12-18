"""Les éléments d'étape qu'un mandat retire pour lui seul (18.0.2.14.1).

Ce qui compte : un élément retiré ne paraît plus sur la page de CE mandat
(pièce comme lien), le dépôt et « rien à fournir » le refusent comme ce qui
n'est pas offert ; l'étape et les autres mandats le gardent ; la copie d'un
gabarit garde la liste ; seul un administrateur de projets la change ; et une
pièce qui a reçu des dépôts ne devient rien d'autre qu'une pièce.
"""
from odoo.exceptions import AccessError, ValidationError
from odoo.tests import HttpCase, TransactionCase, new_test_user, tagged

from .test_otp import JETON_CSRF, JETON_CSRF_SCRIPT
from .test_rien_a_fournir import _PageAvecPieces, _boite


def _mandat_sur(env, colonnes, client):
    """Un second mandat qui PARTAGE les colonnes du premier, à la même étape en
    cours : la forme des étapes partagées."""
    projet = env["project.project"].create({"name": "Mandat voisin", "partner_id": client.id})
    projet.type_ids = colonnes
    Tache = env["project.task"]
    Tache.create({"name": "Ouvert", "project_id": projet.id,
                  "stage_id": colonnes[0].id, "state": "1_done"})
    Tache.create({"name": "En cours", "project_id": projet.id, "stage_id": colonnes[1].id})
    return projet


@tagged("post_install", "-at_install")
class TestElementsRetires(HttpCase, _PageAvecPieces):

    def setUp(self):
        super().setUp()
        self._monter()
        texte = self.url_open(self.page).text
        self.csrf = (JETON_CSRF.search(texte) or JETON_CSRF_SCRIPT.search(texte)).group(1)

    def _texte(self, page=None):
        reponse = self.url_open(page or self.page)
        self.assertEqual(reponse.status_code, 200)
        return reponse.text

    def test_une_piece_retiree_ne_parait_plus(self):
        self.assertTrue(_boite(self._texte(), self.facultative), "prémisse : la pièce paraît")
        self.projet.progression_hidden_element_ids = self.facultative
        page = self._texte()
        self.assertFalse(_boite(page, self.facultative))
        self.assertNotIn("Données de marché", page)
        # Les autres pièces de l'étape restent.
        self.assertTrue(_boite(page, self.requise))
        self.assertTrue(_boite(page, self.autre_facultative))

    def test_un_lien_retire_ne_parait_plus(self):
        self.assertIn("https://exemple.invalid/rdv", self._texte())
        self.projet.progression_hidden_element_ids = self.lien
        self.assertNotIn("https://exemple.invalid/rdv", self._texte())
        self.assertEqual(self.projet._progression_portal_liens(
            {"state": "current", "stage_ids": [self.colonnes[1].id]}), [])

    def test_le_depot_d_une_piece_retiree_est_refuse(self):
        self.projet.progression_hidden_element_ids = self.requise
        reponse = self.url_open(
            "%s/deposit/%s" % (self.page, self.requise.id),
            data={"csrf_token": self.csrf},
            files={"file": ("piece.pdf", b"%PDF-1.4 essai")}, allow_redirects=False)
        self.assertEqual(reponse.status_code, 404)
        self.assertFalse(self.env["bf.progression.deposit"].sudo().search(
            [("project_id", "=", self.projet.id)]))

    def test_rien_a_fournir_d_une_piece_retiree_est_refuse(self):
        self.projet.progression_hidden_element_ids = self.facultative
        reponse = self.url_open(
            "/progression/%s/%s/nothing/%s" % (self.projet.id, self.jeton, self.facultative.id),
            data={"csrf_token": self.csrf}, allow_redirects=False)
        self.assertEqual(reponse.status_code, 404)
        self.assertFalse(self._declarations())

    def test_le_mandat_voisin_garde_l_element(self):
        voisin = _mandat_sur(self.env, self.colonnes, self.projet.partner_id)
        voisin.action_progression_portal_publish()
        self.projet.progression_hidden_element_ids = self.facultative
        page = self._texte("/progression/%s/%s" % (voisin.id, voisin.progression_portal_token))
        self.assertTrue(_boite(page, self.facultative))
        self.assertTrue(self.facultative.active)
        self.assertEqual(self.facultative.stage_id, self.colonnes[1])

    def test_remettre_l_element_le_rouvre(self):
        self.projet.progression_hidden_element_ids = self.facultative
        self.projet.progression_hidden_element_ids = False
        self.assertTrue(_boite(self._texte(), self.facultative))


@tagged("post_install", "-at_install")
class TestElementsRetiresFiche(TransactionCase, _PageAvecPieces):

    def setUp(self):
        super().setUp()
        self._monter()

    def test_la_copie_d_un_gabarit_garde_la_liste(self):
        self.projet.progression_hidden_element_ids = self.facultative
        copie = self.projet.copy()
        self.assertEqual(copie.progression_hidden_element_ids, self.facultative)

    def test_seul_l_administrateur_des_projets_change_la_liste(self):
        usager = new_test_user(self.env, login="essai_usager_projet",
                               groups="project.group_project_user")
        # ⚠️ LIRE, pas écrire : l'usager de projet n'a aucun droit d'écriture
        # sur `project.project`, et un refus d'écriture venait de l'ACL du
        # modèle — l'essai passait sans `groups=`.
        with self.assertRaises(AccessError):
            self.projet.with_user(usager).read(["progression_hidden_element_ids"])
        admin = new_test_user(self.env, login="essai_admin_projets",
                              groups="project.group_project_manager")
        self.projet.with_user(admin).write(
            {"progression_hidden_element_ids": [(6, 0, [self.facultative.id])]})
        self.assertEqual(self.projet.progression_hidden_element_ids, self.facultative)

    def test_l_element_se_nomme_avec_son_etape(self):
        self.assertEqual(self.facultative.display_name,
                         "Données de marché (Pièces du client)")

    def test_une_piece_qui_a_recu_des_depots_ne_devient_pas_un_lien(self):
        self.env["bf.progression.deposit"]._creer_depot(
            self.projet, self.requise, "piece.pdf", 10, contenu=b"%PDF-1.4 x")
        with self.assertRaises(ValidationError):
            self.requise.write({"kind": "link", "url": "https://exemple.invalid/x"})
