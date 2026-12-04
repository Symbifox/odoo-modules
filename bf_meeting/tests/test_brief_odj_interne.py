# -*- coding: utf-8 -*-
"""L'invitation interne dit ce qu'il faut préparer (3.75.0).

Ce qui manquait à l'invitation d'un collègue n'était pas un lien de plus. Un
lien demande d'ouvrir quelque chose; une consigne de préparation se lit dans le
courriel. Le bloc porte les objectifs, le contexte et la préparation de l'ordre
du jour, et **seulement ce qui est rempli**.

⚠️ Il porte du contexte de PROJET : il ne doit jamais atteindre un externe. La
porte est la même que celle du lien, par `_bf_agenda_lisible`, et les essais la
remesurent ici plutôt que de la supposer partagée.
"""

from datetime import timedelta

from markupsafe import Markup

from odoo import fields
from odoo.tests import TransactionCase, tagged


@tagged('post_install', '-at_install')
class TestBriefOdjInterne(TransactionCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.env = cls.env(context=dict(
            cls.env.context, tracking_disable=True, skip_auto_refine=True,
            mail_create_nolog=True))
        Users = cls.env['res.users'].with_context(no_reset_password=True)
        cls.collegue = Users.create({
            'name': 'Collègue brief essai',
            'login': 'essai.brief.collegue@test.invalid',
            'email': 'essai.brief.collegue@test.invalid',
        })
        cls.organisateur = Users.create({
            'name': 'Organisateur brief essai',
            'login': 'essai.brief.orga@test.invalid',
            'email': 'essai.brief.orga@test.invalid',
        })
        cls.externe = cls.env['res.partner'].create({
            'name': 'Client brief essai',
            'email': 'client.brief.essai@ailleurs.invalid',
        })
        cls.projet = cls.env['project.project'].create(
            {'name': 'Projet brief essai'})
        cls.quand = fields.Datetime.now() + timedelta(days=4)

    def _rencontre(self, invites=None):
        return self.env['calendar.event'].with_context(
            no_mail_to_attendees=True, skip_nc_sync=True).create({
                'name': 'Rencontre brief essai',
                'start': self.quand,
                'stop': self.quand + timedelta(hours=1),
                'user_id': self.organisateur.id,
                'partner_ids': [(6, 0, (
                    invites if invites is not None
                    else self.organisateur.partner_id + self.collegue.partner_id).ids)],
            })

    def _odj(self, event, **vals):
        base = {
            'name': "OdJ brief essai",
            'project_id': self.projet.id,
            'date': self.quand,
            'calendar_event_id': event.id,
        }
        base.update(vals)
        return self.env['meeting.agenda'].with_context(skip_nc_sync=True).create(base)

    # -- ce que le bloc contient -------------------------------------------

    def test_sans_ordre_du_jour_aucun_bloc(self):
        self.assertFalse(self._rencontre()._bf_agenda_brief_html())

    def test_un_ordre_du_jour_vide_ne_donne_aucun_bloc(self):
        """Un titre « Préparation » suivi de rien serait pire que rien."""
        event = self._rencontre()
        self._odj(event)
        self.assertFalse(event._bf_agenda_brief_html())

    def test_les_trois_morceaux_paraissent_quand_ils_sont_remplis(self):
        event = self._rencontre()
        self._odj(event,
                  objectives="Trancher le budget\nFixer la date",
                  context_html='<p>Le devis a changé deux fois.</p>',
                  preparation_html='<p>Relire le devis v3.</p>')
        bloc = event._bf_agenda_brief_html()
        self.assertTrue(bloc)
        for attendu in ('Objectifs', 'Trancher le budget', 'Fixer la date',
                        'Contexte', 'Le devis a changé deux fois.',
                        'Préparation', 'Relire le devis v3.'):
            self.assertIn(attendu, bloc)

    def test_seuls_les_morceaux_remplis_paraissent(self):
        event = self._rencontre()
        self._odj(event, preparation_html='<p>Relire le devis.</p>')
        bloc = event._bf_agenda_brief_html()
        self.assertIn('Préparation', bloc)
        self.assertNotIn('Objectifs', bloc)
        self.assertNotIn('Contexte', bloc)

    def test_un_html_vide_d_editeur_ne_compte_pas(self):
        """⚠️ L'éditeur d'Odoo laisse `<p><br></p>` : ce n'est pas du contenu."""
        event = self._rencontre()
        self._odj(event, context_html='<p><br></p>',
                  preparation_html='<p>  </p>')
        self.assertFalse(event._bf_agenda_brief_html())

    def test_les_retours_a_la_ligne_des_objectifs_sont_rendus(self):
        event = self._rencontre()
        self._odj(event, objectives="Un\nDeux")
        self.assertIn('Un<br/>Deux', event._bf_agenda_brief_html())

    def test_les_objectifs_sont_echappes(self):
        """`objectives` est du texte brut : il ne doit pas injecter de balise."""
        event = self._rencontre()
        self._odj(event, objectives='<script>alert(1)</script> & co')
        bloc = event._bf_agenda_brief_html()
        self.assertNotIn('<script>', bloc)
        self.assertIn('&lt;script&gt;', bloc)
        self.assertIn('&amp; co', bloc)

    def test_le_bloc_est_du_markup(self):
        event = self._rencontre()
        self._odj(event, preparation_html='<p>Relire.</p>')
        self.assertIsInstance(event._bf_agenda_brief_html(), Markup)

    # -- la porte ----------------------------------------------------------

    def test_un_invite_externe_coupe_le_bloc_du_message_unique(self):
        """🔴 Le bloc porte du contexte de projet : jamais chez un externe."""
        event = self._rencontre(
            invites=self.organisateur.partner_id + self.externe)
        self._odj(event, preparation_html='<p>Relire le devis interne.</p>')
        self.assertFalse(event._bf_agenda_brief_html())

    def test_mais_un_collegue_nomme_le_recoit_quand_meme(self):
        """Surface par destinataire : la porte du partenaire, comme le lien."""
        event = self._rencontre(
            invites=self.organisateur.partner_id + self.externe
            + self.collegue.partner_id)
        self._odj(event, preparation_html='<p>Relire le devis interne.</p>')
        self.assertFalse(event._bf_agenda_brief_html())
        self.assertTrue(event._bf_agenda_brief_html(self.collegue.partner_id))
        self.assertFalse(event._bf_agenda_brief_html(self.externe))

    def test_un_ordre_du_jour_annule_ne_donne_aucun_bloc(self):
        event = self._rencontre()
        odj = self._odj(event, preparation_html='<p>Relire.</p>')
        odj.with_context(skip_nc_sync=True).state = 'cancelled'
        event.invalidate_recordset()
        self.assertFalse(event._bf_agenda_brief_html())

    def test_sans_acces_aux_ordres_du_jour_le_bloc_tombe_sans_lever(self):
        """🔴 Une lecture sur un modèle sans ACL LÈVE : la garde est le sujet."""
        sans_rencontres = self.env['res.users'].with_context(
            no_reset_password=True).create({
                'name': 'Interne sans Rencontres essai',
                'login': 'essai.brief.sans@test.invalid',
                'email': 'essai.brief.sans@test.invalid',
                'groups_id': [(6, 0, self.env.ref('base.group_user').ids)],
            })
        event = self._rencontre()
        self._odj(event, preparation_html='<p>Relire.</p>')
        self.env.invalidate_all()
        vu = event.with_user(sans_rencontres)
        self.assertFalse(vu._bf_agenda_brief_html(),
                         "aucun bloc, et surtout aucune levée")

    # -- la porte est bien PARTAGÉE avec le lien ---------------------------

    def test_la_porte_est_la_meme_que_celle_du_lien(self):
        """Une seule décision : si le lien paraît, le bloc peut paraître."""
        event = self._rencontre()
        self._odj(event, preparation_html='<p>Relire.</p>')
        self.assertTrue(bool(event._bf_agenda_link())
                        == bool(event._bf_agenda_brief_html()))
        externe = self._rencontre(
            invites=self.organisateur.partner_id + self.externe)
        self._odj(externe, preparation_html='<p>Relire.</p>')
        self.assertTrue(bool(externe._bf_agenda_link())
                        == bool(externe._bf_agenda_brief_html()))
