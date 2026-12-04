"""La porte « je suis participant » sur un ordre du jour, et l'horizon du témoin.

Deux défauts constatés sur des bases réelles :

- des dizaines de rencontres d'équipe (plus d'un collègue interne invité) sur
  180 jours, et aucune ne portait d'ordre du jour. La règle de lecture des OdJ ne
  connaissait que l'abonnement au projet : un usager Rencontres non gestionnaire
  ne pouvait lire aucun des OdJ récents, y compris ceux de SES rencontres.
- `bf_needs_agenda` était vrai sur des milliers de rencontres à venir, des
  séries récurrentes courant des décennies en avant, alors qu'une poignée tombait
  dans les sept jours.

⚠️ Ces essais lisent **comme le collègue**, jamais en superuser avant. Le cache
ORM est porté par la transaction et non par l'environnement : une lecture en
`sudo()` posée avant le parcours remplit la case et le contrôle d'accès n'est
plus repassé, ce qui fait passer au vert un parcours interdit. D'où
`env.invalidate_all()` avant chaque lecture jouée par le rôle.
"""

from datetime import timedelta

from odoo import fields
from odoo.exceptions import AccessError
from odoo.tests import TransactionCase, tagged


@tagged('post_install', '-at_install')
class TestAgendaParticipantAccess(TransactionCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.g_user = cls.env.ref('bf_meeting.group_meeting_user')
        cls.g_manager = cls.env.ref('bf_meeting.group_meeting_manager')
        cls.g_employee = cls.env.ref('base.group_user')
        Users = cls.env['res.users'].with_context(
            no_reset_password=True, tracking_disable=True)
        cls.orga = Users.create({
            'name': 'Organisatrice essai',
            'login': 'essai_orga',
            'email': 'essai_orga@example.org',
            'groups_id': [(6, 0, (cls.g_employee + cls.g_manager).ids)],
        })
        cls.collegue = Users.create({
            'name': 'Collègue essai',
            'login': 'essai_collegue',
            'email': 'essai_collegue@example.org',
            'groups_id': [(6, 0, (cls.g_employee + cls.g_user).ids)],
        })
        # Un projet que le collègue ne suit pas : c'est tout le sujet.
        cls.projet = cls.env['project.project'].create(
            {'name': 'Projet essai (collègue non abonné)'})

        now = fields.Datetime.now()
        cls.dans_3j = now + timedelta(days=3)
        cls.dans_60j = now + timedelta(days=60)

        # ⚠️ `no_mail_to_attendees` : créer une rencontre avec des invités fait
        # partir l'invitation du cœur (force_send=True). L'essai ne poste pas.
        Event = cls.env['calendar.event'].with_context(
            no_mail_to_attendees=True, mail_create_nolog=True)
        cls.rencontre_equipe = Event.create({
            'name': "Point d'équipe essai",
            'start': cls.dans_3j,
            'stop': cls.dans_3j + timedelta(hours=1),
            'user_id': cls.orga.id,
            'partner_ids': [(6, 0, (cls.orga.partner_id + cls.collegue.partner_id).ids)],
        })
        cls.rencontre_etrangere = Event.create({
            'name': "Rencontre sans le collègue essai",
            'start': cls.dans_3j,
            'stop': cls.dans_3j + timedelta(hours=1),
            'user_id': cls.orga.id,
            'partner_ids': [(6, 0, cls.orga.partner_id.ids)],
        })

        # ⚠️ `skip_auto_refine` : `meeting.agenda.create` lance une passe Gen
        # sur tout OdJ brouillon du projet quand le pont est en service.
        Agenda = cls.env['meeting.agenda'].with_context(
            skip_auto_refine=True, mail_create_nolog=True, tracking_disable=True)
        cls.odj_equipe = Agenda.create({
            'name': "OdJ du point d'équipe essai",
            'project_id': cls.projet.id,
            'date': cls.dans_3j,
            'calendar_event_id': cls.rencontre_equipe.id,
            'participant_ids': [(6, 0, (cls.orga.partner_id + cls.collegue.partner_id).ids)],
        })
        cls.odj_etranger = Agenda.create({
            'name': "OdJ d'une autre rencontre essai",
            'project_id': cls.projet.id,
            'date': cls.dans_3j,
            'calendar_event_id': cls.rencontre_etrangere.id,
            'participant_ids': [(6, 0, cls.orga.partner_id.ids)],
        })
        cls.env['meeting.agenda.topic'].with_context(tracking_disable=True).create([
            {'agenda_id': cls.odj_equipe.id, 'name': 'Sujet du collègue', 'sequence': 1},
            {'agenda_id': cls.odj_etranger.id, 'name': 'Sujet qui ne le regarde pas', 'sequence': 1},
        ])

    def _comme_collegue(self, model):
        """Modèle vu par le collègue, cache vidé juste avant."""
        self.env.invalidate_all()
        return self.env[model].with_user(self.collegue)

    # ------------------------------------------------------------------
    # La porte
    # ------------------------------------------------------------------
    def test_participant_lit_l_odj_de_sa_rencontre(self):
        """Le collègue invité lit l'OdJ de SA rencontre, sans suivre le projet."""
        self.assertNotIn(
            self.collegue.partner_id, self.projet.message_partner_ids,
            "l'essai ne vaut que si le collègue ne suit pas le projet")
        lu = self._comme_collegue('meeting.agenda').browse(self.odj_equipe.id)
        self.assertEqual(lu.name, "OdJ du point d'équipe essai")

    def test_participant_ne_lit_pas_l_odj_des_autres(self):
        """Un OdJ dont il n'est ni participant ni invité reste fermé."""
        etranger = self._comme_collegue('meeting.agenda').browse(self.odj_etranger.id)
        with self.assertRaises(AccessError):
            etranger.name

    def test_la_recherche_ne_rend_que_le_sien(self):
        trouves = self._comme_collegue('meeting.agenda').search(
            [('id', 'in', [self.odj_equipe.id, self.odj_etranger.id])])
        self.assertEqual(trouves.ids, [self.odj_equipe.id])

    def test_invite_de_l_evenement_sans_etre_participant_de_l_odj(self):
        """La seconde branche : invité de la rencontre, absent des participants."""
        self.odj_equipe.with_context(skip_auto_refine=True).write(
            {'participant_ids': [(6, 0, self.orga.partner_id.ids)]})
        lu = self._comme_collegue('meeting.agenda').browse(self.odj_equipe.id)
        self.assertEqual(lu.name, "OdJ du point d'équipe essai")

    def test_la_porte_n_ouvre_que_la_lecture(self):
        """Être invité ne donne pas le droit de réécrire l'ordre du jour."""
        a_ecrire = self._comme_collegue('meeting.agenda').browse(self.odj_equipe.id)
        with self.assertRaises(AccessError):
            a_ecrire.write({'name': 'Renommé par un invité'})

    def test_les_sujets_suivent_la_porte(self):
        """Un OdJ lisible sans ses sujets serait une coquille vide."""
        Topic = self._comme_collegue('meeting.agenda.topic')
        miens = Topic.search([('agenda_id', '=', self.odj_equipe.id)])
        self.assertEqual(len(miens), 1)
        self.assertEqual(miens.name, 'Sujet du collègue')
        self.assertFalse(Topic.search([('agenda_id', '=', self.odj_etranger.id)]))

    def test_la_pastille_et_le_bouton_s_allument(self):
        """Ce que la grille et le formulaire lisent sur l'événement."""
        ev = self._comme_collegue('calendar.event').browse(self.rencontre_equipe.id)
        self.assertEqual(ev.meeting_agenda_count, 1)
        self.assertEqual(ev.meeting_agenda_id.id, self.odj_equipe.id)
        self.assertFalse(
            ev.bf_needs_agenda,
            "la bannière « cette rencontre n'a pas d'OdJ » mentait au collègue")

    def test_le_formulaire_de_l_odj_s_ouvre(self):
        """Recette éprouvée : lire TOUS les champs de l'arch.

        Le client web lit tous les champs d'une vue, invisibles compris. Un seul
        champ refusé empêche d'ouvrir la fiche, et aucun essai qui lit des
        champs choisis à la main ne le verrait.
        """
        import re
        Agenda = self._comme_collegue('meeting.agenda')
        arch = Agenda.get_views([(False, 'form')])['views']['form']['arch']
        champs = set(re.findall(r'<field[^>]*\bname="([^"]+)"', arch))
        champs &= set(Agenda._fields)
        refuses = []
        for champ in sorted(champs):
            try:
                Agenda.browse(self.odj_equipe.id).read([champ])
            except AccessError as e:
                refuses.append((champ, str(e).splitlines()[0]))
        self.assertFalse(refuses, "champs refusés au collègue : %s" % refuses)

    # ------------------------------------------------------------------
    # L'horizon du témoin
    # ------------------------------------------------------------------
    def test_horizon_ecarte_les_rencontres_lointaines(self):
        Event = self.env['calendar.event'].with_context(no_mail_to_attendees=True)
        loin = Event.create({
            'name': 'Statutaire dans 60 jours essai',
            'start': self.dans_60j,
            'stop': self.dans_60j + timedelta(hours=1),
            'user_id': self.orga.id,
        })
        proche = Event.create({
            'name': 'Statutaire dans 3 jours essai',
            'start': self.dans_3j,
            'stop': self.dans_3j + timedelta(hours=1),
            'user_id': self.orga.id,
        })
        self.assertTrue(proche.bf_needs_agenda)
        self.assertFalse(loin.bf_needs_agenda)
        trouves = Event.search([('bf_needs_agenda', '=', True),
                                ('id', 'in', (loin + proche).ids)])
        self.assertEqual(trouves.ids, proche.ids)
        # La négation garde la lointaine : le filtre et le champ disent la
        # même chose, dans les deux sens.
        nies = Event.search([('bf_needs_agenda', '=', False),
                             ('id', 'in', (loin + proche).ids)])
        self.assertEqual(nies.ids, loin.ids)

    def test_horizon_reglable_par_icp(self):
        Event = self.env['calendar.event'].with_context(no_mail_to_attendees=True)
        loin = Event.create({
            'name': 'Statutaire dans 60 jours, ICP à 90 essai',
            'start': self.dans_60j,
            'stop': self.dans_60j + timedelta(hours=1),
            'user_id': self.orga.id,
        })
        self.assertFalse(loin.bf_needs_agenda)
        self.env['ir.config_parameter'].sudo().set_param(
            'bf_meeting.needs_agenda_horizon_days', '90')
        loin.invalidate_recordset(['bf_needs_agenda'])
        self.assertTrue(loin.bf_needs_agenda)
        self.assertIn(loin, Event.search([('bf_needs_agenda', '=', True),
                                          ('id', '=', loin.id)]))

    def test_horizon_a_zero_rend_le_comportement_d_avant(self):
        """0 = pas de borne. La valeur d'avant la borne reste atteignable."""
        Event = self.env['calendar.event'].with_context(no_mail_to_attendees=True)
        tres_loin = Event.create({
            'name': 'Occurrence de 2056, essai',
            'start': fields.Datetime.now() + timedelta(days=365 * 10),
            'stop': fields.Datetime.now() + timedelta(days=365 * 10, hours=1),
            'user_id': self.orga.id,
        })
        self.assertFalse(tres_loin.bf_needs_agenda)
        self.env['ir.config_parameter'].sudo().set_param(
            'bf_meeting.needs_agenda_horizon_days', '0')
        tres_loin.invalidate_recordset(['bf_needs_agenda'])
        self.assertTrue(tres_loin.bf_needs_agenda)

    # ------------------------------------------------------------------
    # Ce que la porte n'ouvre PAS : l'ACL reste la porte, la règle le filtre
    # ------------------------------------------------------------------
    def test_un_client_du_portail_ne_lit_rien(self):
        """Un participant sans les Rencontres n'a aucune ACL sur le modèle.

        C'est la garantie de confidentialité de cette porte : la porte est
        ouverte aux collègues, pas aux invités. Un client peut très bien
        figurer dans `participant_ids` (l'OdJ recopie les invités de la
        rencontre), et il ne doit rien lire pour autant.
        """
        portail = self.env['res.users'].with_context(no_reset_password=True).create({
            'name': 'Cliente du portail essai',
            'login': 'essai_portail',
            'email': 'essai_portail@example.org',
            'groups_id': [(6, 0, self.env.ref('base.group_portal').ids)],
        })
        self.odj_equipe.with_context(skip_auto_refine=True).write({
            'participant_ids': [(4, portail.partner_id.id)]})
        self.env.invalidate_all()
        with self.assertRaises(AccessError):
            self.env['meeting.agenda'].with_user(portail).browse(
                self.odj_equipe.id).name

    def test_un_interne_sans_les_rencontres_ne_lit_rien(self):
        """Sur une base réelle, quelques comptes internes sont dans ce cas."""
        nu = self.env['res.users'].with_context(no_reset_password=True).create({
            'name': 'Interne sans Rencontres essai',
            'login': 'essai_nu',
            'email': 'essai_nu@example.org',
            'groups_id': [(6, 0, self.g_employee.ids)],
        })
        self.odj_equipe.with_context(skip_auto_refine=True).write({
            'participant_ids': [(4, nu.partner_id.id)]})
        self.env.invalidate_all()
        with self.assertRaises(AccessError):
            self.env['meeting.agenda'].with_user(nu).browse(self.odj_equipe.id).name
