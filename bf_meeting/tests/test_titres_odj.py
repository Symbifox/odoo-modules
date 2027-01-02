"""Retours d'usage sur la 18.0.3.83.0.

- Un OdJ envoyé encore brouillon restait « Réviser l'OdJ » au tableau :
  envoyé vaut révisé.
- « Créer l'OdJ » du tableau plantait le client (`action.views.map`) : toute
  action rendue par le tableau porte ses vues.
- Titre d'OdJ : « OdJ - <rencontre> - AAAA-MM-JJ » en français, « Agenda - … »
  en anglais ; le préfixe suit la langue tant que l'OdJ n'est pas envoyé.
"""
from datetime import timedelta

from odoo import fields
from odoo.tests import Form, tagged
from odoo.tests.common import TransactionCase, new_test_user


@tagged('post_install', '-at_install')
class TestTitresOdj(TransactionCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.user = new_test_user(
            cls.env, login='titres_essai', name='Titres essai',
            groups='base.group_user,bf_meeting.group_meeting_manager',
        )
        cls.user.bf_meeting_dashboard_lookahead_days = 14
        # Une base neuve n'a que l'anglais des États-Unis : les deux langues des clients d'essai.
        for code in ('fr_CA', 'en_CA'):
            cls.env['res.lang']._activate_lang(code)
        cls.client_fr = cls.env['res.partner'].create({'name': 'Client FR essai', 'lang': 'fr_CA'})
        cls.client_en = cls.env['res.partner'].create({'name': 'Client EN essai', 'lang': 'en_CA'})
        cls.project = cls.env['project.project'].create({'name': 'Projet titres essai'})
        cls.project.message_subscribe(partner_ids=cls.user.partner_id.ids)
        cls.Dash = cls.env['meeting.dashboard'].with_user(cls.user)
        cls.now = fields.Datetime.now().replace(microsecond=0)

    def _event(self, name, days=3, partner=None):
        start = self.now + timedelta(days=days)
        return self.env['calendar.event'].create({
            'name': name, 'start': start, 'stop': start + timedelta(hours=1),
            'user_id': self.user.id,
            'partner_ids': [(6, 0, [self.user.partner_id.id, (partner or self.client_fr).id])],
        })

    def _agenda(self, event, lang, **extra):
        vals = {
            'date': event.start, 'calendar_event_id': event.id,
            'project_id': self.project.id, 'lang': lang, 'lang_manual': True,
        }
        vals.update(extra)
        return self.env['meeting.agenda'].create(vals)

    def _jour(self, agenda):
        return agenda._bf_local_day(agenda.date)

    # ------------------------------------------------------- tableau

    def test_odj_envoye_encore_brouillon_ne_reste_pas_a_reviser(self):
        event = self._event('Kappa essai')
        self._agenda(event, 'en_CA', state='draft', email_sent_date=self.now)
        self.env.flush_all()
        data = self.Dash.get_dashboard_data(400)
        cartes = [c for col in data['columns'].values() for c in col if c['event_id'] == event.id]
        self.assertFalse(cartes, "OdJ envoyé, rencontre à venir : rien à faire")

    def test_odj_brouillon_non_envoye_reste_a_reviser(self):
        event = self._event('Brouillon essai')
        self._agenda(event, 'fr_CA', state='draft')
        self.env.flush_all()
        data = self.Dash.get_dashboard_data(400)
        carte = [c for c in data['columns']['prepare'] if c['event_id'] == event.id]
        self.assertEqual(len(carte), 1)
        self.assertEqual(carte[0]['current_step'], 2)

    def test_creer_l_odj_du_tableau_rend_ses_vues(self):
        event = self._event('Action vues essai')
        action = self.Dash.run_card_action('create_agenda', event.id, False, False)
        self.assertEqual(action['views'], [[False, 'form']])

    def test_toute_fenetre_rendue_par_le_tableau_a_ses_vues(self):
        event = self._event('Toutes vues essai')
        agenda = self._agenda(event, 'fr_CA')
        for key in ('create_agenda', 'open_agenda', 'open_record'):
            action = self.Dash.run_card_action(key, event.id, agenda.id, False)
            self.assertTrue(action.get('views'), key)

    def test_formulaire_ouvert_par_creer_l_odj_prend_le_titre_anglais(self):
        event = self._event('Board call essai', partner=self.client_en)
        action = event.with_user(self.user).action_create_meeting_agenda()
        # Enregistré en système : la fédération exige le rôle de gestionnaire de
        # projet ; c'est le titre que l'essai tient, pas les droits.
        form = Form(self.env['meeting.agenda'].with_context(**action['context']))
        form.project_id = self.project
        agenda = form.save()
        self.assertEqual(agenda.lang, 'en_CA')
        self.assertEqual(agenda.name, f"Agenda - Board call essai - {self._jour(agenda)}")

    # ------------------------------------------------------- titres

    def test_titre_francais(self):
        agenda = self._agenda(self._event('Statutaire essai'), 'fr_CA')
        self.assertEqual(agenda.name, f"OdJ - Statutaire essai - {self._jour(agenda)}")

    def test_titre_anglais(self):
        agenda = self._agenda(self._event('Revival essai'), 'en_CA')
        self.assertEqual(agenda.name, f"Agenda - Revival essai - {self._jour(agenda)}")

    def test_sans_rencontre_le_projet_fait_le_sujet(self):
        agenda = self.env['meeting.agenda'].create({
            'date': self.now, 'project_id': self.project.id,
            'lang': 'fr_CA', 'lang_manual': True,
        })
        self.assertEqual(agenda.name, f"OdJ - Projet titres essai - {self._jour(agenda)}")

    def test_le_prefixe_suit_la_langue_le_reste_non(self):
        agenda = self._agenda(self._event('Suivi essai'), 'fr_CA')
        agenda.name = 'OdJ - Mon titre à moi - 2027-01-04'
        agenda.lang = 'en_CA'
        self.assertEqual(agenda.name, 'Agenda - Mon titre à moi - 2027-01-04')
        agenda.lang = 'fr_CA'
        self.assertEqual(agenda.name, 'OdJ - Mon titre à moi - 2027-01-04')

    def test_ancienne_forme_suit_aussi(self):
        agenda = self._agenda(self._event('Ancienne essai'), 'fr_CA')
        agenda.name = 'Projet essai - Finances — OdJ — 2026-12-29'
        agenda.lang = 'en_CA'
        self.assertEqual(agenda.name, 'Projet essai - Finances — Agenda — 2026-12-29')

    def test_titre_sans_prefixe_reste_tel_quel(self):
        agenda = self._agenda(self._event('Libre essai'), 'fr_CA')
        agenda.name = 'Rencontre exploratoire - Alex x Exemple inc.'
        agenda.lang = 'en_CA'
        self.assertEqual(agenda.name, 'Rencontre exploratoire - Alex x Exemple inc.')

    def test_un_mot_qui_contient_odj_n_est_pas_touche(self):
        agenda = self._agenda(self._event('Mot essai'), 'fr_CA')
        agenda.name = 'OdJs - revue'
        agenda.lang = 'en_CA'
        self.assertEqual(agenda.name, 'OdJs - revue')

    def test_odj_envoye_garde_son_titre(self):
        agenda = self._agenda(self._event('Envoyé essai'), 'fr_CA')
        titre = agenda.name
        agenda.write({'email_sent_date': self.now})
        agenda.write({'lang': 'en_CA'})
        self.assertEqual(agenda.name, titre)

    # ------------------------------------------------------- fuseau

    def test_la_date_du_titre_est_celle_du_lieu_pas_de_l_usager(self):
        self.env.company.partner_id.tz = 'America/Toronto'
        loin = new_test_user(
            self.env, login='auckland_essai', name='Auckland essai', tz='Pacific/Auckland',
            groups='base.group_user,bf_meeting.group_meeting_manager',
        )
        # 19 h UTC le 5 = 14 h à Montréal le 5 = 8 h à Auckland le 6.
        start = fields.Datetime.to_datetime('2027-01-05 19:00:00')
        event = self.env['calendar.event'].create({
            'name': 'Voute essai', 'start': start, 'stop': start + timedelta(hours=1),
            'user_id': loin.id,
        })
        agenda = self.env['meeting.agenda'].with_user(loin).with_context(tz='Pacific/Auckland').sudo().create({
            'date': start, 'calendar_event_id': event.id, 'project_id': self.project.id,
            'lang': 'fr_CA', 'lang_manual': True,
        })
        self.assertEqual(agenda.name, 'OdJ - Voute essai - 2027-01-05')

    def test_reporter_l_odj_suit_la_date_du_lieu(self):
        self.env.company.partner_id.tz = 'America/Toronto'
        start = fields.Datetime.to_datetime('2027-01-05 19:00:00')
        agenda = self._agenda(self._event('Report essai'), 'fr_CA')
        agenda.write({'date': start, 'name': 'OdJ - Report essai - 2027-01-05'})
        renomme = agenda.with_context(tz='Pacific/Auckland')._bf_name_with_date(start + timedelta(days=1))
        self.assertEqual(renomme, 'OdJ - Report essai - 2027-01-06')
