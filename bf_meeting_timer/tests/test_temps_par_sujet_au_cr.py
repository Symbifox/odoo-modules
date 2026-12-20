"""Le temps par sujet au compte rendu : formulaire, PDF et courriel.

Ce que ces essais gardent :
* rien tant que la course de l'ordre du jour n'est pas terminée ; rien sans ordre du jour ;
* le même rendu (prévu contre réel, en barres) au formulaire, au PDF et au courriel,
  dans la langue de l'usager au formulaire et dans la langue d'envoi ailleurs ;
* un sujet jamais abordé, sauté ou repris est dit ; un dépassement est en rouge ;
* le nom d'un sujet, saisi par un humain, est échappé sur les trois surfaces ;
* au courriel, la section suit le temps de parole et ne dépend pas de son interrupteur.
"""

from freezegun import freeze_time

from odoo import Command
from odoo.tests import TransactionCase, tagged

ROUGE = '#B42318'


@tagged('post_install', '-at_install')
class TestTempsParSujetAuCompteRendu(TransactionCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        for code in ('fr_CA', 'en_CA'):
            cls.env['res.lang']._activate_lang(code)
        cls.env['ir.module.module']._load_module_terms(
            ['bf_meeting', 'bf_meeting_timer'], ['fr_CA'], overwrite=True)
        cls.env = cls.env(context=dict(cls.env.context, skip_auto_refine=True))
        cls.projet = cls.env['project.project'].create({'name': 'Projet Chrono CR'})

    def _odj(self, lang='fr_CA', nom_a='Sujet A'):
        return self.env['meeting.agenda'].create({
            'name': 'OdJ chronométré', 'project_id': self.projet.id,
            'date': '2026-09-21 18:00:00', 'duration_planned': 35, 'lang': lang,
            'topic_ids': [
                Command.create({'sequence': 10, 'name': nom_a, 'duration_planned': 10}),
                Command.create({'sequence': 20, 'name': 'Sujet B', 'duration_planned': 20}),
                Command.create({'sequence': 30, 'name': 'Sujet C', 'duration_planned': 5}),
            ],
        })

    def _cr(self, odj, lang='fr_CA', courir=True):
        if courir:
            with freeze_time('2026-09-21 18:00:00') as horloge:
                odj.action_timer_start()
                horloge.move_to('2026-09-21 18:12:00')   # A : 12 min sur 10, dépassé
                odj.action_timer_split()
                horloge.move_to('2026-09-21 18:20:00')   # B : 8 min sur 20
                odj.action_timer_stop()                  # C : jamais abordé
        cr = self.env['meeting.record'].create({
            'name': 'CR chronométré', 'date': '2026-09-21 18:00:00', 'duration_minutes': 20,
            'project_id': self.projet.id, 'lang': lang,
        })
        odj.meeting_record_id = cr
        return cr

    def _pdf(self, cr):
        return self.env['ir.actions.report']._render_qweb_html(
            'bf_meeting.action_report_meeting_record', cr.ids)[0].decode()

    def _courriel(self, cr, lang):
        template = self.env.ref('bf_meeting.meeting_report_mail_template')
        return str(template.with_context(lang=lang)._render_field('body_html', cr.ids)[cr.id])

    def test_rien_sans_course_terminee(self):
        odj = self._odj()
        cr = self._cr(odj, courir=False)
        self.assertFalse(cr.timer_topics_html)
        with freeze_time('2026-09-21 18:00:00'):
            odj.action_timer_start()
        self.assertEqual(odj.timer_state, 'running')
        cr.invalidate_recordset(['timer_topics_html'])
        self.assertFalse(cr.timer_topics_html)
        self.assertNotIn('bf-timer-topics', self._courriel(cr, 'fr_CA'))
        sans_odj = self.env['meeting.record'].create({'name': 'CR sans OdJ', 'project_id': self.projet.id})
        self.assertFalse(sans_odj.timer_topics_html)

    def test_formulaire(self):
        cr = self._cr(self._odj(lang='en_CA'), lang='en_CA')
        self.assertEqual(cr.agenda_id.timer_state, 'done')
        html = str(cr.with_context(lang='fr_CA').timer_topics_html)
        # Langue de l'usager au formulaire, même pour un compte rendu anglais.
        self.assertIn('Sujet', html)
        self.assertIn('Écart', html)
        self.assertIn('non abordé', html)
        self.assertIn('+2 min', html)
        self.assertIn('-12 min', html)
        self.assertIn(ROUGE, html)
        self.assertIn('Total : 20 min courues, 35 min prévues', html)
        arch = self.env['meeting.record'].get_views([(False, 'form')])['views']['form']['arch']
        self.assertIn('name="timer_topics"', arch)

    def test_pdf_dans_la_langue_d_envoi(self):
        pdf = self._pdf(self._cr(self._odj(lang='en_CA'), lang='en_CA'))
        self.assertIn('Time per agenda topic', pdf)
        self.assertIn('bf-timer-topics', pdf)
        self.assertIn('not covered', pdf)
        self.assertNotIn('non abordé', pdf)
        pdf_fr = self._pdf(self._cr(self._odj(), lang='fr_CA'))
        self.assertIn("Temps par sujet de l'ordre du jour", pdf_fr.replace('&#39;', "'"))
        self.assertIn('non abordé', pdf_fr)

    def test_courriel(self):
        self.env.company.meeting_speaking_time_in_report = False
        cr = self._cr(self._odj())
        corps = self._courriel(cr, 'fr_CA')
        # Sans temps de parole (interrupteur décoché), la section est là quand même.
        self.assertNotIn('bf-speaking-time', corps)
        self.assertIn('bf-timer-topics', corps)
        self.assertIn('Temps par sujet', corps)
        self.assertIn('12 sur 10 min (+2 min)', corps)
        # Une carte par sujet, pas un tableau à colonnes.
        section = corps[corps.index('bf-timer-topics'):]
        self.assertNotIn('<th', section[:section.index('Total')])
        # Avant les documents et la formule de fin.
        self.assertLess(corps.index('bf-timer-topics'), corps.index('Kind regards') if 'Kind regards' in corps
                        else len(corps))

    def test_courriel_apres_le_temps_de_parole(self):
        self.env.company.meeting_speaking_time_in_report = True
        odj = self._odj()
        cr = self._cr(odj)
        cr.verbatim = "**[00:00] Alice:** Bonjour.\n\n**[00:05] Bruno:** Salut.\n"
        corps = self._courriel(cr, 'fr_CA')
        self.assertLess(corps.index('bf-speaking-time'), corps.index('bf-timer-topics'))

    def test_noms_de_sujet_echappes(self):
        piege = '<img src=x onerror=alert(1)> & </td></table><script>%(e)s{{ 1 }}'
        cr = self._cr(self._odj(nom_a=piege))
        for html in (str(cr.timer_topics_html), self._courriel(cr, 'fr_CA'), self._pdf(cr)):
            self.assertNotIn('<img src=x', html)
            self.assertNotIn('<script>%(e)s', html)
            self.assertIn('&lt;img src=x onerror=alert(1)&gt;', html)

    def test_passages_et_saute(self):
        odj = self._odj()
        a, b, c = odj.topic_ids.sorted('sequence')
        with freeze_time('2026-09-21 18:00:00') as horloge:
            odj.action_timer_start()                 # A
            horloge.move_to('2026-09-21 18:05:00')
            odj.action_timer_split()                 # B
            horloge.move_to('2026-09-21 18:10:00')
            odj.action_timer_goto(a.id)              # A, second passage (plus de 90 s après)
            horloge.move_to('2026-09-21 18:15:00')
            odj.action_timer_split()                 # C
            horloge.move_to('2026-09-21 18:16:00')
            odj.action_timer_skip()                  # C sauté : dernier sujet, la course finit
        self.assertEqual(odj.timer_state, 'done')
        self.assertEqual(a.timer_visits, 2)
        self.assertEqual(c.timer_state, 'skipped')
        cr = self._cr(odj, courir=False)
        html = str(cr.with_context(lang='fr_CA').timer_topics_html)
        self.assertIn('2 passages', html)
        self.assertIn('sauté', html)
        self.assertNotIn('non abordé', html)
