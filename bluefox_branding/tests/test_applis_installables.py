"""Applis installables par application : Réglages, refus serveur, groupes.

Jusqu'en 18.0.3.35.1, le choix tenait dans un paramètre texte qui masquait
l'entrée du menu et rien d'autre : `/scoped_app?app_id=...` tapé à la main
installait n'importe quelle appli, et le choix valait pour tout le monde.

La règle porte sur les TUILES que le chemin ouvre, jamais sur `app_id`. Les cobayes
sont des tuiles créées par l'essai, au nom de modules fictifs (`essai_pwa_a`, ...) :
une tuile du locataire peut être archivée (Discussion l'est sur certaines bases), et
l'essai doit tenir partout. Elles ont la forme réelle des tuiles :

- A n'a PAS d'action racine (c'est le cas de la plupart, Projet compris) : son
  sous-menu porte l'action, au `path` `essai-pwa-a`, et c'est elle que l'entrée du
  menu installe ;
- B a son action racine (`action-<id>`, xmlid `essai_pwa_b.action`), et un sous-menu
  qui ouvre une action client d'étiquette `essai_pwa_tag`.
"""
import importlib.util
import json
import os
from urllib.parse import urlsplit

from odoo.exceptions import AccessError
from odoo.tests import HttpCase, new_test_user, tagged

from odoo.addons.bluefox_branding.models.pwa_app import (
    LEGACY_MODULES_PARAM,
    RESTRICT_PARAM,
)

MOT_DE_PASSE = 'essai-pwa-mot-de-passe-xyz'


def _migration():
    chemin = os.path.join(
        os.path.dirname(__file__), '..', 'migrations', '18.0.3.36.0', 'post-migrate.py')
    spec = importlib.util.spec_from_file_location('bluefox_branding_pwa_migration', chemin)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@tagged('post_install', '-at_install')
