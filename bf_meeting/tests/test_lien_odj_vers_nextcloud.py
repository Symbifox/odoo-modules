# -*- coding: utf-8 -*-
"""Le déclencheur qui fait repartir le lien vers Nextcloud (3.74.0).

🔴 Tout le lot tient à ça. Lier un ordre du jour à une rencontre n'écrit
**aucun** champ de ``calendar.event`` : le lien vit sur
``meeting.agenda.calendar_event_id`` et son inverse est un ``One2many``. Ni le
``write`` de la rencontre, ni le calcul des retouches de
``calendar_nextcloud_sync`` ne voient donc passer quoi que ce soit. Sans les
appels que ces essais vérifient, la propriété ``URL`` du VEVENT serait écrite
par une fonction que rien n'appelle jamais, et la copie Nextcloud des collègues
garderait pour toujours sa version sans lien.

Les essais espionnent ``_bf_nc_pousser_url`` plutôt que de le laisser
travailler : le vrai parle à un serveur CalDAV, et un essai ne poste pas.
"""

from unittest.mock import patch

from odoo import Command, fields
from odoo.tests import TransactionCase, tagged


@tagged('post_install', '-at_install')
class TestLienOdjVersNextcloud(TransactionCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.env = cls.env(context=dict(
            cls.env.context, tracking_disable=True,
            skip_auto_refine=True, mail_create_nolog=True))
        cls.projet = cls.env['project.project'].create(
            {'name': 'Projet essai (déclencheur NC)'})
        Event = cls.env['calendar.event'].with_context(
            no_mail_to_attendees=True, skip_nc_sync=True)
        cls.rencontre = Event.create({
            'name': 'Rencontre essai (déclencheur)',
            'start': fields.Datetime.now(),
            'stop': fields.Datetime.now(),
        })
        cls.autre_rencontre = Event.create({
            'name': 'Autre rencontre essai',
            'start': fields.Datetime.now(),
            'stop': fields.Datetime.now(),
        })

    def setUp(self):
        super().setUp()
        if not hasattr(self.env['calendar.event'], '_bf_nc_pousser_url'):
            self.skipTest('calendar_nextcloud_sync absent : rien à repousser')

    def _agenda(self, **vals):
        base = {
            'name': "Ordre du jour essai",
            'project_id': self.projet.id,
            'date': fields.Datetime.now(),
        }
        base.update(vals)
        return self.env['meeting.agenda'].create(base)

    def _espion(self):
        return patch.object(
            type(self.env['calendar.event']), '_bf_nc_pousser_url', autospec=True)

    @staticmethod
    def _rencontres_vues(espion):
        """Les rencontres passées au point d'entrée, tous appels confondus."""
        vues = espion.call_args_list[0][0][0].browse()
        for appel in espion.call_args_list:
            vues |= appel[0][0]
        return vues

    # -- la création -------------------------------------------------------

    def test_un_odj_cree_deja_lie_repousse_sa_rencontre(self):
        with self._espion() as espion:
            self._agenda(calendar_event_id=self.rencontre.id)
        self.assertTrue(espion.called)
        self.assertEqual(self._rencontres_vues(espion), self.rencontre)

    def test_un_odj_cree_sans_rencontre_ne_pousse_rien(self):
        with self._espion() as espion:
            self._agenda()
        # Appelé avec un ensemble vide, ou pas appelé : les deux conviennent,
        # tant que rien ne part vers Nextcloud.
        if espion.called:
            self.assertFalse(self._rencontres_vues(espion))

    # -- le lien qui bouge -------------------------------------------------

    def test_lier_une_rencontre_apres_coup_la_repousse(self):
        agenda = self._agenda()
        with self._espion() as espion:
            agenda.calendar_event_id = self.rencontre
        self.assertEqual(self._rencontres_vues(espion), self.rencontre)

    def test_deplacer_le_lien_repousse_les_DEUX_rencontres(self):
        """🔴 L'ancienne aussi : sinon son VEVENT garde un lien qui n'est plus vrai."""
        agenda = self._agenda(calendar_event_id=self.rencontre.id)
        with self._espion() as espion:
            agenda.calendar_event_id = self.autre_rencontre
        self.assertEqual(self._rencontres_vues(espion),
                         self.rencontre + self.autre_rencontre)

    def test_detacher_la_rencontre_la_repousse(self):
        agenda = self._agenda(calendar_event_id=self.rencontre.id)
        with self._espion() as espion:
            agenda.calendar_event_id = False
        self.assertEqual(self._rencontres_vues(espion), self.rencontre)

    # -- ce qui éteint le lien sans le détacher ----------------------------

    def test_annuler_l_odj_repousse_la_rencontre(self):
        agenda = self._agenda(calendar_event_id=self.rencontre.id)
        with self._espion() as espion:
            agenda.state = 'cancelled'
        self.assertEqual(self._rencontres_vues(espion), self.rencontre)

    def test_archiver_l_odj_repousse_la_rencontre(self):
        agenda = self._agenda(calendar_event_id=self.rencontre.id)
        with self._espion() as espion:
            agenda.active = False
        self.assertEqual(self._rencontres_vues(espion), self.rencontre)

    def test_effacer_l_odj_repousse_la_rencontre(self):
        agenda = self._agenda(calendar_event_id=self.rencontre.id)
        with self._espion() as espion:
            agenda.unlink()
        self.assertEqual(self._rencontres_vues(espion), self.rencontre)

    # -- ce qui ne doit RIEN déclencher ------------------------------------

    def test_renommer_l_odj_ne_repousse_rien(self):
        """Une poussée CalDAV par frappe au clavier, non."""
        agenda = self._agenda(calendar_event_id=self.rencontre.id)
        with self._espion() as espion:
            agenda.name = 'Un autre titre'
        espion.assert_not_called()

    def test_confirmer_un_odj_ne_repousse_rien(self):
        """Brouillon vers confirmé n'annule rien : le lien est le même.

        ⚠️ C'est la transition la plus courante de toutes. Y répondre par une
        écriture CalDAV reposerait un VEVENT identique à chaque confirmation.
        """
        agenda = self._agenda(calendar_event_id=self.rencontre.id)
        with self._espion() as espion:
            agenda.state = 'confirmed'
        espion.assert_not_called()

    def test_desannuler_un_odj_le_repousse(self):
        """L'autre sens du franchissement : le lien revient, il faut le dire."""
        agenda = self._agenda(calendar_event_id=self.rencontre.id)
        agenda.with_context(skip_nc_sync=True).state = 'cancelled'
        with self._espion() as espion:
            agenda.state = 'draft'
        self.assertEqual(self._rencontres_vues(espion), self.rencontre)

    def test_skip_nc_sync_coupe_le_declencheur(self):
        agenda = self._agenda(calendar_event_id=self.rencontre.id)
        with self._espion() as espion:
            agenda.with_context(skip_nc_sync=True).state = 'cancelled'
        espion.assert_not_called()

    # -- le lien mou, et la panne ------------------------------------------

    def test_un_modele_sans_le_point_d_entree_ne_leve_pas(self):
        """`bf_meeting` tourne chez des locataires sans synchronisation Nextcloud."""
        agenda = self._agenda()
        # Un modèle quelconque qui n'a PAS la méthode : un contact créé ici,
        # pour ne pas dépendre de ce que la base contient.
        sans_methode = self.env['res.partner'].create(
            {'name': 'Contact essai (sans point d\'entrée)'})
        agenda._bf_pousser_lien_nc(sans_methode)

    def test_une_poussee_en_echec_n_empeche_pas_d_enregistrer(self):
        """⚠️ Le module de synchro journalise déjà et son cron repassera."""
        agenda = self._agenda()

        def boum(self):
            raise ValueError('CalDAV muet')

        with patch.object(type(self.env['calendar.event']),
                          '_bf_nc_pousser_url', boum):
            agenda.calendar_event_id = self.rencontre
        self.assertEqual(agenda.calendar_event_id, self.rencontre,
                         "l'ordre du jour est enregistré quand même")
