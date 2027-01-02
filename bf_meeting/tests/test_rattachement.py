"""Rattacher un compte rendu à sa rencontre.

Automatique si sûr (UN candidat du même jour avec une personne externe en
commun), sinon proposé au tableau de bord ; jamais pour un appel.
"""
from datetime import datetime, timedelta
from unittest.mock import patch

from odoo import fields
from odoo.exceptions import UserError
from odoo.tests import tagged
from odoo.tests.common import TransactionCase, new_test_user


@tagged('post_install', '-at_install')
class TestRattachement(TransactionCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.user = new_test_user(
            cls.env, login='ratt_essai', name='Organisatrice essai', tz='America/Toronto',
            groups='base.group_user,bf_meeting.group_meeting_manager',
        )
        cls.collegue = new_test_user(
            cls.env, login='coll_essai', name='Collegue essai', groups='base.group_user')
        org = cls.env['res.partner'].create({'name': 'Client SA essai', 'is_company': True})
        cls.client = cls.env['res.partner'].create({'name': 'Cliente essai', 'parent_id': org.id})
        cls.client2 = cls.env['res.partner'].create({'name': 'Autre essai', 'parent_id': org.id})
        cls.etranger = cls.env['res.partner'].create({'name': 'Etranger essai'})
        cls.project = cls.env['project.project'].create({'name': 'Projet ratt essai'})
        cls.project.message_subscribe(partner_ids=cls.user.partner_id.ids)
        # 15 h à Montréal, un jour fixe dans le passé.
        cls.quand = datetime(2026, 11, 10, 20, 0, 0)
        # Compte système, comme les autres essais : créer en tant que
        # l'organisatrice fait insérer deux fois le même abonné (défaut connu,
        # hors de ce module).
        cls.Record = cls.env['meeting.record']

    def _event(self, start, partners, name='Rencontre ratt essai', **extra):
        vals = {
            'name': name, 'start': start, 'stop': start + timedelta(hours=1),
            'user_id': self.user.id,
            'partner_ids': [(6, 0, (self.user.partner_id | partners).ids)],
        }
        vals.update(extra)
        return self.env['calendar.event'].create(vals)

    def _record(self, date, partners, name='Compte rendu ratt essai', **extra):
        vals = {
            'name': name, 'date': date, 'project_id': self.project.id,
            'organizer_id': self.user.id, 'meeting_type': 'video',
            'attendance_ids': [(0, 0, {'partner_id': p.id}) for p in partners],
        }
        vals.update(extra)
        return self.Record.create(vals)

    # ------------------------------------------------------- automatique

    def test_un_candidat_sur_est_rattache_a_la_creation(self):
        event = self._event(self.quand, self.client)
        record = self._record(self.quand + timedelta(minutes=3), self.user.partner_id | self.client)
        self.assertEqual(record.calendar_event_id, event)
        note = record.message_ids.filtered(lambda m: 'Rattaché à la rencontre' in (m.body or ''))
        self.assertEqual(len(note), 1)
        self.assertEqual(note.subtype_id, self.env.ref('mail.mt_note'), "une note interne, aucun courriel")

    def test_la_meme_organisation_suffit(self):
        event = self._event(self.quand, self.client2)
        record = self._record(self.quand, self.client)
        self.assertEqual(record.calendar_event_id, event)

    def test_heure_de_remplissage_le_jour_utc_compte(self):
        # Le processeur date à 00:00 UTC pile : 19 h la VEILLE à Montréal.
        event = self._event(datetime(2026, 11, 10, 18, 0), self.client)
        record = self._record(datetime(2026, 11, 10, 0, 0, 0), self.client)
        self.assertEqual(record.calendar_event_id, event)

    def test_deux_candidats_surs_rien_n_est_pose(self):
        self._event(self.quand, self.client)
        self._event(self.quand + timedelta(hours=2), self.client, name='Autre essai')
        record = self._record(self.quand, self.client)
        self.assertFalse(record.calendar_event_id)
        cands = record._bf_event_candidates()
        self.assertEqual(len(cands), 2)
        self.assertTrue(all(c['sure'] for c in cands))
        self.assertEqual(cands[0]['minutes'], 0, "le plus proche d'abord")

    def test_un_autre_jour_n_est_pas_candidat(self):
        self._event(self.quand + timedelta(days=1), self.client)
        record = self._record(self.quand, self.client)
        self.assertFalse(record.calendar_event_id)
        self.assertFalse(record._bf_event_candidates())

    def test_un_appel_n_a_jamais_de_rencontre(self):
        self._event(self.quand, self.client)
        record = self._record(self.quand, self.client, name='Appel - Cliente essai')
        self.assertFalse(record.calendar_event_id)
        self.assertFalse(record._bf_event_candidates())
        tel = self._record(self.quand, self.client, name='Suivi essai', meeting_type='phone')
        self.assertFalse(tel._bf_event_candidates())

    def test_une_rencontre_qui_a_deja_son_cr_n_est_pas_candidate(self):
        event = self._event(self.quand, self.client)
        premier = self._record(self.quand, self.client)
        self.assertEqual(premier.calendar_event_id, event)
        second = self._record(self.quand, self.client, name='Doublon essai')
        self.assertFalse(second.calendar_event_id)
        self.assertFalse(second._bf_event_candidates())

    def test_rencontre_annulee_ignoree(self):
        event = self._event(self.quand, self.client)
        if 'bf_event_status' not in event._fields:
            self.skipTest("bf_calendar_invite absent")
        event.bf_event_status = 'cancelled'
        record = self._record(self.quand, self.client)
        self.assertFalse(record.calendar_event_id)

    # ---------------------------------------------------------- probable

    def test_seul_l_organisateur_en_commun_et_loin_pas_candidat(self):
        self._event(self.quand + timedelta(hours=3), self.etranger)
        record = self._record(self.quand, self.user.partner_id | self.client)
        self.assertFalse(record._bf_event_candidates())

    def test_a_quinze_minutes_pres_probable_mais_pas_pose(self):
        event = self._event(self.quand + timedelta(minutes=10), self.etranger)
        record = self._record(self.quand, self.client)
        self.assertFalse(record.calendar_event_id)
        cands = record._bf_event_candidates()
        self.assertEqual([c['event'] for c in cands], [event])
        self.assertFalse(cands[0]['sure'])

    def test_entre_internes_jamais_automatique(self):
        # Un appel Talk improvisé et le point d'équipe du même jour ont les
        # mêmes deux collègues : proposé, jamais posé.
        collegue = self.collegue.partner_id
        event = self._event(self.quand + timedelta(hours=4), collegue, name='Interne essai')
        record = self._record(self.quand, self.user.partner_id | collegue)
        self.assertFalse(record.calendar_event_id)
        cands = record._bf_event_candidates()
        self.assertEqual([c['event'] for c in cands], [event])
        self.assertFalse(cands[0]['sure'])

    # ----------------------------------------------- ce que le lien emporte

    def test_le_lien_emporte_presences_organisateur_et_odj(self):
        event = self._event(self.quand, self.client)
        agenda = self.env['meeting.agenda'].create({
            'name': 'OdJ ratt essai', 'date': event.start,
            'calendar_event_id': event.id, 'project_id': self.project.id,
        })
        record = self.Record.with_context(bf_meeting_no_auto_link=True).create({
            'name': 'Sans personne essai', 'date': self.quand,
            'project_id': self.project.id, 'meeting_type': 'video',
        })
        self.assertFalse(record.attendance_ids)
        self.env['calendar.attendee'].search([
            ('event_id', '=', event.id), ('partner_id', '=', self.client.id)]).do_accept()
        record.with_user(self.user).action_bf_link_event(event.id)
        self.assertEqual(record.calendar_event_id, event)
        self.assertEqual(record.organizer_id, self.user)
        self.assertEqual(record.attendance_ids.partner_id, self.client | self.user.partner_id,
                         "ceux qui ont accepté, et l'organisatrice ; pas les sans réponse")
        self.assertEqual(agenda.meeting_record_id, record)
        self.assertEqual(agenda.state, 'done')

    def test_les_presences_arrivees_apres_rattachent(self):
        event = self._event(self.quand, self.client)
        record = self._record(self.quand, self.env['res.partner'])
        self.assertFalse(record.calendar_event_id)
        self.env['meeting.attendance'].create({'meeting_id': record.id, 'partner_id': self.client.id})
        self.assertEqual(record.calendar_event_id, event)

    def test_un_echec_ne_bloque_pas_la_creation(self):
        self._event(self.quand, self.client)
        Record = type(self.env['meeting.record'])
        with patch.object(Record, '_bf_link_event', side_effect=RuntimeError("panne simulée")):
            record = self._record(self.quand, self.client)
        self.assertTrue(record.exists())
        self.assertFalse(record.calendar_event_id)

    def test_le_rattrapage_quotidien(self):
        event = self._event(fields.Datetime.now() - timedelta(days=3), self.client)
        record = self.Record.with_context(bf_meeting_no_auto_link=True).create({
            'name': 'Rattrapage essai', 'date': event.start, 'project_id': self.project.id,
            'organizer_id': self.user.id, 'meeting_type': 'video',
            'attendance_ids': [(0, 0, {'partner_id': self.client.id})],
        })
        self.assertFalse(record.calendar_event_id)
        self.env['meeting.record']._cron_bf_link_events()
        self.assertEqual(record.calendar_event_id, event)

    # ---------------------------------------------------- tableau de bord

    @staticmethod
    def _avant_hier():
        # 15 h UTC = 10 h à Montréal : +3 h reste le même jour civil, quelle
        # que soit l'heure où l'essai tourne.
        return (fields.Datetime.now() - timedelta(days=2)).replace(
            hour=15, minute=0, second=0, microsecond=0)

    def test_le_tableau_propose_de_rattacher_au_lieu_de_creer(self):
        jour = self._avant_hier()
        event = self._event(jour, self.client, name='Tableau ratt essai')
        self._event(jour + timedelta(hours=3), self.client, name='Tableau ratt bis essai')
        record = self._record(jour, self.client, name='CR orphelin essai')
        self.assertFalse(record.calendar_event_id, "deux candidats sûrs : rien de posé")
        self.env.flush_all()
        dash = self.env['meeting.dashboard'].with_user(self.user)
        data = dash.get_dashboard_data(400)
        card = next(c for c in data['columns']['write'] if c['event_id'] == event.id)
        self.assertEqual(card['next_action'], 'link_record')
        self.assertEqual(card['link_record_id'], record.id)
        with self.assertRaises(UserError):
            dash.run_card_action('create_record', event.id, False, False)
        dash.run_card_action('link_record', event.id, False, record.id)
        self.assertEqual(record.calendar_event_id, event)

    def test_creer_un_nouveau_cr_passe_outre(self):
        jour = self._avant_hier()
        event = self._event(jour, self.client, name='Nouveau ratt essai')
        self._event(jour + timedelta(hours=3), self.client, name='Nouveau ratt bis essai')
        self._record(jour, self.client, name='CR orphelin 2 essai')
        dash = self.env['meeting.dashboard'].with_user(self.user)
        action = dash.run_card_action('create_record_new', event.id, False, False)
        self.assertEqual(self.env['meeting.record'].browse(action['res_id']).calendar_event_id, event)

    # ----------------------------------------------- cas limites

    def test_l_automate_ne_pose_ni_presences_ni_projet(self):
        event = self._event(self.quand, self.client)
        agenda_project = self.env['project.project'].create({'name': 'Autre projet essai'})
        self.env['meeting.agenda'].create({
            'name': 'OdJ auto essai', 'date': event.start,
            'calendar_event_id': event.id, 'project_id': agenda_project.id,
        })
        record = self._record(self.quand, self.client)
        self.assertEqual(record.calendar_event_id, event)
        self.assertEqual(record.project_id, self.project, "le projet ne bouge pas")
        self.assertEqual(record.attendance_ids.partner_id, self.client, "aucune présence ajoutée")

    def test_une_copie_venue_d_ailleurs_ne_prend_pas_la_rencontre(self):
        # Échange par courriel ou miroir de fédération : la copie du CR d'un pair.
        self._event(self.quand, self.client)
        record = self._record(self.quand, self.client, exchange_source_ref='pair-essai:42')
        self.assertFalse(record.calendar_event_id)
        self.assertFalse(record._bf_event_candidates())

    def test_la_note_n_echappe_pas_deux_fois(self):
        # Chemin manuel : le nom de l'usager passait par escape() puis par
        # Markup %, et « D'Essai » sortait « D&amp;#39;Essai ».
        anne = new_test_user(self.env, login='damours_essai', name="Anne D'Essai",
                             groups='base.group_user,bf_meeting.group_meeting_manager')
        self.project.message_subscribe(partner_ids=anne.partner_id.ids)
        event = self._event(self.quand, self.client, name="Rencontre d'été essai")
        self._event(self.quand + timedelta(hours=2), self.client, name='Seconde essai')
        record = self._record(self.quand, self.client)
        self.assertFalse(record.calendar_event_id, "deux candidats sûrs : à la main")
        record.with_user(anne).action_bf_link_event(event.id)
        note = record.message_ids.filtered(lambda m: 'Rattaché' in (m.body or ''))
        body = str(note.body)
        self.assertIn("Anne D'Essai", body)
        self.assertIn("Rencontre d'été", body)
        self.assertNotIn("&amp;", body)

    def test_une_rencontre_a_venir_dont_l_odj_est_parti_n_est_pas_a_rediger(self):
        start = (fields.Datetime.now() + timedelta(days=5)).replace(microsecond=0)
        event = self._event(start, self.client, name='A venir OdJ parti essai')
        agenda = self.env['meeting.agenda'].create({
            'name': 'OdJ parti essai', 'date': start,
            'calendar_event_id': event.id, 'project_id': self.project.id,
        })
        agenda.write({'state': 'confirmed', 'email_sent_date': fields.Datetime.now()})
        self.env.flush_all()
        line = self.env['meeting.dashboard.line'].search([('event_id', '=', event.id)])
        self.assertTrue(line.is_waiting_for_meeting, "le cas doit se monter, sinon l'essai ne mesure rien")
        data = self.env['meeting.dashboard'].with_user(self.user).get_dashboard_data(400)
        ids = [c['event_id'] for col in data['columns'].values() for c in col]
        self.assertNotIn(event.id, ids)

    def test_rencontre_privee_d_un_autre_jamais_proposee(self):
        autre = new_test_user(self.env, login='prive_essai', name='Autre usager essai',
                              groups='base.group_user')
        prive = self.env['calendar.event'].create({
            'name': 'Rendez-vous privé essai', 'start': self.quand + timedelta(minutes=5),
            'stop': self.quand + timedelta(hours=1), 'user_id': autre.id, 'privacy': 'private',
            'partner_ids': [(6, 0, autre.partner_id.ids)],
        })
        record = self._record(self.quand, self.client)
        self.assertIn(prive, [c['event'] for c in record._bf_event_candidates()],
                      "la recherche sudo le voit (à 15 minutes près)")
        dash = self.env['meeting.dashboard'].with_user(self.user)
        card = dash._attach_link_choices({'record_id': record.id, 'event_id': False})
        self.assertNotIn(prive.id, [c['id'] for c in card['link_choices']])
        self.assertNotIn('Rendez-vous privé', str(card))
        with self.assertRaises(UserError):
            dash.run_card_action('link_event', prive.id, False, record.id)

    def test_on_ne_rattache_qu_une_paire_proposee(self):
        loin = self._event(self.quand + timedelta(days=3), self.etranger, name='Ailleurs essai')
        record = self._record(self.quand, self.client)
        with self.assertRaises(UserError):
            self.env['meeting.dashboard'].with_user(self.user).run_card_action(
                'link_event', loin.id, False, record.id)
        self.assertFalse(record.calendar_event_id)

    def test_prive_par_defaut_d_un_autre_jamais_propose(self):
        autre = new_test_user(self.env, login='defaut_prive_essai', name='Défaut privé essai',
                              groups='base.group_user')
        if 'calendar_default_privacy' not in autre._fields:
            self.skipTest("pas de confidentialité par défaut sur cette version")
        autre.with_user(autre).calendar_default_privacy = 'private'
        ev = self.env['calendar.event'].create({
            'name': 'Sans confidentialité propre essai', 'start': self.quand + timedelta(minutes=5),
            'stop': self.quand + timedelta(hours=1), 'user_id': autre.id, 'privacy': False,
            'partner_ids': [(6, 0, autre.partner_id.ids)],
        })
        record = self._record(self.quand, self.client)
        self.assertIn(ev, [c['event'] for c in record._bf_event_candidates()])
        card = self.env['meeting.dashboard'].with_user(self.user)._attach_link_choices(
            {'record_id': record.id, 'event_id': False})
        self.assertNotIn(ev.id, [c['id'] for c in card['link_choices']])
