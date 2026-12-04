"""« Marquer envoyé à la main », en lot depuis la liste des comptes rendus.

Ce que ces essais gardent :

* **rien ne part** : ni `mail.mail`, ni notification, même quand le compte rendu
  porte des destinataires préchargés. Seule une note interne est posée au fil ;
* **seuls les brouillons et les révisés changent** : un compte rendu déjà envoyé
  par Odoo garde sa date et son état, et un compte rendu déjà déclaré envoyé à la
  main ne reçoit pas une seconde note ;
* **la liste porte le bouton**, dans son en-tête, avec une confirmation.
"""

from lxml import etree

from odoo import Command
from odoo.tests import TransactionCase, tagged


@tagged('post_install', '-at_install')
class TestEnvoiManuelEnLot(TransactionCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.destinataire = cls.env['res.partner'].create({
            'name': 'Alice Exemple', 'email': 'alice@essai.test'})
        Record = cls.env['meeting.record']
        base = {'date': '2026-09-17 18:00:00', 'duration_minutes': 30}
        cls.brouillon = Record.create(dict(base, name='Brouillon d\'essai',
            report_recipient_ids=[Command.set(cls.destinataire.ids)]))
        cls.revise = Record.create(dict(base, name='Révisé d\'essai'))
        cls.revise.report_state = 'reviewed'
        cls.envoye_odoo = Record.create(dict(base, name='Envoyé par Odoo'))
        cls.envoye_odoo.write({'report_state': 'sent',
                               'report_sent_date': '2026-09-18 12:00:00'})
        cls.deja_manuel = Record.create(dict(base, name='Déjà déclaré'))
        cls.deja_manuel.action_mark_report_sent_manually()
        cls.lot = cls.brouillon | cls.revise | cls.envoye_odoo | cls.deja_manuel

    def _notes(self, record):
        return self.env['mail.message'].search([
            ('model', '=', 'meeting.record'), ('res_id', '=', record.id),
            ('body', 'ilike', 'envoyé à la main')])

    def _sorties(self, records, depuis_message):
        """Courriels et notifications nés des messages postés sur ces comptes rendus."""
        messages = self.env['mail.message'].search([
            ('id', '>', depuis_message),
            ('model', '=', 'meeting.record'), ('res_id', 'in', records.ids)])
        courriels = self.env['mail.mail'].search([
            '|', ('mail_message_id', 'in', messages.ids),
            '&', ('model', '=', 'meeting.record'), ('res_id', 'in', records.ids)])
        notifications = self.env['mail.notification'].search([
            ('mail_message_id', 'in', messages.ids)])
        # mail_post_defer (OCA, installé sur certaines bases) met les notifications EN FILE au lieu de
        # les créer : sans regarder la file, « zéro notification » ne mesurerait rien.
        en_file = self.env['mail.message.schedule'].search([
            ('mail_message_id', 'in', messages.ids)]) if 'mail.message.schedule' in self.env else []
        return messages, courriels, len(notifications) + len(en_file)

    def test_le_lot_ne_change_que_les_brouillons_et_les_revises(self):
        date_odoo = self.envoye_odoo.report_sent_date
        notes_deja = len(self._notes(self.deja_manuel))
        self.lot.action_mark_report_sent_manually()
        for cr in self.brouillon | self.revise:
            self.assertEqual(cr.report_state, 'sent', cr.name)
            self.assertTrue(cr.report_sent_manually, cr.name)
            self.assertTrue(cr.report_sent_date, cr.name)
            self.assertEqual(len(self._notes(cr)), 1, cr.name)
        self.assertFalse(self.envoye_odoo.report_sent_manually)
        self.assertEqual(self.envoye_odoo.report_sent_date, date_odoo)
        self.assertFalse(self._notes(self.envoye_odoo))
        self.assertEqual(len(self._notes(self.deja_manuel)), notes_deja,
                         "un CR déjà déclaré ne reçoit pas une seconde note")

    def test_rien_ne_part(self):
        dernier = self.env['mail.message'].search([], order='id desc', limit=1).id
        self.lot.action_mark_report_sent_manually()
        messages, courriels, notifications = self._sorties(self.lot, dernier)
        self.assertTrue(messages, "les notes du lot doivent être là, sinon l'essai ne mesure rien")
        self.assertFalse(courriels, "aucun courriel ne doit naître du lot")
        self.assertEqual(notifications, 0, "aucune notification ne doit naître du lot, ni en file")
        note = self.env.ref('mail.mt_note')
        notes = messages.filtered(lambda m: 'envoyé à la main' in (m.body or ''))
        self.assertEqual(len(notes), 2)
        for m in notes:
            self.assertEqual(m.subtype_id, note)
            self.assertFalse(m.partner_ids)

    def test_la_liste_porte_le_bouton_avec_confirmation(self):
        vue = self.env.ref('bf_meeting.meeting_record_view_list')
        arch = etree.fromstring(vue.arch)
        boutons = arch.xpath("//header/button[@name='action_mark_report_sent_manually']")
        self.assertEqual(len(boutons), 1)
        self.assertEqual(boutons[0].get('type'), 'object')
        self.assertTrue(boutons[0].get('confirm'))
