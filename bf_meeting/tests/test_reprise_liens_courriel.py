"""Une base passée par la 72.2 reçoit quand même les liens de la 77.0.

La 18.0.3.72.2 a retiré le bloc des sujets du courriel de compte rendu, traductions
comprises. La 18.0.3.77.0 exigeait encore l'ancre des points de sujets dans chaque
traduction : sur une base passée par la 72.2, elle laissait la traduction du compte
rendu sans liens ni lien de visio, et le lien de visio restait au lieu partout.

Ce que ces essais gardent :

* la 77.0 récrit une traduction qui n'a plus de sujets ;
* la 77.5 reprend la 77.0 là où celle-ci a été sautée, et seulement là ;
* au PDF, un lien dont le texte n'est pas l'adresse garde son adresse : le courriel
  ne recopie plus les sujets, le PDF est le seul endroit où elle reste.
"""

import importlib.util
from pathlib import Path

from odoo.tests import TransactionCase, tagged

MIGRATIONS = Path(__file__).resolve().parent.parent / 'migrations'
VISIO = 'https://visio.exemple.test/salle-essai'


def _charger(version, nom):
    spec = importlib.util.spec_from_file_location(
        nom, MIGRATIONS / version / 'post-migrate.py')
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@tagged('post_install', '-at_install')
class TestRepriseLiensCourriel(TransactionCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.m770 = _charger('18.0.3.77.0', 'bf_meeting_mig_3_77_0_essai')
        cls.m775 = _charger('18.0.3.77.5', 'bf_meeting_mig_3_77_5_essai')
        cls.m820 = _charger('18.0.3.82.0', 'bf_meeting_mig_3_82_0_essai')
        cls.gabarit = cls.env.ref('bf_meeting.meeting_report_mail_template')

    def _corps_d_avant_77_0(self):
        """Le corps source, ramené à ce qu'une base passée par la 72.2 portait."""
        self.env.cr.execute("SELECT body_html ->> 'en_US' FROM mail_template WHERE id = %s",
                            [self.gabarit.id])
        # La 82.0 a récrit ce bloc depuis : revenir à sa forme d'avant.
        corps = self.m820.defaire(self.env.cr.fetchone()[0],
                                  'bf_meeting.meeting_report_mail_template', 'en_US')
        bloc = self.m770.BLOC_VISIO % self.m770.libelle_visio('en_US')
        self.assertEqual(corps.count(bloc), 1, "la source doit porter le lien de visio")
        corps = corps.replace(bloc, '')
        for ancien, nouveau in (self.m770.LIEU, self.m770.RESUME):
            self.assertEqual(corps.count(nouveau), 1)
            corps = corps.replace(nouveau, ancien)
        self.assertNotIn(self.m770.MARQUEUR, corps)
        self.assertNotIn(self.m770.POINTS[0], corps, "la source n'a plus les sujets")
        return corps

    def _poser_fr(self, corps):
        self.env.cr.execute(
            "UPDATE mail_template SET body_html = jsonb_set(body_html, '{fr_CA}', to_jsonb(%s::text)) "
            "WHERE id = %s", [corps, self.gabarit.id])
        self.gabarit.invalidate_recordset(['body_html'])

    def _etat_d_avant_77_0(self, cr):
        """L'adresse au lieu, rien au lien de visio : posé en SQL, parce que le code
        d'aujourd'hui range déjà l'adresse au lien de visio à la création."""
        self.env.flush_all()
        self.env.cr.execute("UPDATE meeting_record SET location = %s, videocall_location = NULL "
                            "WHERE id = %s", [VISIO, cr.id])
        self.env.invalidate_all()

    def _lire_fr(self):
        self.env.cr.execute("SELECT body_html ->> 'fr_CA' FROM mail_template WHERE id = %s",
                            [self.gabarit.id])
        return self.env.cr.fetchone()[0]

    def test_la_77_0_recrit_une_traduction_sans_sujets(self):
        corps = self._corps_d_avant_77_0()
        neuf = self.m770.rewrite_body(
            corps, self.m770.TEMPLATES['bf_meeting.meeting_report_mail_template'], 'fr_CA', True)
        self.assertIsNotNone(neuf, "une traduction sans sujets ne doit plus être laissée")
        self.assertIn('Lien de visio :', neuf)
        self.assertIn(self.m770.LIEU[1], neuf)
        self.assertIn(self.m770.RESUME[1], neuf)

    def test_la_77_0_laisse_encore_des_points_en_double(self):
        """L'ancre devient facultative, pas indifférente : deux fois, on n'y touche pas."""
        corps = self._corps_d_avant_77_0() + self.m770.POINTS[0] * 2
        self.assertIsNone(self.m770.rewrite_body(
            corps, self.m770.TEMPLATES['bf_meeting.meeting_report_mail_template'], 'fr_CA', True))

    def test_la_77_5_reprend_la_77_0_sautee(self):
        self._poser_fr(self._corps_d_avant_77_0())
        cr = self.env['meeting.record'].create({
            'name': 'Visio à sortir du lieu', 'date': '2026-11-04 18:30:00',
            'meeting_type': 'video'})
        self._etat_d_avant_77_0(cr)

        self.m775.reprendre_77_0(self.env)
        corps = self._lire_fr()
        self.assertIn(self.m770.MARQUEUR, corps)
        self.assertIn('Lien de visio :', corps)
        cr.invalidate_recordset()
        self.assertFalse(cr.location)
        self.assertEqual(cr.videocall_location, VISIO)

    def test_la_77_5_ne_rejoue_rien_la_ou_la_77_0_a_joue(self):
        """Toutes les traductions portent le marqueur : aucun lieu ne bouge."""
        self.env.cr.execute(
            "SELECT count(*) FROM mail_template, jsonb_each_text(body_html) AS j(k, v) "
            "WHERE id IN %s AND k <> 'en_US' AND strpos(v, %s) = 0",
            [tuple(self.env.ref(x).id for x in self.m770.TEMPLATES), self.m770.MARQUEUR])
        if self.env.cr.fetchone()[0]:
            self.skipTest("une traduction de cette base n'a pas encore été récrite")
        cr = self.env['meeting.record'].create({
            'name': 'Lieu laissé tel quel', 'date': '2026-11-04 18:30:00',
            'meeting_type': 'video'})
        self._etat_d_avant_77_0(cr)
        self.m775.reprendre_77_0(self.env)
        cr.invalidate_recordset()
        self.assertEqual(cr.location, VISIO)
        self.assertFalse(cr.videocall_location)

    def test_un_lien_nomme_garde_son_adresse_au_pdf(self):
        Record = self.env['meeting.record']
        points = Record._bf_points_de_html(
            '<ul><li>Voir <a href="https://exemple.test/doc?a=1&amp;b=2">le document</a></li>'
            '<li><a href="https://exemple.test/x">https://exemple.test/x</a></li>'
            '<li><a href="mailto:qui@exemple.test">écrire</a></li></ul>')
        self.assertEqual(points, [
            'Voir le document (https://exemple.test/doc?a=1&b=2)',
            'https://exemple.test/x',
            'écrire',
        ])
        rendu = str(Record._bf_linkify(points[0]))
        self.assertIn('href="https://exemple.test/doc?a=1&amp;b=2"', rendu)
        self.assertIn('le document (<a', rendu)
        self.assertTrue(rendu.endswith('</a>)'), rendu)
