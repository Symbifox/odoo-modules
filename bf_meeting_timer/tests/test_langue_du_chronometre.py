# -*- coding: utf-8 -*-
"""Le chronomètre parle la langue de qui le regarde.

La source est anglaise depuis 18.0.1.6.0 ; le français vit dans `i18n/fr_CA.po`.
Sans ces essais, un `fr_CA.po` vidé passerait au vert : les autres essais lisent
la source. Le français que la montée a déjà rangé en base est donc effacé, puis
le catalogue livré rechargé : c'est lui que les essais mesurent.

Les essais épinglent fr_CA et en_CA, qu'ils activent : selon la base, en_US est
absente ou seule.
"""

from freezegun import freeze_time

from odoo import Command
from odoo.exceptions import UserError
from odoo.tests import TransactionCase, tagged
from odoo.tools.translate import code_translations

MODULE = 'bf_meeting_timer'


@tagged('post_install', '-at_install')
class TestLangueDuChronometre(TransactionCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        for code in ('fr_CA', 'en_CA'):
            cls.env['res.lang']._activate_lang(code)
        cr = cls.env.cr
        cr.execute(
            """UPDATE ir_model_fields f SET field_description = field_description - 'fr_CA'
                 FROM ir_model_data d
                WHERE d.model = 'ir.model.fields' AND d.res_id = f.id AND d.module = %s""",
            [MODULE])
        cr.execute(
            """UPDATE ir_model_fields_selection s SET name = s.name - 'fr_CA'
                 FROM ir_model_data d
                WHERE d.model = 'ir.model.fields.selection' AND d.res_id = s.id
                  AND d.module = %s""",
            [MODULE])
        cls.env.invalidate_all()
        cls.env['ir.module.module']._load_module_terms([MODULE], ['fr_CA'], overwrite=True)
        cls.env.invalidate_all()
        cls.projet = cls.env['project.project'].create({'name': 'Projet Chrono Langues'})

    def _agenda(self, lang):
        return self.env['meeting.agenda'].with_context(
            skip_auto_refine=True, lang=lang).create({
                'name': 'OdJ des langues', 'project_id': self.projet.id,
                'date': '2026-09-21 18:00:00', 'duration_planned': 30,
                'topic_ids': [
                    Command.create({'sequence': 10, 'name': 'Sujet A', 'duration_planned': 10}),
                    Command.create({'sequence': 20, 'name': 'Sujet B', 'duration_planned': 20}),
                ],
            })

    def _libelle(self, model, field, lang):
        return self.env['ir.model.fields'].with_context(lang=lang)._get(
            model, field).field_description

    def test_le_reglage_de_la_fiche_societe(self):
        """Ce que la vidéo de bf_survey_certificate a montré en français à un anglophone."""
        self.assertEqual(self._libelle('res.company', 'meeting_notes_layout', 'en_CA'),
                         'Live notes')
        self.assertEqual(self._libelle('res.company', 'meeting_notes_layout', 'fr_CA'),
                         'Notes en direct')
        self.assertEqual(self._libelle('res.company', 'meeting_timer_placement', 'fr_CA'),
                         'Place du chronomètre de rencontre')
        champ = self.env['res.company']._fields['meeting_notes_layout']
        fr = dict(champ._description_selection(self.env(context={'lang': 'fr_CA'})))
        en = dict(champ._description_selection(self.env(context={'lang': 'en_CA'})))
        self.assertEqual(fr['split'], 'Par sujet, en trois volets')
        self.assertEqual(en['split'], 'By topic, in three panes')
        champ = self.env['res.company']._fields['meeting_timer_placement']
        fr = dict(champ._description_selection(self.env(context={'lang': 'fr_CA'})))
        self.assertEqual(fr['above'], 'Au-dessus des onglets')

    def test_les_etats_du_chronometre(self):
        champ = self.env['meeting.agenda.topic']._fields['timer_state']
        fr = dict(champ._description_selection(self.env(context={'lang': 'fr_CA'})))
        en = dict(champ._description_selection(self.env(context={'lang': 'en_CA'})))
        self.assertEqual((fr['done'], fr['skipped']), ('Fait', 'Sauté'))
        self.assertEqual((en['done'], en['skipped']), ('Done', 'Skipped'))

    def test_le_recapitulatif_suit_la_langue_de_qui_termine(self):
        for lang, attendus, absents in (
            ('fr_CA', ('min courues', 'non abordé'), ('min run', 'not covered')),
            ('en_CA', ('min run', 'not covered'), ('min courues', 'non abordé')),
        ):
            with self.subTest(lang=lang):
                agenda = self._agenda(lang)
                with freeze_time('2026-09-21 18:00:00') as horloge:
                    agenda.action_timer_start()
                    horloge.move_to('2026-09-21 18:12:00')
                    agenda.action_timer_stop()
                corps = ' '.join(agenda.message_ids.mapped(lambda m: str(m.body or '')))
                for mot in attendus:
                    self.assertIn(mot, corps)
                for mot in absents:
                    self.assertNotIn(mot, corps)

    def test_le_refus_parle_la_langue_de_l_usager(self):
        for lang, attendu in (('fr_CA', "Le chronomètre n'avance pas."),
                              ('en_CA', 'The timer is not running.')):
            with self.subTest(lang=lang), self.assertRaises(UserError) as refus:
                self._agenda(lang).action_timer_pause()
            self.assertEqual(str(refus.exception), attendu)

    def test_le_panneau_a_son_francais(self):
        """Les textes du panneau (JS et gabarits OWL) sont servis au navigateur
        par le catalogue du module : un texte qui en manque reste anglais."""
        code_translations.python_translations.clear()
        code_translations.web_translations.clear()
        messages = code_translations.get_web_translations(MODULE, 'fr_CA')['messages']
        servis = {m['id']: m['string'] for m in messages}
        self.assertEqual(servis.get('Clear the timer'), 'Effacer le chronomètre')
        self.assertEqual(servis.get('Next topic'), 'Sujet suivant')
        self.assertEqual(servis.get('Topic currently on the timer'),
                         'Sujet en cours au chronomètre')
        self.assertEqual(servis.get('visit %s'), '%se passage')

    def test_aucun_autre_module_ne_traduit_nos_textes_autrement(self):
        """Le client web fond les traductions JS de TOUS les modules installés en un
        seul dictionnaire : un msgid identique, porté par un autre module avec un autre
        français, se départage à l'ordre de chargement. « Planned » de mail donnait
        « Planifié » dans l'en-tête du panneau, « Open » donnait « Ouvert » sur un
        bouton. Chaque texte du panneau doit avoir un anglais propre au module, ou le
        même français que tous les autres modules qui le portent."""
        code_translations.web_translations.clear()
        miens = {m['id']: m['string'] for m in
                 code_translations.get_web_translations(MODULE, 'fr_CA')['messages']}
        autres = self.env['ir.module.module'].search(
            [('state', '=', 'installed'), ('name', '!=', MODULE)]).mapped('name')
        conflits = []
        for mod in autres:
            for m in code_translations.get_web_translations(mod, 'fr_CA')['messages']:
                if m['id'] in miens and m['string'] and m['string'] != miens[m['id']]:
                    conflits.append(f"{m['id']!r} : {miens[m['id']]!r} ici, {m['string']!r} dans {mod}")
        self.assertFalse(conflits, "\n".join(sorted(conflits)))
