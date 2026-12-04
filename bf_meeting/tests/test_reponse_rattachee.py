"""Une réponse au courriel d'ordre du jour ou de compte rendu arrive au fil.

Les deux envois directs passent par `mail.template.send_mail()`. Le gabarit
porte `auto_delete` : une fois parti, le `mail.mail` était effacé et emportait
son `mail.message`, donc le Message-Id du courriel. Le routage d'Odoo ne
rattache une réponse qu'en retrouvant ce Message-Id dans `mail.message`
(`mail.thread.message_route`) : la réponse du client ne trouvait aucune route,
la boîte relevée la marquait lue et personne ne la voyait. Vécu en
production : la réponse détaillée d'une cliente à son ordre du jour a dormi
dans la boîte relevée.

Le code force désormais `auto_delete` à faux, quel que soit le gabarit : un
gabarit `noupdate`, que le locataire peut retoucher, ne garde rien.

Les essais passent la réponse par `message_process`, le chemin même du relevé
IMAP, et lisent le fil de l'enregistrement, pas un drapeau du code.
"""

import json
from email.message import EmailMessage

from odoo import Command
from odoo.tests import HttpCase, TransactionCase, tagged

BOITE_RELEVEE = 'boite@example.test'
CLIENT = 'cliente@essai-reponse.test'


