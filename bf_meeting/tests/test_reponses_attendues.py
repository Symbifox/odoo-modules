"""Réponses attendues des invités obligatoires."""
from datetime import timedelta
from unittest.mock import patch

from odoo import fields
from odoo.exceptions import UserError
from odoo.tests import tagged
from odoo.tests.common import TransactionCase, new_test_user


@tagged('post_install', '-at_install')
class TestReponsesAttendues(TransactionCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.orga = new_test_user(
            cls.env, login='rsvp_orga_essai', name='Organisatrice RSVP',
            email='orga.rsvp@essai.test',
            groups='base.group_user,bf_meeting.group_meeting_manager')
        cls.collegue = new_test_user(
            cls.env, login='rsvp_coll_essai', name='Collegue RSVP',
            email='coll.rsvp@essai.test', groups='base.group_user')
        cls.externe = cls.env['res.partner'].create({'name': 'Externe RSVP', 'email': 'ext.rsvp@essai.test'})
        cls.externe2 = cls.env['res.partner'].create({'name': 'Externe2 RSVP', 'email': 'ext2.rsvp@essai.test'})

    def _event(self, days=1, partners=None, **extra):
        start = (fields.Datetime.now() + timedelta(days=days)).replace(microsecond=0)
        partners = partners if partners is not None else self.externe | self.collegue.partner_id
        vals = {
            'name': 'Rencontre RSVP essai', 'start': start, 'stop': start + timedelta(hours=1),
            'user_id': self.orga.id,
            'partner_ids': [(6, 0, (self.orga.partner_id | partners).ids)],
        }
        vals.update(extra)
        return self.env['calendar.event'].with_context(no_mail_to_attendees=True).create(vals)

    def _att(self, event, partner):
        return event.attendee_ids.filtered(lambda a: a.partner_id == partner)

    def _signal(self, event, user=None):
        event.invalidate_recordset(['bf_rsvp_signal', 'bf_rsvp_detail'])
        ev = event.with_user(user or self.orga)
        return ev.bf_rsvp_signal, ev.bf_rsvp_detail

    # ---------------------------------------------------------------- rôle

    def test_obligatoire_par_defaut(self):
        event = self._event()
        self.assertEqual(set(event.attendee_ids.mapped('bf_role')), {'req'})

    def test_le_ics_porte_le_role(self):
        event = self._event()
        self._att(event, self.externe).bf_role = 'info'
        self._att(event, self.collegue.partner_id).bf_role = 'opt'
        ics = event._get_ics_file()[event.id].decode().replace('\r\n ', '')
        lignes = {ln.split(':')[-1].lower(): ln for ln in ics.splitlines() if ln.startswith('ATTENDEE')}
        self.assertIn('ROLE=NON-PARTICIPANT', lignes['ext.rsvp@essai.test'])
        self.assertIn('ROLE=OPT-PARTICIPANT', lignes[self.collegue.email.lower()])
        self.assertIn('ROLE=REQ-PARTICIPANT', lignes[self.orga.email.lower()])

    # -------------------------------------------------------------- signal

    def test_refus_en_rouge_pour_l_organisatrice_seulement(self):
        event = self._event(days=10)
        self._att(event, self.externe).do_decline()
        signal, detail = self._signal(event)
        self.assertEqual(signal, 'declined')
        self.assertIn('Externe RSVP', detail)
        self.assertFalse(self._signal(event, self.collegue)[0], "un invité ne voit rien")

    def test_sans_reponse_seulement_dans_la_fenetre(self):
        loin = self._event(days=10)
        self.assertFalse(self._signal(loin)[0])
        proche = self._event(days=1)
        self.assertEqual(self._signal(proche)[0], 'pending')
        self.orga.bf_rsvp_window_days = 0
        self.assertFalse(self._signal(proche)[0])

    def test_facultatif_et_information_ne_comptent_pas(self):
        event = self._event(days=1, partners=self.externe)
        self._att(event, self.externe).bf_role = 'opt'
        self.assertFalse(self._signal(event)[0])
        self._att(event, self.externe).bf_role = 'info'
        self._att(event, self.externe).do_decline()
        self.assertFalse(self._signal(event)[0])

    def test_le_refus_passe_devant(self):
        event = self._event(days=1)
        self._att(event, self.externe).do_tentative()
        self.assertEqual(self._signal(event)[0], 'pending', "le collègue n'a pas répondu")
        self._att(event, self.collegue.partner_id).do_decline()
        self.assertEqual(self._signal(event)[0], 'declined')

    def test_externes_seulement(self):
        event = self._event(days=1)
        self._att(event, self.externe).do_accept()
        self.assertEqual(self._signal(event)[0], 'pending')
        self.orga.bf_rsvp_external_only = True
        self.assertFalse(self._signal(event)[0])

    def test_preferences_eteintes(self):
        event = self._event(days=1)
        self.orga.bf_rsvp_show_calendar = False
        self.assertFalse(self._signal(event)[0])
        self.orga.write({'bf_rsvp_show_calendar': True, 'bf_rsvp_signal_pending': False})
        self.assertFalse(self._signal(event)[0])

    def test_passee_annulee_ou_recue_rien(self):
        passee = self._event(days=-1)
        self.assertFalse(self._signal(passee)[0])
        if 'x_imip_organizer' in passee._fields:
            recue = self._event(days=1, x_imip_organizer='mailto:autre@ailleurs.test')
            self.assertFalse(self._signal(recue)[0], "pas notre rencontre : pas nos invités")
        if 'bf_event_status' in passee._fields:
            annulee = self._event(days=1)
            annulee.bf_event_status = 'cancelled'
            self.assertFalse(self._signal(annulee)[0])

    def test_l_usager_lit_et_ecrit_ses_preferences(self):
        self.orga.with_user(self.orga).write({'bf_rsvp_window_days': 5, 'bf_rsvp_external_only': True})
        self.assertEqual(self.orga.bf_rsvp_window_days, 5)

    # ------------------------------------------- tableau, relance, résumé

    def test_tableau_et_relance(self):
        event = self._event(days=1, partners=self.externe | self.externe2)
        self._att(event, self.externe2).bf_role = 'opt'
        dash = self.env['meeting.dashboard'].with_user(self.orga)
        rows = [r for r in dash.get_dashboard_data()['rsvp'] if r['event_id'] == event.id]
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]['signal'], 'pending')
        self.assertTrue(rows[0]['can_relance'])

        # L'envoi forcé efface le mail.mail aussitôt parti : on lit qui reçoit
        # l'invitation, au point où on la demande.
        Attendee = type(self.env['calendar.attendee'])
        with patch.object(Attendee, '_send_invitation_emails', autospec=True) as envoi:
            dash.run_card_action('rsvp_relance', event.id, False, False)
        self.assertEqual(envoi.call_count, 1)
        destinataires = envoi.call_args.args[0].partner_id
        self.assertEqual(destinataires, self.externe, "l'obligatoire sans réponse seul ; facultatif pas relancé")
        self.assertTrue(self._att(event, self.externe).bf_rsvp_relance_date)
        with patch.object(Attendee, '_send_invitation_emails', autospec=True) as envoi2, \
                self.assertRaises(UserError):
            dash.run_card_action('rsvp_relance', event.id, False, False)
        self.assertFalse(envoi2.called, "pas deux fois dans la journée")
        rows = [r for r in dash.get_dashboard_data()['rsvp'] if r['event_id'] == event.id]
        self.assertFalse(rows[0]['can_relance'])

    def test_un_autre_ne_relance_pas(self):
        event = self._event(days=1)
        with self.assertRaises(UserError):
            event.with_user(self.collegue).action_bf_rsvp_relancer()

    def test_tableau_sans_la_preference(self):
        self._event(days=1)
        self.orga.bf_rsvp_show_dashboard = False
        self.assertEqual(self.env['meeting.dashboard'].with_user(self.orga).get_dashboard_data()['rsvp'], [])

    def test_resume_du_matin(self):
        event = self._event(days=1)
        buckets = self.env['meeting.dashboard']._get_digest_buckets(user_ids=[self.orga.id])
        rows = buckets[self.orga.id]['rsvp']
        self.assertEqual([r['event_id'] for r in rows], [event.id])
        self.assertIn('Externe RSVP', rows[0]['partner_name'])
        self.orga.bf_rsvp_show_digest = False
        buckets = self.env['meeting.dashboard']._get_digest_buckets(user_ids=[self.orga.id])
        self.assertFalse(buckets.get(self.orga.id, {}).get('rsvp'))

    def test_le_resume_affiche_la_ligne(self):
        Digest = self.env.get('daily.digest.config')
        if Digest is None:
            self.skipTest("daily_todo_digest absent")
        self.assertTrue(hasattr(Digest, '_render_meetings_section'))
        self._event(days=1)
        rows = self.env['meeting.dashboard']._get_digest_buckets(user_ids=[self.orga.id])[self.orga.id]['rsvp']
        html = Digest._render_meetings_section([], [], self.orga, rsvp_rows=rows)
        self.assertIn('Rencontre RSVP essai', html)
        self.assertIn('Externe RSVP', html)

    # ----------------------------------------------- cas limites

    def test_un_invite_ne_change_pas_les_roles(self):
        event = self._event(days=1)
        mien = self._att(event, self.collegue.partner_id)
        with self.assertRaises(UserError):
            mien.with_user(self.collegue).write({'bf_role': 'info'})
        self.assertEqual(mien.bf_role, 'req')
        self._att(event, self.externe).with_user(self.orga).write({'bf_role': 'opt'})
        self.assertEqual(self._att(event, self.externe).bf_role, 'opt')

    def test_pas_de_relance_d_une_rencontre_commencee(self):
        event = self._event(days=-0.01)
        Attendee = type(self.env['calendar.attendee'])
        with patch.object(Attendee, '_send_invitation_emails', autospec=True) as envoi, \
                self.assertRaises(UserError):
            event.with_user(self.orga).action_bf_rsvp_relancer()
        self.assertFalse(envoi.called)

    def test_sans_adresse_pas_relance_ni_marque(self):
        sans = self.env['res.partner'].create({'name': 'Sans adresse RSVP'})
        event = self._event(days=1, partners=sans | self.externe)
        Attendee = type(self.env['calendar.attendee'])
        with patch.object(Attendee, '_send_invitation_emails', autospec=True) as envoi:
            event.with_user(self.orga).action_bf_rsvp_relancer()
        self.assertEqual(envoi.call_args.args[0].partner_id, self.externe)
        self.assertFalse(self._att(event, sans).bf_rsvp_relance_date)
        self.assertTrue(self._att(event, self.externe).bf_rsvp_relance_date)

    def test_courriels_bloques_pas_de_relance(self):
        event = self._event(days=1)
        self.env['ir.config_parameter'].sudo().set_param('calendar.block_mail', '1')
        with self.assertRaises(UserError):
            event.with_user(self.orga).action_bf_rsvp_relancer()
        self.assertFalse(self._att(event, self.externe).bf_rsvp_relance_date)

    def test_une_fenetre_demesuree_ne_casse_rien(self):
        event = self._event(days=30)
        self.orga.bf_rsvp_window_days = 10 ** 7
        self.assertEqual(self._signal(event)[0], 'pending', "bornée à 60 jours, sans déborder")
        loin = self._event(days=90)
        self.assertFalse(self._signal(loin)[0])
