"""La passe Gen se voit, et un OdJ se re-pré-remplit.

Ces tests gardent cinq promesses :

* **« en cours » se cherche** sur le compte rendu comme sur l'OdJ, et rend ce
  que le calcul affiche : sans méthode de recherche, Odoo rendait toute la
  table pour une seule passe en cours ;
* **changer le projet d'un OdJ brouillon relance le pré-remplissage** avec le
  motif « projet », une seule fois, après une note « Projet changé » qui nomme
  l'ancien et le nouveau (le projet est obligatoire en base : un OdJ en a un dès
  sa création) ;
* **rien ne repart** quand le projet ne change pas, sur un OdJ qui n'est plus
  brouillon, pendant une passe en cours (la note dit de relancer), quand la
  passe automatique est éteinte, sur une écriture de plusieurs OdJ, sous un
  utilisateur qui n'est pas gestionnaire, ni sur un OdJ que son créateur a
  exclu de la passe automatique (rendez-vous, cahier d'entrevue) ;
* **le bouton passe par un assistant de consignes** : la passe part en motif
  « manuel », les consignes vont au fil et au pont, et seul un gestionnaire
  lance ;
* **le pont reçoit le motif et les consignes**, et seulement après le commit.
"""

import importlib.util
from datetime import timedelta
from unittest.mock import patch

from odoo import fields
from odoo.exceptions import UserError
from odoo.modules.module import get_module_path
from odoo.tests import TransactionCase, new_test_user, tagged

PONT = 'odoo.addons.bf_ai_bridge.models.bf_ai_bridge.BfAiBridge'


