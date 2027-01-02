"""Créer après coup la rencontre d'un compte rendu.

Le cas d'origine rejoué : un appel tenu le soir, un OdJ daté provisoirement de
la veille et déjà lié au compte rendu, aucune rencontre au calendrier. Rien ne
doit partir chez les invités : on COMPTE les courriels, et un témoin montre que
le compteur voit bien une invitation quand il y en a une.
"""
from datetime import datetime, timedelta

from odoo.addons.mail.tests.common import MockEmail
from odoo.exceptions import AccessError, UserError
from odoo.tests import tagged
from odoo.tests.common import TransactionCase, new_test_user


@tagged('post_install', '-at_install')
class TestCreerRencontre(TransactionCase, MockEmail):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.user = new_test_user(
            cls.env, login='orga_essai', name='Organisatrice essai', tz='Pacific/Auckland',
            email='orgaessai@example.com',
            groups='base.group_user,bf_meeting.group_meeting_manager',
        )
        cls.agence = cls.env['res.partner'].create({
            'name': 'Agence essai', 'is_company': True, 'email': 'agenceessai@example.com'})
        cls.collegue = new_test_user(
            cls.env, login='coll_essai', name='Collegue essai',
            groups='base.group_user,bf_meeting.group_meeting_user')
        cls.etranger = new_test_user(
            cls.env, login='etr_essai', name='Etranger essai',
            groups='base.group_user,bf_meeting.group_meeting_user')
        cls.absent = cls.env['res.partner'].create({
            'name': 'Absent essai', 'email': 'absentessai@example.com'})
        cls.project = cls.env['project.project'].create({'name': 'Finances essai'})
        cls.project.message_subscribe(partner_ids=cls.collegue.partner_id.ids)
        cls.autre_projet = cls.env['project.project'].create({'name': 'Autre essai'})
        # 19 h 09 à Toronto le 10 novembre = 00:09:46 UTC le 11 (13 h 09 le 11 à Auckland).
        cls.quand = datetime(2026, 11, 11, 0, 9, 46)
        # Le fuseau de la société, pas celui de l'organisatrice (Auckland) :
        # c'est l'heure de Montréal qui se lit dans les notes et les titres.
        cls.env.company.partner_id.tz = 'America/Toronto'
        cls.Record = cls.env['meeting.record']
        cls.Agenda = cls.env['meeting.agenda']
        cls.Wizard = cls.env['meeting.record.event.wizard']

    def _record(self, **extra):
        vals = {
            'name': 'Appel — Agence essai : transfert — 2026-11-10',
            'room_name': 'Appel — Agence essai : transfert',
            'date': self.quand, 'duration_minutes': 34,
            'project_id': self.project.id, 'organizer_id': self.user.id,
            'meeting_type': 'phone', 'location': 'Téléphone — 1 800 555-0199',
            'attendance_ids': [
                (0, 0, {'partner_id': self.agence.id, 'status': 'present'}),
                (0, 0, {'partner_id': self.user.partner_id.id, 'status': 'present'}),
                (0, 0, {'partner_id': self.absent.id, 'status': 'absent'}),
            ],
        }
        vals.update(extra)
        return self.Record.create(vals)

    def _agenda(self, date=None, **extra):
        vals = {
            'name': 'Finances essai — OdJ — 2026-11-09',
            'project_id': self.project.id, 'organizer_id': self.user.id,
            'date': date or datetime(2026, 11, 9, 20, 0), 'duration_planned': 20,
        }
        vals.update(extra)
        return self.Agenda.create(vals)

    def _wizard(self, record, user=None, **vals):
        user = user or self.user
        Wizard = self.Wizard.with_user(user).with_context(
            active_model='meeting.record', active_id=record.id,
            **record.with_user(user).action_bf_open_create_event()['context'])
        wizard = Wizard.create(vals)
        return wizard

    # ⚠️ Un envoi a quatre formes, et compter les `mail.mail` restants n'en
    # voit aucune sur une base où ces modules tournent (le témoin passait
    # pour silencieux) :
    # - `mail_post_defer` (OCA) diffère toute notification : l'invitation est
    #   un `mail.message` adressé à l'invité plus un `mail.message.schedule`,
    #   et le courriel ne naît qu'au passage du cron, 30 s plus tard ;
    # - un envoi immédiat (`force_send`) est SUPPRIMÉ juste après l'envoi.
    # On compte donc les messages adressés aux invités, les envois différés,
    # et au passage (faux serveur du cœur) les `mail.mail` créés et les
    # courriels remis au serveur.

    def _envois(self, partners, avant):
        Message = self.env['mail.message'].sudo()
        messages = Message.search([('id', '>', avant), ('partner_ids', 'in', partners.ids)])
        differes = self.env['mail.message.schedule'].sudo().search([('mail_message_id', '>', avant)])
        courriels = self._new_mails.filtered(lambda m: m.recipient_ids & partners)
        remis = [m for m in self._mails
                 if any(p.email in str(m.get('email_to')) for p in partners)]
        return messages, differes, courriels, remis

    def _repere(self):
        return self.env['mail.message'].sudo().search([], order='id desc', limit=1).id

    # ------------------------------------------------------- l'appel qui avait son OdJ

    def test_le_cas_de_l_appel_avec_son_odj(self):
        record = self._record()
        agenda = self._agenda(meeting_record_id=record.id, state='done')
        wizard = self._wizard(record)
        # Ce que l'assistant propose : le compte rendu, sans sa date de fin.
        self.assertEqual(wizard.name, 'Appel — Agence essai : transfert')
        self.assertEqual(wizard.start, datetime(2026, 11, 11, 0, 9))
        self.assertEqual(wizard.duration_minutes, 34)
        self.assertEqual(wizard.agenda_id, agenda, "l'OdJ déjà lié au CR, même « fait »")
        self.assertEqual(wizard.partner_ids, self.agence | self.user.partner_id,
                         "les présents seulement")
        self.assertFalse(wizard.heure_douteuse)

        avant = self._repere()
        with self.mock_mail_gateway(mail_unlink_sent=True):
            wizard.action_create_event()
            self.env.flush_all()
            envois = self._envois(self.agence | self.absent, avant)
        event = record.calendar_event_id
        self.assertTrue(event)
        self.assertEqual(event.start, datetime(2026, 11, 11, 0, 9))
        self.assertEqual(event.stop, datetime(2026, 11, 11, 0, 43))
        self.assertEqual(event.user_id, self.user)
        self.assertEqual(event.partner_ids, self.agence | self.user.partner_id)
        self.assertEqual(set(event.attendee_ids.mapped('state')), {'accepted'})
        self.assertEqual(event.location, 'Téléphone — 1 800 555-0199')
        self.assertFalse(event.res_model, "le bouton du CR ne devient pas le document de la rencontre")
        # L'OdJ suit la rencontre : date, durée, et la date de son titre.
        self.assertEqual(agenda.calendar_event_id, event)
        self.assertEqual(agenda.date, event.start)
        self.assertEqual(agenda.duration_planned, 34)
        self.assertRegex(agenda.name, r'^Finances essai — (OdJ|Agenda) — %s$' % agenda._bf_local_day(agenda.date))
        self.assertEqual(agenda._bf_local_day(agenda.date), '2026-11-10', "le jour de Montréal")
        self.assertEqual(agenda.meeting_record_id, record)
        note = agenda.message_ids.filtered(lambda m: 'Recalé sur' in (m.body or ''))
        self.assertEqual(len(note), 1)
        self.assertIn('2026-11-09 15:00 EST', note.body, "l'ancienne date, à l'heure de la société")
        self.assertEqual(note.subtype_id, self.env.ref('mail.mt_note'))
        # La note du CR dit ce qui s'est passé, à l'heure locale.
        note = record.message_ids.filtered(lambda m: 'après coup' in (m.body or ''))
        self.assertEqual(len(note), 1)
        self.assertIn('2026-11-10 19:09 EST', note.body, "pas 13 h 09 le 11 (Auckland)")
        self.assertIn("Aucune invitation", note.body)
        self.assertEqual(note.subtype_id, self.env.ref('mail.mt_note'))
        # Et rien n'est parti.
        messages, differes, courriels, remis = envois
        self.assertFalse(messages, "aucun message adressé à un invité externe")
        self.assertFalse(differes, "aucun envoi différé")
        self.assertFalse(courriels, "aucun courriel créé")
        self.assertFalse(remis, "aucun courriel remis au serveur")

    def test_temoin_le_compteur_voit_une_invitation(self):
        # Contre-épreuve : la même rencontre À VENIR et sans le contexte de
        # silence envoie une invitation, et le compteur la voit. Sans ce témoin,
        # « aucun courriel » pourrait venir d'un compteur aveugle.
        avant = self._repere()
        with self.mock_mail_gateway(mail_unlink_sent=True):
            self.env['calendar.event'].with_user(self.user).create({
                'name': 'Témoin essai', 'user_id': self.user.id,
                'start': datetime.now() + timedelta(days=3),
                'stop': datetime.now() + timedelta(days=3, hours=1),
                'partner_ids': [(6, 0, (self.agence | self.user.partner_id).ids)],
            })
            self.env.flush_all()
            messages, differes, courriels, remis = self._envois(self.agence, avant)
        self.assertTrue(messages, "le témoin adresse une invitation à l'externe")
        self.assertTrue(differes or courriels or remis, "et elle part (différée ou non)")

    def test_un_debut_a_venir_est_refuse(self):
        record = self._record()
        wizard = self._wizard(record, start=datetime.now() + timedelta(days=2))
        with self.assertRaises(UserError):
            wizard.action_create_event()
        self.assertFalse(record.calendar_event_id)

    def test_meme_a_venir_la_creation_n_invite_personne(self):
        # Le cœur invite toute rencontre À VENIR. L'action la refuse, mais la
        # création elle-même doit rester muette si un début à venir passait un
        # jour : c'est `no_mail_to_attendees` qui tient alors.
        record = self._record()
        wizard = self._wizard(record, start=datetime.now() + timedelta(days=2))
        avant = self._repere()
        with self.mock_mail_gateway(mail_unlink_sent=True):
            event = wizard._bf_create_event()
            self.env.flush_all()
            messages, differes, courriels, remis = self._envois(self.agence, avant)
        self.assertTrue(event)
        self.assertFalse(messages or differes or courriels or remis, "rien ne part")

    # ------------------------------------------------------- OdJ proposés

    def test_odj_proposes(self):
        record = self._record()
        libre = self._agenda()
        loin = self._agenda(date=self.quand + timedelta(days=10))
        autre_projet = self._agenda(project_id=self.autre_projet.id)
        annule = self._agenda(state='cancelled')
        pris = self._agenda(meeting_record_id=self._record(name='Autre CR essai').id)
        vivant = self.env['calendar.event'].create({
            'name': 'Vivante essai', 'start': self.quand, 'stop': self.quand + timedelta(hours=1)})
        a_sa_rencontre = self._agenda(calendar_event_id=vivant.id)
        morte = self.env['calendar.event'].create({
            'name': 'Morte essai', 'start': self.quand, 'stop': self.quand + timedelta(hours=1)})
        a_rencontre_archivee = self._agenda(calendar_event_id=morte.id)
        morte.active = False
        cands = record.with_user(self.user)._bf_event_wizard_agendas()
        self.assertIn(libre, cands)
        self.assertIn(a_rencontre_archivee, cands, "une rencontre archivée ne compte pas")
        for exclu in (loin, autre_projet, annule, pris, a_sa_rencontre):
            self.assertNotIn(exclu, cands, exclu.name)
        # Deux candidats, aucun n'est lié au CR : rien n'est choisi d'avance.
        self.assertFalse(self._wizard(record).agenda_id)

    def test_un_odj_libre_est_propose_mais_jamais_choisi_d_avance(self):
        # Un voisin du projet (futur, déjà envoyé…)
        # se faisait recaler sur l'appel d'hier en un clic.
        record = self._record()
        libre = self._agenda(date=self.quand + timedelta(days=3))
        wizard = self._wizard(record)
        self.assertIn(libre, wizard.agenda_candidate_ids)
        self.assertFalse(wizard.agenda_id)

    def test_l_odj_du_cr_seul_propose_meme_d_un_autre_projet(self):
        record = self._record()
        a_lui = self._agenda(project_id=self.autre_projet.id, meeting_record_id=record.id)
        self._agenda()
        wizard = self._wizard(record)
        self.assertEqual(wizard.agenda_candidate_ids, a_lui)
        self.assertEqual(wizard.agenda_id, a_lui)

    def test_un_odj_hors_liste_passe_par_rpc_est_refuse(self):
        record = self._record()
        ailleurs = self._agenda(project_id=self.autre_projet.id)
        wizard = self._wizard(record, agenda_id=ailleurs.id)
        with self.assertRaises(UserError):
            wizard.action_create_event()
        self.assertFalse(record.calendar_event_id)
        self.assertFalse(ailleurs.calendar_event_id)

    def test_sans_odj(self):
        record = self._record()
        wizard = self._wizard(record)
        self.assertFalse(wizard.agenda_id)
        wizard.action_create_event()
        self.assertTrue(record.calendar_event_id)
        self.assertFalse(record.agenda_ids)

    def test_odj_libre_choisi_prend_le_cr_et_se_ferme(self):
        record = self._record()
        agenda = self._agenda(state='confirmed')
        wizard = self._wizard(record, agenda_id=agenda.id)
        wizard.action_create_event()
        self.assertEqual(agenda.meeting_record_id, record)
        self.assertEqual(agenda.state, 'done')
        self.assertEqual(agenda.calendar_event_id, record.calendar_event_id)

    def test_odj_pris_entre_l_ouverture_et_la_creation(self):
        record = self._record()
        agenda = self._agenda()
        wizard = self._wizard(record, agenda_id=agenda.id)
        agenda.meeting_record_id = self._record(name='Plus rapide essai')
        with self.assertRaises(UserError):
            wizard.action_create_event()
        self.assertFalse(record.calendar_event_id)

    # ------------------------------------------------------- refus et cas limites

    def test_un_cr_qui_a_sa_rencontre_refuse(self):
        record = self._record()
        record.calendar_event_id = self.env['calendar.event'].create({
            'name': 'Déjà essai', 'start': self.quand, 'stop': self.quand + timedelta(hours=1)})
        with self.assertRaises(UserError):
            record.with_user(self.user).action_bf_open_create_event()

    def test_une_copie_venue_d_ailleurs_refuse(self):
        record = self._record(exchange_source_ref='ailleurs:essai')
        with self.assertRaises(UserError):
            record.with_user(self.user).action_bf_open_create_event()

    def test_heure_de_remplissage_signalee(self):
        record = self._record(date=datetime(2026, 11, 10, 12, 0, 0))
        self.assertTrue(self._wizard(record).heure_douteuse)
        wizard = self._wizard(record, start=datetime(2026, 11, 10, 19, 30))
        self.assertFalse(wizard.heure_douteuse, "corrigée, l'alerte tombe")

    def test_sans_presences_personne_n_est_invite(self):
        # Ni les participants, ni personne d'autre.
        record = self._record(attendance_ids=[], participant_ids=[(6, 0, self.agence.ids)])
        wizard = self._wizard(record)
        self.assertFalse(wizard.partner_ids)
        wizard.action_create_event()
        self.assertFalse(record.calendar_event_id.partner_ids)
        self.assertFalse(record.attendance_ids, "aucune présence fabriquée")

    def test_l_usager_absent_n_est_ni_invite_ni_present(self):
        # Un CR sans organisateur, l'usager qui clique
        # n'y était pas. Il devient propriétaire de la rencontre, rien de plus.
        record = self._record(
            organizer_id=False,
            attendance_ids=[(0, 0, {'partner_id': self.agence.id, 'status': 'present'})])
        self._wizard(record).action_create_event()
        event = record.calendar_event_id
        self.assertEqual(event.user_id, self.user)
        self.assertEqual(event.partner_ids, self.agence)
        self.assertNotIn(self.user.partner_id, event.attendee_ids.partner_id)
        self.assertEqual(record.attendance_ids.partner_id, self.agence)

    def test_un_membre_du_projet_peut_un_non_membre_non(self):
        record = self._record()
        self._wizard(record, user=self.collegue).action_create_event()
        self.assertTrue(record.calendar_event_id)
        autre = self._record(name='Autre essai — 2026-11-10')
        with self.assertRaises(AccessError):
            autre.with_user(self.etranger).action_bf_open_create_event()

    def test_une_rencontre_existante_est_signalee_et_rattachable(self):
        # Un CR dont la vraie rencontre existe (candidat « probable » du
        # rattachement) ne doit pas en recevoir une seconde.
        vraie = self.env['calendar.event'].create({
            'name': 'Vraie essai', 'user_id': self.user.id,
            'start': self.quand, 'stop': self.quand + timedelta(hours=1),
            'partner_ids': [(6, 0, (self.user.partner_id | self.collegue.partner_id).ids)],
        })
        # Un titre de rencontre : « Appel — … » serait classé appel au rattachement,
        # donc sans candidat.
        record = self._record(
            meeting_type='video', name='Rencontre essai — 2026-11-10', room_name='Rencontre essai',
            attendance_ids=[(0, 0, {'partner_id': self.collegue.partner_id.id, 'status': 'present'}),
                            (0, 0, {'partner_id': self.user.partner_id.id, 'status': 'present'})])
        self.assertFalse(record.calendar_event_id, "probable seulement : jamais posé seul")
        wizard = self._wizard(record)
        self.assertIn(vraie, wizard.existing_candidate_ids)
        wizard.existing_event_id = vraie
        wizard.action_link_existing()
        self.assertEqual(record.calendar_event_id, vraie)
        self.assertEqual(self.env['calendar.event'].search_count([('name', '=', record.room_name)]), 0,
                         "aucune seconde rencontre")

    def test_un_appel_n_a_pas_de_rencontre_existante_a_proposer(self):
        record = self._record()
        self.assertFalse(self._wizard(record).existing_candidate_ids)

    def test_duree_nulle_refusee(self):
        record = self._record()
        wizard = self._wizard(record, duration_minutes=0)
        with self.assertRaises(UserError):
            wizard.action_create_event()
