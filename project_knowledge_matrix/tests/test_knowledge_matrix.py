"""Matrices et éléments : le vrai produit, celui qui reste après le découpage.

C'est le sous-système que toute base en service emploie, donc celui dont une
régression touche le plus sûrement un client.
"""

from odoo import fields
from odoo.exceptions import ValidationError
from odoo.tests import TransactionCase


class MatrixCase(TransactionCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.projet = cls.env['project.project'].create({'name': 'Projet matrice d\'essai'})
        cls.section = cls.env['project.knowledge.section'].create({
            'name': 'Section d\'essai', 'code': 'TESTSEC',
        })
        cls.matrice = cls.env['project.knowledge.matrix'].create({
            'name': 'Matrice d\'essai', 'project_id': cls.projet.id,
        })

    def _element(self, decision_id, state='pending', **kwargs):
        valeurs = {
            'decision_id': decision_id,
            'name': f'Élément {decision_id}',
            'matrix_id': self.matrice.id,
            'section_id': self.section.id,
            'state': state,
        }
        valeurs.update(kwargs)
        return self.env['project.knowledge.item'].create(valeurs)


class TestMatrixStatistics(MatrixCase):

    def test_statistics_on_a_hand_counted_matrix(self):
        """Six éléments, dont un hors décompte.

        ``na`` sort du dénominateur ; ``done`` et ``accepted`` comptent tous les
        deux comme complétés. Donc 5 éléments retenus, 2 complétés, 2 en
        attente, 40 % d'avancement.
        """
        self._element('A1', 'done')
        self._element('A2', 'accepted')
        self._element('A3', 'pending')
        self._element('A4', 'pending')
        self._element('A5', 'in_progress')
        self._element('A6', 'na')

        self.assertEqual(self.matrice.item_count, 5)
        self.assertEqual(self.matrice.completed_count, 2)
        self.assertEqual(self.matrice.pending_count, 2)
        self.assertAlmostEqual(self.matrice.progress, 40.0, places=4)

    def test_an_empty_matrix_shows_zero_progress(self):
        self.assertEqual(self.matrice.item_count, 0)
        self.assertEqual(self.matrice.progress, 0.0)

    def test_a_matrix_of_only_na_items_does_not_divide_by_zero(self):
        self._element('B1', 'na')
        self._element('B2', 'na')
        self.assertEqual(self.matrice.item_count, 0)
        self.assertEqual(self.matrice.progress, 0.0)

    def test_statistics_follow_a_state_change(self):
        element = self._element('C1', 'pending')
        self.assertEqual(self.matrice.completed_count, 0)
        element.action_done()
        self.assertEqual(self.matrice.completed_count, 1)
        self.assertAlmostEqual(self.matrice.progress, 100.0, places=4)


class TestDecisionId(MatrixCase):

    def test_decision_id_is_upper_cased_on_create(self):
        element = self._element('in55')
        self.assertEqual(element.decision_id, 'IN55')

    def test_decision_id_is_upper_cased_on_write(self):
        element = self._element('D1')
        element.decision_id = 'd2'
        self.assertEqual(element.decision_id, 'D2')

    def test_a_malformed_decision_id_is_refused(self):
        for mauvais in ('1A', 'A-1', 'A 1', 'A1B', '@1'):
            with self.subTest(decision_id=mauvais):
                with self.assertRaises(ValidationError):
                    self._element(mauvais)

    def test_well_formed_decision_ids_are_accepted(self):
        for bon in ('A1', 'B6', 'IN55'):
            with self.subTest(decision_id=bon):
                self.assertTrue(self._element(bon))


class TestItemStateMachine(MatrixCase):

    def test_the_action_buttons_move_the_state(self):
        element = self._element('E1')
        element.action_start()
        self.assertEqual(element.state, 'in_progress')
        element.action_done()
        self.assertEqual(element.state, 'done')
        element.action_reset()
        self.assertEqual(element.state, 'pending')

    def test_toggle_na_goes_both_ways(self):
        element = self._element('E2')
        element.action_toggle_na()
        self.assertEqual(element.state, 'na')
        element.action_toggle_na()
        self.assertNotEqual(element.state, 'na')

    def test_the_decision_track(self):
        element = self._element('E3')
        element.action_propose()
        self.assertEqual(element.state, 'proposed')
        element.action_accept()
        self.assertEqual(element.state, 'accepted')
        element.action_supersede()
        self.assertEqual(element.state, 'superseded')
        self.assertTrue(element.superseded_by_id)

    def test_superseding_gives_the_successor_a_free_decision_id(self):
        """Le successeur ne peut pas reprendre l'identifiant du prédécesseur.

        ``decision_id`` est unique par matrice. La copie telle quelle violait la
        contrainte : le bouton « Remplacer » levait une erreur de base de
        données à chaque appel, et la production porte 0 élément remplacé sur
        660. Le successeur prend le premier numéro libre du même préfixe.
        """
        self._element('G1')
        self._element('G2')
        element = self._element('G3')

        element.action_supersede()
        successeur = element.superseded_by_id

        self.assertTrue(successeur)
        self.assertEqual(successeur.decision_id, 'G4')
        self.assertEqual(successeur.state, 'pending')
        self.assertEqual(successeur.supersedes_id, element)

    def test_superseding_twice_does_not_collide(self):
        element = self._element('H1')
        element.action_supersede()
        premier = element.superseded_by_id
        premier.action_supersede()
        second = premier.superseded_by_id
        self.assertEqual(premier.decision_id, 'H2')
        self.assertEqual(second.decision_id, 'H3')

    def test_superseding_ignores_another_matrix(self):
        """L'unicité est par matrice : un H1 ailleurs ne décale pas la suite."""
        autre_matrice = self.env['project.knowledge.matrix'].create({
            'name': 'Autre matrice', 'project_id': self.projet.id,
        })
        for identifiant in ('J1', 'J2', 'J3'):
            self.env['project.knowledge.item'].create({
                'decision_id': identifiant, 'name': f'Ailleurs {identifiant}',
                'matrix_id': autre_matrice.id, 'section_id': self.section.id,
            })
        element = self._element('J1')
        element.action_supersede()
        self.assertEqual(element.superseded_by_id.decision_id, 'J2')

    def test_a_state_change_closes_the_open_follow_up_activities(self):
        """Compléter un élément ferme le rappel qui le poursuivait.

        Sans ça, le cron de suivi continue de relancer sur un élément réglé,
        et le drapeau ``followup_activity_created`` l'empêche d'en recréer un
        quand il redeviendra pertinent.
        """
        element = self._element('F1')
        type_activite = self.env.ref(
            'project_knowledge_matrix.mail_activity_type_knowledge_overdue',
            raise_if_not_found=False,
        )
        if not type_activite:
            self.skipTest('Type d\'activité de suivi absent de cette base')

        element.activity_schedule(
            'project_knowledge_matrix.mail_activity_type_knowledge_overdue',
            user_id=self.env.user.id,
        )
        element.followup_activity_created = True
        self.assertTrue(element.activity_ids)

        element.state = 'done'

        self.assertFalse(element.activity_ids)
        self.assertFalse(element.followup_activity_created)


class TestDecisionHorsFlux(MatrixCase):
    """Une décision restée dans un état d'information n'avait plus d'issue.

    Les boutons du flux de décision exigeaient « En attente » ou « Proposée ».
    Une décision « En cours », « Complété » ou « S/O » n'affichait donc aucun
    bouton dans la fiche, et la barre d'état n'est pas cliquable sous Odoo 18.
    """

    ETATS_HORS_FLUX = ('in_progress', 'done', 'na')

    def _boutons_visibles(self, state, item_type='decision'):
        from lxml import etree
        from odoo.tools.safe_eval import safe_eval
        vue = self.env['project.knowledge.item'].get_views([(False, 'form')])
        arch = etree.fromstring(vue['views']['form']['arch'])
        visibles = set()
        for bouton in arch.xpath('//header/button[@type="object"]'):
            cache = bouton.get('invisible')
            if not cache or not safe_eval(cache, {'state': state, 'item_type': item_type,
                                                  'project_id': False}):
                visibles.add(bouton.get('name'))
        return visibles

    def test_une_decision_hors_flux_a_ses_issues(self):
        for etat in self.ETATS_HORS_FLUX:
            with self.subTest(etat=etat):
                self.assertLessEqual(
                    {'action_propose', 'action_accept', 'action_reset'},
                    self._boutons_visibles(etat))

    def test_le_flux_garde_ses_interdits(self):
        """Pas de raccourci : une décision remplacée, acceptée ou rejetée ne s'accepte pas."""
        for etat in ('accepted', 'superseded', 'rejected'):
            with self.subTest(etat=etat):
                self.assertNotIn('action_accept', self._boutons_visibles(etat))
        self.assertNotIn('action_propose', self._boutons_visibles('superseded'))
        self.assertNotIn('action_reset', self._boutons_visibles('superseded'))
        self.assertNotIn('action_reset', self._boutons_visibles('accepted'))

    def test_un_element_d_information_ne_change_pas(self):
        for etat in ('pending', 'in_progress', 'done', 'na'):
            with self.subTest(etat=etat):
                visibles = self._boutons_visibles(etat, item_type='info')
                self.assertFalse(visibles & {'action_propose', 'action_accept',
                                             'action_reject', 'action_supersede'})

    def test_accepter_depuis_en_cours_pose_la_date_si_vide(self):
        decision = self._element('K1', state='in_progress', item_type='decision')
        decision.action_accept()
        self.assertEqual(decision.state, 'accepted')
        self.assertEqual(decision.decision_date, fields.Date.today())

    def test_accepter_garde_la_date_de_decision_saisie(self):
        decision = self._element('K2', state='in_progress', item_type='decision',
                                 decision_date='2026-11-14')
        decision.action_accept()
        self.assertEqual(str(decision.decision_date), '2026-11-14')

    def test_reinitialiser_une_decision_completee_vide_sa_date(self):
        decision = self._element('K3', state='done', item_type='decision',
                                 completion_date='2026-10-01')
        decision.action_reset()
        self.assertEqual(decision.state, 'pending')
        self.assertFalse(decision.completion_date)


class TestActionsDeListe(MatrixCase):
    """Les actions de liste n'emmènent pas une décision hors de son flux.

    « Démarrer », « Marquer complété » et « Marquer S/O » posent un état
    d'information : elles laissent les décisions telles quelles et le disent.
    « Réinitialiser » suit les gardes du bouton de la fiche.
    """

    def _lancer(self, xmlid, elements):
        action = self.env.ref(f'project_knowledge_matrix.{xmlid}')
        return action.with_context(
            active_model='project.knowledge.item',
            active_ids=elements.ids, active_id=elements[:1].id,
        ).run()

    def _selection(self, etat_info, etat_decision):
        info = self._element('L1', state=etat_info)
        decision = self._element('L2', state=etat_decision, item_type='decision')
        return info, decision

    def _avis(self, retour, nombre):
        self.assertEqual(retour.get('tag'), 'display_notification')
        self.assertTrue(retour['params']['message'].startswith(f'{nombre} décision(s) '),
                        retour['params']['message'])

    def test_demarrer_laisse_la_decision(self):
        info, decision = self._selection('pending', 'pending')
        retour = self._lancer('action_item_mark_in_progress', info | decision)
        self.assertEqual(info.state, 'in_progress')
        self.assertEqual(decision.state, 'pending')
        self._avis(retour, 1)

    def test_completer_laisse_la_decision(self):
        info, decision = self._selection('in_progress', 'pending')
        retour = self._lancer('action_item_mark_done', info | decision)
        self.assertEqual(info.state, 'done')
        self.assertEqual(info.completion_date, fields.Date.today())
        self.assertEqual(decision.state, 'pending')
        self.assertFalse(decision.completion_date)
        self._avis(retour, 1)

    def test_sans_objet_laisse_la_decision(self):
        info, decision = self._selection('pending', 'proposed')
        retour = self._lancer('action_item_mark_na', info | decision)
        self.assertEqual(info.state, 'na')
        self.assertEqual(decision.state, 'proposed')
        self._avis(retour, 1)

    def test_sans_decision_pas_d_avis(self):
        info = self._element('L3', state='pending')
        self.assertFalse(self._lancer('action_item_mark_done', info))
        self.assertEqual(info.state, 'done')

    def test_une_decision_deja_dans_l_etat_vise_n_est_pas_comptee(self):
        decision = self._element('L4', state='na', item_type='decision')
        self.assertFalse(self._lancer('action_item_mark_na', decision))

    def test_reinitialiser_suit_les_gardes_de_la_fiche(self):
        acceptee = self._element('L5', state='accepted', item_type='decision',
                                 decision_date='2026-11-14')
        remplacee = self._element('L6', state='superseded', item_type='decision')
        rejetee = self._element('L7', state='rejected', item_type='decision')
        completee = self._element('L8', state='done', item_type='decision',
                                  completion_date='2026-10-01')
        info = self._element('L9', state='done', completion_date='2026-10-01')
        en_attente = self._element('L10', state='pending', item_type='decision')
        retour = self._lancer('action_item_reset',
                              acceptee | remplacee | rejetee | completee | info | en_attente)
        self.assertEqual(acceptee.state, 'accepted')
        self.assertEqual(str(acceptee.decision_date), '2026-11-14')
        self.assertEqual(en_attente.state, 'pending')
        self.assertEqual(remplacee.state, 'superseded')
        self.assertEqual((rejetee | completee | info).mapped('state'), ['pending'] * 3)
        self.assertFalse(completee.completion_date)
        self._avis(retour, 2)

    def test_sans_objet_n_ecarte_pas_une_decision_tranchee(self):
        """Le dégât d'origine : une décision acceptée passait en S/O en lot."""
        acceptee = self._element('L11', state='accepted', item_type='decision',
                                 decision_date='2026-11-14')
        rejetee = self._element('L12', state='rejected', item_type='decision')
        remplacee = self._element('L13', state='superseded', item_type='decision')
        retour = self._lancer('action_item_mark_na', acceptee | rejetee | remplacee)
        self.assertEqual((acceptee | rejetee | remplacee).mapped('state'),
                         ['accepted', 'rejected', 'superseded'])
        self.assertEqual(str(acceptee.decision_date), '2026-11-14')
        self._avis(retour, 3)
