"""Tableau « à faire » des rencontres.

Ce que la 18.0.3.83.0 change, et que ces essais tiennent :
- une série récurrente tient sur UNE carte par colonne, les autres
  occurrences repliées dessous ;
- une rencontre passée ne réclame plus son OdJ : ses étapes d'OdJ non faites
  sont « sans objet », et la carte va au compte rendu ;
- les noms arrivent en texte, dans la langue du lecteur, pas en JSON ;
- « Masquer toute la série » vaut aussi pour ses occurrences futures ;
- trois colonnes et une action par carte ;
- le délai médian rencontre → CR envoyé ne compte que les CR que le lecteur
  peut lire.
"""
from datetime import timedelta

from odoo import fields
from odoo.exceptions import AccessError
from odoo.tests import tagged
from odoo.tests.common import TransactionCase, new_test_user


@tagged('post_install', '-at_install')
class TestTableauAFaire(TransactionCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.user = new_test_user(
            cls.env, login='renc_essai', name='Rencontres essai',
            groups='base.group_user,bf_meeting.group_meeting_manager',
        )
        cls.user.bf_meeting_dashboard_lookahead_days = 14
        cls.user.bf_meeting_dashboard_lookback_days = 180
        cls.client = cls.env['res.partner'].create({'name': 'Client essai'})
        cls.project = cls.env['project.project'].create({'name': 'Projet commun essai'})
        cls.project.message_subscribe(partner_ids=cls.user.partner_id.ids)
        cls.Dash = cls.env['meeting.dashboard'].with_user(cls.user)
        cls.now = fields.Datetime.now().replace(microsecond=0)

    def _event(self, start, name, **extra):
        vals = {
            'name': name,
            'start': start,
            'stop': start + timedelta(hours=1),
            'user_id': self.user.id,
            'partner_ids': [(6, 0, [self.user.partner_id.id, self.client.id])],
        }
        vals.update(extra)
        return self.env['calendar.event'].create(vals)

    def _series(self, start, name, count):
        jour = ('mon', 'tue', 'wed', 'thu', 'fri', 'sat', 'sun')[start.weekday()]
        base = self._event(
            start, name, recurrency=True, rrule_type='weekly', interval=1,
            end_type='count', count=count, event_tz='UTC', **{jour: True},
        )
        events = base.recurrence_id.calendar_event_ids
        self.assertEqual(len(events), count)
        return base.recurrence_id, events.sorted('start')

    def _data(self):
        self.env.flush_all()
        return self.Dash.get_dashboard_data(400)

    def _cards(self, data, column, name):
        return [c for c in data['columns'][column] if c['name'] == name]

    # ------------------------------------------------------------ séries

    def test_une_serie_a_venir_tient_sur_une_carte(self):
        name = 'Statutaire essai a venir'
        _rec, events = self._series(self.now + timedelta(days=1), name, 6)
        data = self._data()
        cards = self._cards(data, 'prepare', name)
        self.assertEqual(len(cards), 1, "une seule carte pour la série")
        card = cards[0]
        self.assertEqual(card['event_id'], events[0].id, "la PROCHAINE occurrence")
        # Horizon de 14 jours : J+1 et J+8 dedans, J+15 et au-delà dehors.
        self.assertEqual(card['series_more'], 1)
        self.assertEqual(len(card['series_items']), 1)
        self.assertEqual(card['next_action'], 'create_agenda')
        self.assertGreaterEqual(data['kpis']['beyond_horizon'], 1)

    def test_une_serie_au_dela_de_l_horizon_compte_une_fois(self):
        name = 'Statutaire essai loin'
        avant = self._data()['kpis']['beyond_horizon']
        self._series(self.now + timedelta(days=30), name, 4)
        data = self._data()
        self.assertFalse(self._cards(data, 'prepare', name))
        self.assertEqual(data['kpis']['beyond_horizon'], avant + 1)

    def test_une_serie_passee_sans_cr_tient_sur_une_carte(self):
        name = 'Statutaire essai passee'
        _rec, events = self._series(self.now - timedelta(days=22), name, 3)
        data = self._data()
        cards = self._cards(data, 'write', name)
        self.assertEqual(len(cards), 1)
        card = cards[0]
        self.assertEqual(card['event_id'], events[-1].id, "la PLUS RÉCENTE occurrence")
        self.assertEqual(card['series_more'], 2)
        self.assertEqual(
            {i['event_id'] for i in card['series_items']}, set(events[:-1].ids))

    def test_masquer_la_serie_vaut_pour_ses_occurrences_futures(self):
        name = 'Statutaire essai masquee'
        rec, events = self._series(self.now + timedelta(days=1), name, 3)
        self.Dash.dismiss_series(rec.id)
        self.assertTrue(rec.bf_skip_dashboard)
        self.assertFalse(self._cards(self._data(), 'prepare', name))
        # La série s'allonge : l'occurrence neuve reste masquée.
        rec.write({'count': 5})
        rec._apply_recurrence()
        self.assertEqual(len(rec.calendar_event_ids), 5)
        self.assertFalse(self._cards(self._data(), 'prepare', name))

    def test_masquer_une_occurrence_laisse_la_serie(self):
        name = 'Statutaire essai une occurrence'
        _rec, events = self._series(self.now + timedelta(days=1), name, 3)
        self.Dash.dismiss_event(events[0].id)
        cards = self._cards(self._data(), 'prepare', name)
        self.assertEqual(len(cards), 1)
        self.assertEqual(cards[0]['event_id'], events[1].id)

    # ------------------------------------------------- rencontre passée

    def test_une_rencontre_passee_ne_reclame_plus_son_odj(self):
        name = 'Rencontre passee essai'
        self._event(self.now - timedelta(days=3), name)
        data = self._data()
        self.assertFalse(self._cards(data, 'prepare', name))
        card = self._cards(data, 'write', name)[0]
        self.assertEqual([s['status'] for s in card['steps'][:3]], ['na', 'na', 'na'])
        self.assertEqual(card['current_step'], 5)
        self.assertEqual(card['next_action'], 'create_record')

    def test_une_etape_d_odj_faite_reste_faite_apres_la_rencontre(self):
        name = 'Rencontre passee avec OdJ essai'
        event = self._event(self.now - timedelta(days=3), name)
        self.env['meeting.agenda'].create({
            'name': name, 'date': event.start, 'calendar_event_id': event.id,
            'project_id': self.project.id,
        })
        card = self._cards(self._data(), 'write', name)[0]
        self.assertEqual([s['status'] for s in card['steps'][:3]], ['done', 'na', 'na'])

    # ------------------------------------------------------- colonnes

    def test_cr_revise_va_a_envoyer(self):
        name = 'Rencontre CR revise essai'
        event = self._event(self.now - timedelta(days=2), name)
        record = self.env['meeting.record'].create({
            'name': name, 'date': event.start, 'calendar_event_id': event.id,
        })
        record.report_state = 'reviewed'
        data = self._data()
        self.assertFalse(self._cards(data, 'write', name))
        card = self._cards(data, 'send', name)[0]
        self.assertEqual(card['next_action'], 'open_record')
        self.assertEqual(card['record_id'], record.id)

    def test_cr_envoye_quitte_le_tableau(self):
        name = 'Rencontre CR envoye essai'
        event = self._event(self.now - timedelta(days=2), name)
        record = self.env['meeting.record'].create({
            'name': name, 'date': event.start, 'calendar_event_id': event.id,
        })
        record.write({'report_state': 'sent', 'report_sent_date': self.now})
        data = self._data()
        for column in ('prepare', 'write', 'send'):
            self.assertFalse(self._cards(data, column, name))

    # ---------------------------------------------------------- noms

    def test_le_nom_du_projet_arrive_en_texte(self):
        name = 'Rencontre projet essai'
        project = self.env['project.project'].create({'name': 'Projet essai'})
        event = self._event(self.now + timedelta(days=2), name)
        self.env['meeting.agenda'].create({
            'name': name, 'date': event.start, 'calendar_event_id': event.id,
            'project_id': project.id,
        })
        card = self._cards(self._data(), 'prepare', name)[0]
        self.assertIsInstance(card['project_name'], str)
        self.assertEqual(card['project_name'], 'Projet essai')

    # ------------------------------------------------------- actions

    def test_creer_l_odj_ouvre_un_odj_rattache(self):
        event = self._event(self.now + timedelta(days=2), 'Action OdJ essai')
        action = self.Dash.run_card_action('create_agenda', event.id, False, False)
        self.assertEqual(action['res_model'], 'meeting.agenda')
        self.assertEqual(action['context']['default_calendar_event_id'], event.id)

    def test_creer_le_cr_cree_un_cr_rattache(self):
        event = self._event(self.now - timedelta(days=2), 'Action CR essai')
        action = self.Dash.run_card_action('create_record', event.id, False, False)
        record = self.env['meeting.record'].browse(action['res_id'])
        self.assertEqual(record.calendar_event_id, event)

    def test_une_action_inconnue_est_refusee(self):
        event = self._event(self.now + timedelta(days=2), 'Action inconnue essai')
        with self.assertRaises(ValueError):
            self.Dash.run_card_action('unlink', event.id, False, False)

    # ----------------------------------------------------------- KPI

    def test_delai_median_rencontre_cr_envoye(self):
        Record = self.env['meeting.record']
        avant = self._data()['kpis']['median_sample_90d']
        for jours, heures in ((5, 24), (6, 48), (7, 72)):
            date = self.now - timedelta(days=jours)
            Record.create({
                'name': f'Median essai {jours}', 'date': date,
                'report_state': 'sent', 'report_sent_date': date + timedelta(hours=heures),
            })
        # Envoyé sans date d'envoi : ne compte pas.
        Record.create({'name': 'Median essai sans date', 'date': self.now - timedelta(days=4),
                       'report_state': 'sent'})
        kpis = self._data()['kpis']
        self.assertEqual(kpis['median_sample_90d'], avant + 3)
        if not avant:
            self.assertEqual(kpis['median_hours_to_sent_90d'], 48.0)

    # -------------------------------------------------------- accès

    def test_les_nouvelles_entrees_sont_reservees_au_groupe(self):
        outsider = new_test_user(self.env, login='hors_essai', groups='base.group_user')
        rec, _events = self._series(self.now + timedelta(days=1), 'Acces essai', 2)
        dash = self.env['meeting.dashboard'].with_user(outsider)
        with self.assertRaises(AccessError):
            dash.dismiss_series(rec.id)
        with self.assertRaises(AccessError):
            dash.run_card_action('create_agenda', _events[0].id, False, False)
        self.assertFalse(rec.bf_skip_dashboard)

    def test_un_usager_ne_voit_pas_le_projet_qu_il_ne_suit_pas(self):
        """La lecture passe par l'ORM : `rule_meeting_dashboard_line_user` s'applique."""
        membre = new_test_user(
            self.env, login='membre_essai',
            groups='base.group_user,bf_meeting.group_meeting_user',
        )
        project = self.env['project.project'].create({'name': 'Projet prive essai'})
        name = 'Rencontre projet prive essai'
        event = self._event(self.now + timedelta(days=2), name)
        self.env['meeting.agenda'].create({
            'name': name, 'date': event.start, 'calendar_event_id': event.id,
            'project_id': project.id,
        })
        self.env.flush_all()
        data = self.env['meeting.dashboard'].with_user(membre).get_dashboard_data(400)
        self.assertFalse(self._cards(data, 'prepare', name))
        project.message_subscribe(partner_ids=membre.partner_id.ids)
        self.env.flush_all()
        data = self.env['meeting.dashboard'].with_user(membre).get_dashboard_data(400)
        self.assertTrue(self._cards(data, 'prepare', name))
