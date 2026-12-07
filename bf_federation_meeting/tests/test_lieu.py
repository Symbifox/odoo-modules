"""Le lien de visio voyage replié dans le lieu de la carte.

Un pair en 3.76.1 ne lit que `location` ; un pair en 3.77 déplie, et son miroir
reflète la carte : les deux champs sont écrits, un lien retiré disparaît.
"""

from odoo.tests import TransactionCase, tagged

from odoo.addons.bf_federation_meeting.models.lieu import lieu_carte, lieu_recu

VISIO = 'https://visio.essai.test/call/abc123'


@tagged('post_install', '-at_install')
class TestLieuFedere(TransactionCase):

    def test_carte_replie_le_lien(self):
        Agenda = self.env['meeting.agenda']
        for lieu, lien, attendu in (
                ('Salle 3', VISIO, 'Salle 3 — %s' % VISIO),
                (False, VISIO, VISIO),
                ('Salle 3', False, 'Salle 3'),
                ('Meet — %s' % VISIO, VISIO, 'Meet — %s' % VISIO),
                (VISIO + '9', VISIO, VISIO + '9 — ' + VISIO)):
            with self.subTest(lieu=lieu, lien=lien):
                odj = Agenda.new({'location': lieu, 'videocall_location': lien})
                self.assertEqual(lieu_carte(odj), attendu)

    def test_reception_ecrit_les_deux_champs(self):
        Agenda = self.env['meeting.agenda']
        self.assertEqual(lieu_recu(Agenda, VISIO),
                         {'location': False, 'videocall_location': VISIO})
        self.assertEqual(lieu_recu(Agenda, 'Salle 3 — %s' % VISIO),
                         {'location': 'Salle 3', 'videocall_location': VISIO})
        # Le lien retiré chez l'émetteur disparaît chez le pair.
        self.assertEqual(lieu_recu(Agenda, 'Salle 3'),
                         {'location': 'Salle 3', 'videocall_location': False})
        self.assertEqual(lieu_recu(Agenda, ''), {'location': False, 'videocall_location': False})

    def test_miroir_suit_un_changement_de_lien(self):
        """Une adresse neuve remplace l'ancienne sur le miroir, au lieu de rester à côté."""
        projet = self.env['project.project'].create({'name': 'Projet du miroir'})
        odj = self.env['meeting.agenda'].with_context(skip_auto_refine=True).create({
            'name': 'Miroir', 'project_id': projet.id, 'videocall_location': VISIO})
        odj.with_context(federation_inbound=True).write(
            lieu_recu(odj, 'https://visio.essai.test/call/neuf'))
        self.assertEqual((odj.location, odj.videocall_location),
                         (False, 'https://visio.essai.test/call/neuf'))