class TestApplisInstallables(HttpCase):

    @classmethod
    def _tuile(cls, module, chemin=False, groupes=None, sans_action=False):
        action = cls.env['ir.actions.act_window'].create({
            'name': f'Action {module}', 'res_model': 'res.partner', 'path': chemin})
        reference = f'ir.actions.act_window,{action.id}'
        tuile = cls.env['ir.ui.menu'].create({
            'name': f'Tuile {module}',
            'action': False if sans_action else reference,
            'groups_id': [(6, 0, groupes.ids)] if groupes else [],
        })
        if sans_action:
            cls.env['ir.ui.menu'].create({
                'name': f'Sous-menu {module}', 'parent_id': tuile.id,
                'action': reference})
        cls.env['ir.model.data'].create({
            'module': module, 'name': 'menu_root',
            'model': 'ir.ui.menu', 'res_id': tuile.id,
        })
        return tuile, action

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.Apps = cls.env['bluefox_branding.pwa_app']
        cls.tuile_a, cls.action_a = cls._tuile(
            'essai_pwa_a', chemin='essai-pwa-a', sans_action=True)
        cls.tuile_b, cls.action_b = cls._tuile('essai_pwa_b')
        cls.action_tag = cls.env['ir.actions.client'].create(
            {'name': 'Action client B', 'tag': 'essai_pwa_tag'})
        cls.env['ir.ui.menu'].create({
            'name': 'Sous-menu client B', 'parent_id': cls.tuile_b.id,
            'action': f'ir.actions.client,{cls.action_tag.id}'})
        cls.env['ir.model.data'].create({
            'module': 'essai_pwa_b', 'name': 'action',
            'model': 'ir.actions.act_window', 'res_id': cls.action_b.id,
        })
        cls.Apps._sync()
        cls.agenda = cls.Apps.search([('menu_id', '=', cls.tuile_a.id)])
        cls.discussion = cls.Apps.search([('menu_id', '=', cls.tuile_b.id)])
        cls.chemin_a = 'scoped_app/essai-pwa-a'
        cls.chemin_b = f'scoped_app/action-{cls.action_b.id}'
        cls.groupe = cls.env['res.groups'].create({'name': 'Essai PWA'})
        cls.usager = new_test_user(
            cls.env, login='essai.pwa', password=MOT_DE_PASSE, groups='base.group_user')
        cls.params = cls.env['ir.config_parameter'].sudo()

    def setUp(self):
        super().setUp()
        self.Apps.search([]).write({'installable': False, 'group_ids': [(5,)]})
        self.params.set_param(RESTRICT_PARAM, False)

    def _restreindre(self, *apps, groupes=None):
        self.params.set_param(RESTRICT_PARAM, 'True')
        for app in apps:
            app.write({
                'installable': True,
                'group_ids': [(6, 0, groupes.ids)] if groupes else [(5,)],
            })

    def _manifeste(self, chemin, module='essai_pwa_a'):
        return self.url_open(
            f'/web/manifest.scoped_app_manifest?app_id={module}&path=/{chemin}'
            '&app_name=Essai')

    def _page(self, chemin, module='essai_pwa_a'):
        return self.url_open(
            f'/scoped_app?app_id={module}&path={chemin}', allow_redirects=False)

    def _session(self):
        return self.make_jsonrpc_request('/web/session/get_session_info')

    # --- une fiche par tuile -----------------------------------------------

    def test_une_fiche_par_tuile_et_pas_de_doublon(self):
        self.assertEqual(self.agenda.module, 'essai_pwa_a')
        self.assertEqual(self.discussion.module, 'essai_pwa_b')
        self.assertFalse(self.Apps._sync(), "une deuxième passe ne crée rien")

    def test_action_des_reglages_rattrape_une_tuile_neuve(self):
        tuile, _action = self._tuile('essai_pwa_neuve')
        action = self.Apps.action_open()
        self.assertEqual(action['res_model'], 'bluefox_branding.pwa_app')
        neuve = self.Apps.search([('menu_id', '=', tuile.id)])
        self.assertEqual(neuve.module, 'essai_pwa_neuve')
        self.assertFalse(neuve.installable, "une tuile neuve arrive décochée")

    def test_action_des_reglages_refusee_hors_administration(self):
        with self.assertRaises(AccessError):
            self.Apps.with_user(self.usager).action_open()

    def test_une_tuile_reservee_a_un_groupe_a_sa_fiche(self):
        # Le menu masque à l'usager courant les tuiles de groupes dont il n'est pas
        # membre, même en sudo : la synchro doit lire la liste complète.
        tuile, _action = self._tuile('essai_pwa_c', groupes=self.groupe)
        self.assertNotIn(
            tuile, self.env['ir.ui.menu'].with_user(self.usager).search([]),
            "prémisse : la tuile est bien cachée à l'usager")
        self.Apps.with_user(self.usager)._sync()
        fiche = self.Apps.search([('menu_id', '=', tuile.id)])
        self.assertEqual(fiche.module, 'essai_pwa_c')

    # --- quelles tuiles un chemin ouvre ------------------------------------

    def _tuiles(self, chemin):
        return [set(self.Apps._tiles_of_action(action).ids)
                for action in self.Apps._actions_of_path(chemin)]

    def test_le_chemin_se_lit_comme_le_routeur(self):
        a, b = self.tuile_a.id, self.tuile_b.id
        for chemin, attendu in (
            ('scoped_app/essai-pwa-a', [{a}]),
            ('/scoped_app/essai-pwa-a/12/res.partner/5?debug=1', [{a}]),
            ('scoped_app/12/essai-pwa-a', [{a}]),
            ('scoped_app/action-essai-pwa-a', [{a}]),
            (f'scoped_app/action-{self.action_b.id}', [{b}]),
            ('scoped_app/action-essai_pwa_b.action', [{b}]),
            ('scoped_app/essai_pwa_tag', [{b}]),
            (f'scoped_app/new?action={self.action_b.id}', [{b}]),
            (f'scoped_app/essai-pwa-a/12/action-{self.action_b.id}', [{a}, {b}]),
            ('scoped_app/res.partner/5', []),
            ('scoped_app/m-res.partner', []),
            ('scoped_app/action-999999999', [set()]),
            ('scoped_app/action-base.main_company', [set()]),
        ):
            with self.subTest(chemin=chemin):
                self.assertEqual(self._tuiles(chemin), attendu)

    def test_une_tuile_sans_action_racine_est_bridee(self):
        # La forme de Projet, Contacts, Calendrier.
        self.assertFalse(self.tuile_a.action, "prémisse : tuile sans action racine")
        self._restreindre(self.discussion)
        self.assertFalse(self.Apps._path_allowed(self.chemin_a, self.usager))

    def test_un_sous_menu_cache_a_l_usager_garde_sa_tuile(self):
        # Une action portée par un sous-menu réservé (Configuration, par exemple)
        # s'ouvre aussi par un bouton : relancée dans l'appli, elle reste à sa tuile.
        action = self.env['ir.actions.act_window'].create({
            'name': 'Action réservée A', 'res_model': 'res.partner',
            'path': 'essai-pwa-a-reserve'})
        sous_menu = self.env['ir.ui.menu'].create({
            'name': 'Sous-menu réservé A', 'parent_id': self.tuile_a.id,
            'action': f'ir.actions.act_window,{action.id}',
            'groups_id': [(6, 0, self.groupe.ids)]})
        self.assertFalse(
            self.env['ir.ui.menu'].with_user(self.usager).search(
                [('id', '=', sous_menu.id)]),
            "prémisse : le sous-menu est caché à l'usager")
        self._restreindre(self.agenda)
        apps = self.Apps.with_user(self.usager)
        chemin = 'scoped_app/essai-pwa-a-reserve'
        self.assertTrue(apps._path_allowed(chemin, self.usager))

    # --- la règle ----------------------------------------------------------

    def test_sans_restriction_tout_est_installable(self):
        self.assertIsNone(self.Apps._allowed_menu_ids(self.usager))
        self.assertTrue(self.Apps._path_allowed(self.chemin_b, self.usager))

    def test_restreint_seules_les_tuiles_cochees(self):
        self._restreindre(self.agenda)
        self.assertEqual(self.Apps._allowed_menu_ids(self.usager), {self.tuile_a.id})
        self.assertTrue(self.Apps._path_allowed(self.chemin_a, self.usager))
        self.assertFalse(self.Apps._path_allowed(self.chemin_b, self.usager))

    def test_restreint_sans_rien_coche_rien_n_est_installable(self):
        self._restreindre()
        self.assertEqual(self.Apps._allowed_menu_ids(self.usager), set())

    def test_toute_action_du_chemin_doit_etre_offerte(self):
        self._restreindre(self.agenda)
        pile = f'scoped_app/essai-pwa-a/12/action-{self.action_b.id}'
        self.assertFalse(self.Apps._path_allowed(pile, self.usager))

    def test_un_chemin_sans_tuile_connue_est_refuse_si_restreint(self):
        self._restreindre(self.agenda, self.discussion)
        for chemin in ('scoped_app/res.partner/5', 'scoped_app/action-999999999',
                       'scoped_app/inconnu', 'scoped_app'):
            with self.subTest(chemin=chemin):
                self.assertFalse(self.Apps._path_allowed(chemin, self.usager))

    def test_une_borne_a_route_propre_n_est_pas_bridee(self):
        # Point de vente (`pos/ui`), kiosque des Présences (`hr_attendance/<jeton>`).
        self._restreindre()
        for chemin in ('pos/ui?config_id=1', 'hr_attendance/jeton-essai'):
            with self.subTest(chemin=chemin):
                self.assertTrue(self.Apps._path_allowed(chemin, self.usager))

    def test_le_reglage_et_la_regle_lisent_la_meme_valeur(self):
        # L'aller-retour complet (`execute`) rejoue les `set_values` de tous les modules
        # du locataire : on s'en tient au lien du champ et à la lecture des deux côtés.
        Reglages = self.env['res.config.settings']
        champ = Reglages._fields['bluefox_scoped_app_restrict']
        self.assertEqual(champ.config_parameter, RESTRICT_PARAM)
        for valeur, attendu in (('True', True), ('1', True), ('False', False),
                                ('0', False), (False, False)):
            with self.subTest(valeur=valeur):
                self.params.set_param(RESTRICT_PARAM, valeur)
                affiche = Reglages.default_get(['bluefox_scoped_app_restrict'])
                self.assertEqual(affiche['bluefox_scoped_app_restrict'], attendu)
                self.assertEqual(self.Apps._restricted(), attendu)

    def test_groupes(self):
        self._restreindre(self.agenda, groupes=self.groupe)
        self.assertFalse(self.Apps._path_allowed(self.chemin_a, self.usager))
        self.usager.groups_id = [(4, self.groupe.id)]
        self.assertTrue(self.Apps._path_allowed(self.chemin_a, self.usager))
        public = self.env.ref('base.public_user')
        self.assertFalse(self.Apps._path_allowed(self.chemin_a, public))

    # --- le menu -----------------------------------------------------------

    def test_session_sans_restriction(self):
        self.authenticate('essai.pwa', MOT_DE_PASSE)
        self.assertFalse(self._session()['scoped_app_restricted'])

    def test_session_restreinte_vide_ne_veut_pas_dire_tout(self):
        self._restreindre()
        self.authenticate('essai.pwa', MOT_DE_PASSE)
        info = self._session()
        self.assertTrue(info['scoped_app_restricted'])
        self.assertEqual(info['scoped_app_menus'], [])

    def test_session_suit_les_groupes_de_l_usager(self):
        self._restreindre(self.discussion)
        self._restreindre(self.agenda, groupes=self.groupe)
        self.authenticate('essai.pwa', MOT_DE_PASSE)
        self.assertEqual(self._session()['scoped_app_menus'], [self.tuile_b.id])
        self.usager.groups_id = [(4, self.groupe.id)]
        self.assertEqual(
            self._session()['scoped_app_menus'],
            sorted([self.tuile_a.id, self.tuile_b.id]))

    # --- le manifeste et la page d'installation ----------------------------

    def test_manifeste_inchange_pour_une_tuile_offerte(self):
        manifeste = json.loads(self._manifeste(self.chemin_a).text)
        self.assertEqual(manifeste['start_url'], '/' + self.chemin_a)
        self.assertEqual(manifeste['scope'], '/' + self.chemin_a)
        self.assertNotIn('id', manifeste)

    def test_manifeste_refuse_une_tuile_non_offerte(self):
        self._restreindre(self.agenda)
        self.authenticate('essai.pwa', MOT_DE_PASSE)
        self.assertEqual(self._manifeste(self.chemin_a).status_code, 200)
        self.assertEqual(self._manifeste(self.chemin_b).status_code, 404)

    def test_app_id_d_une_tuile_offerte_n_ouvre_pas_une_autre_tuile(self):
        self._restreindre(self.agenda)
        self.authenticate('essai.pwa', MOT_DE_PASSE)
        manifeste = self._manifeste(self.chemin_b, module='essai_pwa_a')
        self.assertEqual(manifeste.status_code, 404)
        page = self._page(self.chemin_b, module='essai_pwa_a')
        self.assertEqual(page.status_code, 404)

    def test_borne_a_route_propre_toujours_installable(self):
        self._restreindre()
        self.authenticate('essai.pwa', MOT_DE_PASSE)
        borne = 'pos/ui%3Fconfig_id%3D1'
        self.assertEqual(self._manifeste(borne, module='essai_pwa_b').status_code, 200)
        self.assertEqual(self._page(borne, module='essai_pwa_b').status_code, 200)

    def test_manifeste_doublement_encode_reste_refuse(self):
        # Odoo décode `path` une fois de plus avant de s'en servir.
        self._restreindre(self.agenda)
        self.authenticate('essai.pwa', MOT_DE_PASSE)
        chemin = f'scoped_app%252Faction-{self.action_b.id}'
        self.assertEqual(self._manifeste(chemin).status_code, 404)

    def test_sans_session_une_tuile_cachee_reste_refusee(self):
        # Le chemin se résout sur la liste complète des menus : une tuile que le
        # demandeur ne voit pas (ici, sans session) doit rester bridée, pas libre.
        tuile, action = self._tuile(
            'essai_pwa_d', groupes=self.env.ref('base.group_user'))
        self.Apps._sync()
        public = self.env.ref('base.public_user')
        self.assertNotIn(
            tuile, self.env['ir.ui.menu'].with_user(public).sudo().search([]),
            "prémisse : la tuile est bien cachée sans session")
        self._restreindre()
        chemin = f'scoped_app/action-{action.id}'
        self.assertEqual(self._manifeste(chemin, module='essai_pwa_d').status_code, 404)

    def test_manifeste_refuse_hors_du_groupe(self):
        self._restreindre(self.agenda, groupes=self.groupe)
        self.authenticate('essai.pwa', MOT_DE_PASSE)
        self.assertEqual(self._manifeste(self.chemin_a).status_code, 404)
        self.usager.groups_id = [(4, self.groupe.id)]
        self.assertEqual(self._manifeste(self.chemin_a).status_code, 200)

    def test_page_d_installation(self):
        self._restreindre(self.agenda)
        # Sans session : connexion d'abord, l'appli peut être offerte à l'usager.
        reponse = self._page(self.chemin_b)
        self.assertEqual(reponse.status_code, 303)
        self.assertEqual(urlsplit(reponse.headers['Location']).path, '/web/login')
        self.authenticate('essai.pwa', MOT_DE_PASSE)
        self.assertEqual(self._page(self.chemin_b).status_code, 404)
        self.assertEqual(self._page(self.chemin_a).status_code, 200)

    # --- une appli déjà installée (avant 18.0.3.36.0 compris) --------------

    def test_ouverture_d_une_tuile_retiree_ouvre_le_client_complet(self):
        self._restreindre(self.agenda)
        self.authenticate('essai.pwa', MOT_DE_PASSE)
        reponse = self.url_open(
            f'/{self.chemin_b}/12?debug=1', allow_redirects=False)
        self.assertEqual(reponse.status_code, 303)
        cible = urlsplit(reponse.headers['Location'])
        self.assertEqual(cible.path, f'/odoo/action-{self.action_b.id}/12')
        self.assertEqual(cible.query, 'debug=1')

    def test_ouverture_d_une_tuile_offerte(self):
        self._restreindre(self.agenda)
        self.authenticate('essai.pwa', MOT_DE_PASSE)
        # Premier rendu du client web : les paquets d'assets dépassent parfois 12 s.
        reponse = self.url_open(
            f'/{self.chemin_a}/12', allow_redirects=False, timeout=90)
        self.assertEqual(reponse.status_code, 200)
        self.assertIn('o_web_client', reponse.text)

    def test_ouverture_par_une_autre_forme_d_url_est_renvoyee(self):
        self._restreindre(self.agenda)
        self.authenticate('essai.pwa', MOT_DE_PASSE)
        b = self.action_b.id
        for url, cible in (
            (f'/scoped_app/12/action-{b}', f'/odoo/12/action-{b}'),
            ('/scoped_app/essai_pwa_tag', '/odoo/essai_pwa_tag'),
            (f'/scoped_app/new?action={b}', '/odoo/new'),
            ('/scoped_app/res.partner/5', '/odoo/res.partner/5'),
        ):
            with self.subTest(url=url):
                reponse = self.url_open(url, allow_redirects=False)
                self.assertEqual(reponse.status_code, 303)
                self.assertEqual(urlsplit(reponse.headers['Location']).path, cible)

    def test_ouverture_sans_session_passe_par_la_connexion(self):
        self._restreindre(self.agenda)
        reponse = self.url_open(f'/{self.chemin_b}', allow_redirects=False)
        self.assertEqual(reponse.status_code, 303)
        self.assertEqual(urlsplit(reponse.headers['Location']).path, '/web/login')

    # --- la migration ------------------------------------------------------

    def test_migration_reprend_l_ancienne_liste(self):
        self.params.set_param(LEGACY_MODULES_PARAM, ' essai_pwa_a , module_disparu ')
        migration = _migration()
        migration.migrate(self.env.cr, '18.0.3.35.1')
        self.assertEqual(self.params.get_param(RESTRICT_PARAM), 'True')
        self.assertTrue(self.agenda.installable)
        self.assertFalse(self.discussion.installable)
        self.assertEqual(
            self.params.get_param(LEGACY_MODULES_PARAM),
            ' essai_pwa_a , module_disparu ',
            "l'ancien paramètre reste en place pour un retour en arrière")
        # Rejouée, elle ne change rien.
        migration.migrate(self.env.cr, '18.0.3.35.1')
        self.assertEqual(self.Apps.search_count([('installable', '=', True)]), 1)

    def test_migration_sans_ancienne_liste_ne_restreint_pas(self):
        self.params.set_param(LEGACY_MODULES_PARAM, False)
        _migration().migrate(self.env.cr, '18.0.3.35.1')
        self.assertFalse(self.params.get_param(RESTRICT_PARAM))
        self.assertFalse(self.Apps.search_count([('installable', '=', True)]))