@tagged('post_install', '-at_install')
class TestReponseRattachee(TransactionCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.cliente = cls.env['res.partner'].create({
            'name': 'Cliente essai', 'email': CLIENT})
        cls.projet = cls.env['project.project'].create({'name': 'Projet essai'})
        cls.odj = cls.env['meeting.agenda'].with_context(skip_auto_refine=True).create({
            'name': 'OdJ-ESSAI', 'date': '2026-11-05 14:00:00',
            'project_id': cls.projet.id,
            'participant_ids': [Command.set(cls.cliente.ids)],
            'recipient_ids': [Command.set(cls.cliente.ids)],
            'topic_ids': [Command.create({'sequence': 10, 'name': 'SUJET-ESSAI',
                                          'duration_planned': 15})]})
        cls.cr_ = cls.env['meeting.record'].create({
            'name': 'CR-ESSAI', 'date': '2026-11-05 14:00:00',
            'duration_minutes': 30, 'project_id': cls.projet.id,
            'report_recipient_ids': [Command.set(cls.cliente.ids)]})
        # L'état livré chez les locataires : le gabarit efface après l'envoi.
        # L'essai doit tenir CONTRE lui, pas parce qu'un environnement d'essai l'a retouché.
        for xmlid in ('bf_meeting.meeting_agenda_mail_template',
                      'bf_meeting.meeting_report_mail_template'):
            cls.env.ref(xmlid).auto_delete = True

    # -- outils ---------------------------------------------------------------

    def _courriel_parti(self, record):
        courriels = self.env['mail.mail'].sudo().search([
            ('model', '=', record._name), ('res_id', '=', record.id)])
        self.assertEqual(len(courriels), 1, "un courriel, gardé après l'envoi")
        return courriels

    def _reponse(self, message_id, sujet, corps):
        msg = EmailMessage()
        msg['From'] = f'Cliente essai <{CLIENT}>'
        msg['To'] = BOITE_RELEVEE
        msg['Subject'] = f'RE: {sujet}'
        msg['Message-Id'] = f'<reponse-essai-{abs(hash(corps))}@essai-reponse.test>'
        # Ce qu'Outlook et Gmail posent : l'identifiant du courriel auquel on répond.
        msg['In-Reply-To'] = message_id
        msg['References'] = message_id
        msg.set_content(corps)
        return msg.as_string()

    def _repondre_et_lire_le_fil(self, record, courriel, corps):
        message_id = courriel.message_id
        self.assertTrue(message_id)
        # Le Message-Id du courriel parti existe encore en base : c'est lui que le
        # routage cherche.
        self.assertTrue(self.env['mail.message'].sudo().search_count(
            [('message_id', '=', message_id)]))
        self.assertNotIn(self.cliente, record.message_partner_ids)
        est_odj = record._name == 'meeting.agenda'
        envoi_avant = record.email_sent_date if est_odj else None
        raw = self._reponse(message_id, courriel.subject, corps)
        thread_id = self.env['mail.thread'].sudo().message_process(False, raw)
        self.assertEqual(thread_id, record.id)
        recues = record.message_ids.filtered(
            lambda m: m.message_type == 'email' and corps in (m.body or ''))
        self.assertEqual(len(recues), 1, "la réponse est au fil de l'enregistrement")
        self.assertEqual(recues.author_id, self.cliente)
        # Abonnée, elle recevrait par courriel la réponse d'un autre destinataire.
        record.invalidate_recordset(['message_partner_ids'])
        self.assertNotIn(self.cliente, record.message_partner_ids)
        if est_odj:
            # Une réponse n'est pas un nouvel envoi.
            self.assertEqual(record.email_sent_date, envoi_avant)

    # -- ordre du jour ----------------------------------------------------------

    def test_reponse_a_l_ordre_du_jour_arrive_au_fil(self):
        self.odj.action_send_agenda()
        courriel = self._courriel_parti(self.odj)
        # Parti pour de vrai (envoi immédiat), et gardé quand même.
        self.assertEqual(courriel.state, 'sent')
        self.assertFalse(courriel.auto_delete)
        self.assertEqual(courriel.recipient_ids, self.cliente)
        self._repondre_et_lire_le_fil(
            self.odj, courriel, 'BESOINS-PAR-MODULE-DE-LA-CLIENTE')

    def test_l_ordre_du_jour_parti_reste_visible_au_fil(self):
        # La trace de départ : le courriel parti est au fil de l'ordre du jour,
        # avec son destinataire.
        self.odj.action_send_agenda()
        courriel = self._courriel_parti(self.odj)
        self.assertIn(courriel.mail_message_id, self.odj.message_ids)
        self.assertEqual(courriel.mail_message_id.message_type, 'email_outgoing')

    def test_envoi_automatique_a_la_confirmation(self):
        # `action_confirm` appelle le même envoi : même garantie.
        self.odj.auto_send_on_confirm = True
        self.odj.action_confirm()
        courriel = self._courriel_parti(self.odj)
        self._repondre_et_lire_le_fil(self.odj, courriel, 'REPONSE-APRES-CONFIRMATION')

    # -- compte rendu -----------------------------------------------------------

    def test_reponse_au_compte_rendu_direct_arrive_au_fil(self):
        self.cr_.action_send_report_direct()
        courriel = self._courriel_parti(self.cr_)
        # En file (`force_send=False`) : on fait partir la file comme le cron.
        courriel.send()
        courriel = self._courriel_parti(self.cr_)
        self.assertEqual(courriel.state, 'sent')
        self._repondre_et_lire_le_fil(
            self.cr_, courriel, 'CORRECTION-DU-COMPTE-RENDU')


@tagged('post_install', '-at_install')
class TestJetonNOuvrePasLeFil(HttpCase):
    """Le jeton de contribution ne livre pas le fil, où arrivent les réponses.

    Le jeton part dans le courriel de CHAQUE destinataire. Les réponses des
    clients arrivent au fil en commentaire public : le portail d'Odoo les
    rendait, pièces comprises, à qui présentait ce jeton.
    """

    REPONSE = 'REPONSE-PRIVEE-DE-LA-CLIENTE'

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        projet = cls.env['project.project'].create({'name': 'Projet essai jeton'})
        cliente = cls.env['res.partner'].create({
            'name': 'Cliente jeton', 'email': 'jeton@essai-reponse.test'})
        cls.odj = cls.env['meeting.agenda'].with_context(skip_auto_refine=True).create({
            'name': 'OdJ-ESSAI-JETON', 'date': '2026-11-05 14:00:00',
            'project_id': projet.id,
            'allow_contributions': True,
            'participant_ids': [Command.set(cliente.ids)],
            'recipient_ids': [Command.set(cliente.ids)]})
        cls.odj._ensure_access_token()
        # Ce que le routage pose pour une réponse : un courriel entrant public.
        cls.odj.message_post(
            body=cls.REPONSE, message_type='email', author_id=cliente.id,
            subtype_xmlid='mail.mt_comment')

    def test_le_jeton_n_ouvre_pas_le_fil_au_modele(self):
        public = self.env.ref('base.public_user')
        Agenda = self.env['meeting.agenda'].with_user(public)
        self.assertFalse(Agenda._get_thread_with_access(
            self.odj.id, token=self.odj.access_token))
        self.assertFalse(Agenda._get_thread_with_access(
            self.odj.id, mode='write', token=self.odj.access_token))

    def test_le_jeton_ne_livre_pas_la_reponse_par_le_portail(self):
        # La vraie route, sans session : ce qu'un autre destinataire ferait.
        reponse = self.url_open(
            '/mail/chatter_fetch',
            data=json.dumps({'jsonrpc': '2.0', 'method': 'call', 'id': 1, 'params': {
                'thread_model': 'meeting.agenda', 'thread_id': self.odj.id,
                'token': self.odj.access_token}}),
            headers={'Content-Type': 'application/json'})
        self.assertNotIn(self.REPONSE, reponse.text)
        self.assertIn('error', reponse.json(), "refus, pas une liste vide")

    def test_le_jeton_ne_permet_pas_de_publier(self):
        avant = len(self.odj.message_ids)
        self.url_open(
            '/mail/message/post',
            data=json.dumps({'jsonrpc': '2.0', 'method': 'call', 'id': 1, 'params': {
                'thread_model': 'meeting.agenda', 'thread_id': self.odj.id,
                'post_data': {'body': 'INTRUS-ESSAI', 'message_type': 'comment'},
                'token': self.odj.access_token}}),
            headers={'Content-Type': 'application/json'})
        self.odj.invalidate_recordset(['message_ids'])
        self.assertEqual(len(self.odj.message_ids), avant)