@tagged('post_install', '-at_install')
class TestPasseGenVisible(TransactionCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.env['ir.config_parameter'].sudo().set_param('bf_ai_bridge.tenant', 'bf')
        cls.env['ir.config_parameter'].sudo().set_param('bf_meeting.agenda_auto_refine', '1')
        cls.env['ir.config_parameter'].sudo().set_param('bf_meeting.refine_stale_minutes', '35')
        cls.gestionnaire = new_test_user(
            cls.env, login='essai-gestionnaire-passe', name='Gestionnaire du banc',
            email='gestionnaire@essai.test',
            groups='base.group_user,bf_meeting.group_meeting_manager')
        cls.simple = new_test_user(
            cls.env, login='essai-simple-passe', name='Utilisatrice du banc',
            email='simple-passe@essai.test',
            groups='base.group_user,bf_meeting.group_meeting_user')
        cls.projet_a = cls.env['project.project'].create({'name': 'Mandat A du banc'})
        cls.projet_b = cls.env['project.project'].create({'name': 'Mandat B du banc'})

    def setUp(self):
        super().setUp()
        for cible, attr, valeur in (
                (PONT, 'available', True),
                (PONT, 'check_available', True)):
            p = patch(f'{cible}.{attr}', return_value=valeur)
            p.start()
            self.addCleanup(p.stop)
        p = patch.object(self.registry['meeting.record'], '_bf_gen_actif', return_value=True)
        p.start()
        self.addCleanup(p.stop)
        self.lancer = patch.object(self.registry['meeting.agenda'], '_launch_refine_agenda')
        self.lancements = self.lancer.start()
        self.addCleanup(self.lancer.stop)

    # ── Outils ───────────────────────────────────────────────────────────

    def _odj(self, **vals):
        vals.setdefault('name', 'OdJ du banc')
        vals.setdefault('project_id', self.projet_a.id)
        return self.env['meeting.agenda'].create(vals)

    def _changer(self, odj, projet, user=None):
        odj.with_user(user or self.gestionnaire).write({'project_id': projet.id})

    def _motifs(self):
        return [c.kwargs.get('motif') for c in self.lancements.call_args_list]

    def _notes(self, odj, titre):
        return odj.message_ids.filtered(lambda m: titre in (m.body or ''))

    # ── « en cours » se cherche ──────────────────────────────────────────

    def _recherche_concorde(self, modele, vals):
        maintenant = fields.Datetime.now()
        recente = self.env[modele].create(dict(vals, name='passe récente'))
        perdue = self.env[modele].create(dict(vals, name='passe perdue'))
        jamais = self.env[modele].create(dict(vals, name='jamais lancée'))
        finie = self.env[modele].create(dict(vals, name='passe finie'))
        self.env.cr.execute(
            f"UPDATE {self.env[modele]._table} SET refine_state = %s, refine_date = %s WHERE id = %s",
            ('queued', maintenant - timedelta(minutes=5), recente.id))
        self.env.cr.execute(
            f"UPDATE {self.env[modele]._table} SET refine_state = %s, refine_date = %s WHERE id = %s",
            ('queued', maintenant - timedelta(minutes=50), perdue.id))
        self.env.cr.execute(
            f"UPDATE {self.env[modele]._table} SET refine_state = %s, refine_date = %s WHERE id = %s",
            ('done', maintenant - timedelta(minutes=1), finie.id))
        self.env.invalidate_all()
        lot = recente | perdue | jamais | finie
        self.assertEqual(lot.filtered('refine_in_progress'), recente)
        dom = [('id', 'in', lot.ids)]
        self.assertEqual(self.env[modele].search(dom + [('refine_in_progress', '=', True)]), recente)
        self.assertEqual(self.env[modele].search(dom + [('refine_in_progress', '!=', False)]), recente)
        self.assertEqual(self.env[modele].search(dom + [('refine_in_progress', '=', False)]),
                         perdue | jamais | finie)
        self.assertEqual(self.env[modele].search(dom + [('refine_in_progress', '!=', True)]),
                         perdue | jamais | finie)
        return recente, perdue

    def test_recherche_en_cours_compte_rendu(self):
        self._recherche_concorde('meeting.record', {'date': '2026-12-15 15:00:00'})

    def test_recherche_en_cours_odj(self):
        self._recherche_concorde('meeting.agenda', {'project_id': self.projet_a.id})

    def test_filtre_a_reprendre_compte_rendu(self):
        recente, perdue = self._recherche_concorde(
            'meeting.record', {'date': '2026-12-15 15:00:00'})
        echec = self.env['meeting.record'].create({'name': 'échec', 'date': '2026-12-15 15:00:00'})
        echec_envoye = echec.copy({'name': 'échec envoyé'})
        self.env.cr.execute("UPDATE meeting_record SET refine_state = 'error' WHERE id IN %s",
                            (tuple((echec | echec_envoye).ids),))
        self.env.cr.execute("UPDATE meeting_record SET report_state = 'sent' WHERE id = %s",
                            (echec_envoye.id,))
        self.env.invalidate_all()
        # Le domaine du filtre « Raffinement à reprendre », tel que la vue le pose.
        a_reprendre = self.env['meeting.record'].search([
            ('id', 'in', (recente | perdue | echec | echec_envoye).ids),
            ('report_state', '=', 'draft'), '|', ('refine_state', '=', 'error'),
            '&', ('refine_state', '=', 'queued'), ('refine_in_progress', '=', False)])
        self.assertEqual(a_reprendre, perdue | echec)

    # ── Projet posé ou changé ────────────────────────────────────────────

    def test_creation_avec_projet_lance_une_fois(self):
        self._odj(project_id=self.projet_a.id)
        self.assertEqual(self._motifs(), ['creation'])

    def test_projet_change_relance_et_nomme_l_ancien(self):
        odj = self._odj(project_id=self.projet_a.id)
        self._changer(odj, self.projet_b)
        self.assertEqual(self._motifs(), ['creation', 'projet'])
        note = self._notes(odj, 'Projet changé')
        self.assertEqual(len(note), 1)
        self.assertEqual(note.subtype_id, self.env.ref('mail.mt_note'))
        self.assertIn('Mandat A du banc', note.body)
        self.assertIn('Mandat B du banc', note.body)

    def test_meme_projet_ne_relance_pas(self):
        odj = self._odj(project_id=self.projet_a.id)
        self._changer(odj, self.projet_a)
        self.assertEqual(self._motifs(), ['creation'])
        self.assertFalse(self._notes(odj, 'Projet changé'))

    def test_ecriture_en_lot_ne_relance_pas(self):
        odj = self._odj() | self._odj(name='Second OdJ du banc')
        odj.with_user(self.gestionnaire).write({'project_id': self.projet_b.id})
        self.assertEqual(self._motifs(), ['creation', 'creation'])

    def test_utilisateur_simple_ne_relance_pas(self):
        # La règle « membres du projet » : abonnée aux deux, elle peut écrire.
        (self.projet_a | self.projet_b).message_subscribe(
            partner_ids=self.simple.partner_id.ids)
        odj = self._odj()
        self._changer(odj, self.projet_b, self.simple)
        self.assertEqual(self._motifs(), ['creation'])

    def test_odj_exclu_par_son_createur_ne_relance_pas(self):
        odj = self.env['meeting.agenda'].with_context(skip_auto_refine=True).create(
            {'name': 'OdJ de rendez-vous', 'project_id': self.projet_a.id})
        self.assertTrue(odj.refine_auto_excluded)
        # Plus tard, hors du contexte du créateur : seul le champ peut l'arrêter.
        odj = odj.with_env(self.env)
        self._changer(odj, self.projet_b)
        self.assertEqual(self._motifs(), [])
        self.assertFalse(self._notes(odj, 'Projet changé'))
        # Le bouton, lui, reste offert.
        odj.with_user(self.gestionnaire).action_refine_agenda()
        self.assertEqual(self._motifs(), ['manuel'])

    def test_import_ne_lance_rien(self):
        self.env['meeting.agenda'].with_context(import_file=True).create(
            {'name': 'OdJ importé', 'project_id': self.projet_a.id})
        self.assertEqual(self._motifs(), [])

    def test_migration_exclut_les_odj_existants(self):
        chemin = get_module_path('bf_meeting') + '/migrations/18.0.3.79.0/post-migrate.py'
        spec = importlib.util.spec_from_file_location('bf_meeting_mig_3_79_0', chemin)
        migration = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(migration)
        ouvert = self._odj(name='OdJ à contributions ouvertes d\'avance')
        ordinaire = self._odj(name='OdJ ordinaire')
        self.env.cr.execute("UPDATE meeting_agenda SET contributions_preopened = TRUE, "
                            "refine_auto_excluded = FALSE WHERE id = %s", (ouvert.id,))
        self.env.cr.execute("UPDATE meeting_agenda SET contributions_preopened = FALSE, "
                            "refine_auto_excluded = FALSE WHERE id = %s", (ordinaire.id,))
        migration.migrate(self.env.cr, '18.0.3.78.2')
        self.env.invalidate_all()
        self.assertTrue(ouvert.refine_auto_excluded)
        self.assertFalse(ordinaire.refine_auto_excluded)

    def test_exclusion_ne_se_copie_pas(self):
        odj = self.env['meeting.agenda'].with_context(skip_auto_refine=True).create(
            {'name': 'OdJ de rendez-vous', 'project_id': self.projet_a.id})
        # Copiée hors du contexte de son créateur : la copie repasse sous la règle commune.
        self.assertFalse(odj.with_env(self.env).copy().refine_auto_excluded)

    def test_odj_confirme_ne_relance_pas(self):
        odj = self._odj(project_id=self.projet_a.id)
        odj.state = 'confirmed'
        self._changer(odj, self.projet_b)
        self.assertEqual(self._motifs(), ['creation'])
        self.assertFalse(self._notes(odj, 'Projet changé'))

    def test_passe_en_cours_ne_double_pas(self):
        odj = self._odj()
        odj._set_refine_state('queued', 'passe du banc')
        self._changer(odj, self.projet_b)
        self.assertEqual(self._motifs(), ['creation'])
        note = self._notes(odj, 'Projet changé')
        self.assertEqual(len(note), 1)
        self.assertIn('tourne déjà', note.body)

    def test_passe_automatique_eteinte(self):
        self.env['ir.config_parameter'].sudo().set_param('bf_meeting.agenda_auto_refine', '0')
        odj = self._odj()
        self._changer(odj, self.projet_b)
        self.assertEqual(self._motifs(), [])
        self.assertFalse(self._notes(odj, 'Projet changé'))

    def test_contexte_skip_auto_refine(self):
        odj = self._odj()
        odj.with_user(self.gestionnaire).with_context(
            skip_auto_refine=True).write({'project_id': self.projet_b.id})
        self.assertEqual(self._motifs(), ['creation'])

    # ── Le bouton : assistant de consignes, motif « manuel » ─────────────

    def test_bouton_ouvre_l_assistant(self):
        odj = self._odj(project_id=self.projet_a.id).with_user(self.gestionnaire)
        action = odj.action_open_refine_agenda_wizard()
        self.assertEqual(action['res_model'], 'meeting.agenda.refine.wizard')
        self.assertEqual(action['context']['default_agenda_id'], odj.id)

    def test_assistant_lance_en_manuel_avec_consignes(self):
        odj = self._odj(project_id=self.projet_a.id)
        self.lancements.reset_mock()
        assistant = self.env['meeting.agenda.refine.wizard'].with_user(self.gestionnaire).create({
            'agenda_id': odj.id,
            'instructions': "Prévoir un sujet <b>hébergement</b>.\nOn est en phase 2.",
        })
        action = assistant.action_launch()
        self.assertEqual(action['params']['next'], {'type': 'ir.actions.act_window_close'})
        appel = self.lancements.call_args
        self.assertEqual(appel.kwargs['motif'], 'manuel')
        self.assertIn('phase 2', appel.kwargs['instructions'])
        note = self._notes(odj, 'Consignes de pré-remplissage')
        self.assertEqual(len(note), 1)
        self.assertEqual(note.subtype_id, self.env.ref('mail.mt_note'))
        self.assertIn('&lt;b&gt;hébergement', note.body, "les consignes sont échappées")

    def test_sans_consigne_pas_de_note(self):
        odj = self._odj(project_id=self.projet_a.id)
        odj.with_user(self.gestionnaire).action_refine_agenda()
        self.assertEqual(self._motifs()[-1], 'manuel')
        self.assertFalse(self._notes(odj, 'Consignes de pré-remplissage'))

    def test_utilisateur_simple_refuse(self):
        odj = self._odj(project_id=self.projet_a.id)
        with self.assertRaises(UserError):
            odj.with_user(self.simple).action_open_refine_agenda_wizard()
        with self.assertRaises(UserError):
            odj.with_user(self.simple).action_refine_agenda("consigne")

    def test_bouton_refuse_pendant_une_passe(self):
        odj = self._odj(project_id=self.projet_a.id)
        odj._set_refine_state('queued', 'passe du banc')
        with self.assertRaises(UserError):
            odj.with_user(self.gestionnaire).action_open_refine_agenda_wizard()

    # ── Ce que le pont reçoit ────────────────────────────────────────────

    def test_le_pont_recoit_motif_et_consignes(self):
        self.lancer.stop()
        odj = self.env['meeting.agenda'].with_context(skip_auto_refine=True).create(
            {'name': 'OdJ du pont', 'project_id': self.projet_a.id})
        fils, envois = [], []

        class FilRetenu:
            def __init__(self, target, daemon=None):
                fils.append(target)

            def start(self):
                pass

        def poster(socket_path, route, payload, timeout):
            envois.append((route, payload))
            return {'status': 'ok', 'message': ''}

        with patch('odoo.addons.bf_meeting.models.meeting_agenda.threading.Thread', FilRetenu), \
                patch('odoo.addons.bf_meeting.models.meeting_agenda.transport.post', poster), \
                patch(PONT + '.socket_path', return_value='/tmp/essai-passe.sock'):
            odj._launch_refine_agenda(silent=True, motif='projet', instructions='phase 2')
            self.assertEqual(odj.refine_state, 'queued')
            self.assertEqual(envois, [], "rien ne part avant le commit")
            self.assertTrue(any(getattr(f, '__self__', None).__class__ is FilRetenu
                                for f in self.env.cr.postcommit._funcs),
                            "le fil attend le commit")
            # Le fil ouvre son propre curseur après l'envoi : on l'arrête là.
            with patch('odoo.registry', side_effect=RuntimeError('arrêt du banc')), \
                    self.assertRaises(RuntimeError):
                fils[0]()
        self.assertEqual(envois[0][0], '/refine-agenda')
        self.assertEqual(envois[0][1]['motif'], 'projet')
        self.assertEqual(envois[0][1]['user_notes'], 'phase 2')
        self.assertEqual(envois[0][1]['agenda_id'], odj.id)
