"""Temps de parole EXACT d'un compte rendu.

Le processeur de rencontres envoie les segments de parole (locuteur, début, fin) qui ont
produit le verbatim. Ce que ces essais gardent :
* le temps et la plus longue intervention viennent des segments (chevauchements d'une
  même voix comptés une fois), les questions du texte, jointes par le nom (casse et
  accents ignorés) ;
* un verbatim renommé après coup, en tout ou en partie, revient au calcul approché ;
* une valeur mal formée (écrite par RPC) est refusée en entier, sans rien faire tomber ;
* le pied du tableau dit « exact », et ne parle plus de voix confondues quand les
  segments viennent d'une piste par participant (greffier).
"""

import json

from odoo.tests import TransactionCase, tagged

from odoo.addons.bf_meeting.models import speaking_time as st

VERBATIM = """**[00:00] Alice Exemple:** Bonjour à tous, on commence ?

**[00:20] Bruno Essai:** Oui. Allons-y.

**[00:30] Alice Exemple:** Parfait. Une question ? Deux questions ?
"""


def segments(*segs, source='diarization', version=1):
    return json.dumps({'version': version, 'source': source, 'segments': [list(s) for s in segs]})


SEGMENTS = segments(
    ('Alice Exemple', 0.0, 12.0),
    ('Alice Exemple', 12.5, 18.0),   # même intervention : personne ne parle entre les deux
    ('Bruno Essai', 20.0, 24.0),
    ('Alice Exemple', 30.0, 40.0),
    ('Alice Exemple', 35.0, 41.0),   # chevauche le précédent : compté une fois
)


@tagged('post_install', '-at_install')
class TestTempsExact(TransactionCase):

    def test_calcul_exact(self):
        stats = st.exact(SEGMENTS, VERBATIM)
        self.assertEqual(stats['source'], 'exact')
        self.assertEqual(stats['origin'], 'diarization')
        par_nom = {s['name']: s for s in stats['speakers']}
        alice, bruno = par_nom['Alice Exemple'], par_nom['Bruno Essai']
        # 12 + 5,5 + union(30-40, 35-41) = 11 → 28,5 s.
        self.assertEqual(alice['seconds'], 28.5)
        self.assertEqual(bruno['seconds'], 4.0)
        self.assertEqual(alice['turns'], 2)
        self.assertEqual(bruno['turns'], 1)
        # Plus longue intervention : sa parole de 0 à 18 s, sans la pause de 12 à 12,5 s.
        self.assertEqual(alice['longest_s'], 17.5)
        self.assertLessEqual(alice['longest_s'], alice['seconds'])
        # Questions : lues dans le texte (« commence ? », « question ? », « questions ? »).
        self.assertEqual(alice['questions'], 3)
        self.assertEqual(bruno['questions'], 0)
        self.assertAlmostEqual(alice['share'] + bruno['share'], 100.0, delta=0.2)
        self.assertEqual([s['name'] for s in stats['speakers']], ['Alice Exemple', 'Bruno Essai'])
        self.assertEqual(stats['turns'], 3)
        self.assertEqual(stats['untimed_turns'], 0)

    def test_noms_joints_sans_casse_ni_accents(self):
        segs = segments(('alice exemple', 0, 10), ('BRUNO ESSAI', 20, 24), ('Alice Exemple', 30, 40))
        stats = st.exact(segs, VERBATIM)
        self.assertIsNotNone(stats)
        verbatim = VERBATIM.replace('Bruno Essai', 'Brunô Essai')
        self.assertIsNotNone(st.exact(segs, verbatim))

    def test_verbatim_renomme_revient_a_l_approche(self):
        # Renommé en entier.
        self.assertIsNone(st.exact(SEGMENTS, VERBATIM.replace('Bruno Essai', 'Bruno Corrigé')))
        # Renommé en partie : un tour d'Alice donné à quelqu'un d'autre.
        partiel = VERBATIM.replace('**[00:30] Alice Exemple:**', '**[00:30] Carole Tierce:**')
        self.assertIsNone(st.exact(SEGMENTS, partiel))

    def test_sans_verbatim_lisible(self):
        # Un verbatim vidé (confidentialité) ne laisse pas de noms ni de temps derrière lui.
        self.assertIsNone(st.exact(SEGMENTS, ''))
        self.assertIsNone(st.exact(SEGMENTS, 'Aucun tour ici.'))

    def test_suite_des_tours_retouchee(self):
        sig = st.signature_tours(VERBATIM)
        self.assertIsNotNone(st.exact(SEGMENTS, VERBATIM, signature=sig))
        # Deux noms échangés partout : même ensemble, autre suite.
        echange = (VERBATIM.replace('Alice Exemple', '@@').replace('Bruno Essai', 'Alice Exemple')
                   .replace('@@', 'Bruno Essai'))
        self.assertIsNone(st.exact(SEGMENTS, echange, signature=sig))
        # Un tour donné à une personne déjà présente : même ensemble, autre suite.
        verbatim = VERBATIM + "\n**[00:50] Bruno Essai:** Encore moi.\n"
        segs = segments(('Alice Exemple', 0, 12), ('Bruno Essai', 20, 24), ('Alice Exemple', 30, 40),
                        ('Bruno Essai', 50, 55))
        sig = st.signature_tours(verbatim)
        self.assertIsNotNone(st.exact(segs, verbatim, signature=sig))
        donne = verbatim.replace('**[00:50] Bruno Essai:**', '**[00:50] Alice Exemple:**')
        self.assertIsNone(st.exact(segs, donne, signature=sig))
        # La fin du premier tour d'Alice coupée et donnée à Bruno, qui parle juste après :
        # même ensemble, même suite repliée (A, B, A), mais un tour de plus.
        coupe = VERBATIM.replace('**[00:20] Bruno Essai:**',
                                 '**[00:15] Bruno Essai:** On commence.\n\n**[00:20] Bruno Essai:**')
        self.assertIsNone(st.exact(SEGMENTS, coupe, signature=st.signature_tours(VERBATIM)))
        # Une frontière déplacée dans le temps aussi.
        decale = VERBATIM.replace('**[00:20] Bruno Essai:**', '**[00:15] Bruno Essai:**')
        self.assertIsNone(st.exact(SEGMENTS, decale, signature=st.signature_tours(VERBATIM)))
        # Une retouche du texte seul garde la suite.
        self.assertIsNotNone(st.exact(segs, verbatim.replace('Encore moi.', 'Encore moi, oui.'),
                                      signature=sig))

    def test_silence_n_allonge_pas_l_intervention(self):
        # Alice parle 1 s, se tait cinq minutes, reparle 1 s : personne entre les deux.
        # Une intervention, deux secondes de parole : ni plus longue que le total, ni
        # gonflée par le silence.
        verbatim = "**[00:00] Alice Exemple:** Un. Deux.\n\n**[06:40] Bruno Essai:** Oui.\n"
        stats = st.exact(segments(('Alice Exemple', 0, 1), ('Alice Exemple', 300, 301),
                                  ('Bruno Essai', 400, 404)), verbatim)
        alice = {s['name']: s for s in stats['speakers']}['Alice Exemple']
        self.assertEqual(alice['seconds'], 2.0)
        self.assertEqual(alice['longest_s'], 2.0)
        self.assertEqual(alice['turns'], 1)
        # Pause courte et chevauchement : la plus longue reste sous le temps total.
        stats = st.exact(segments(('Alice Exemple', 0, 10), ('Alice Exemple', 14, 24),
                                  ('Alice Exemple', 20, 26), ('Bruno Essai', 400, 404)), verbatim)
        alice = {s['name']: s for s in stats['speakers']}['Alice Exemple']
        self.assertEqual(alice['seconds'], 22.0)
        self.assertEqual(alice['longest_s'], 22.0)

    def test_nom_affiche_du_verbatim(self):
        # Le glossaire a corrigé « Francois » au verbatim : c'est cette graphie qu'on montre.
        verbatim = VERBATIM.replace('Bruno Essai', 'François Essai')
        stats = st.exact(segments(('Alice Exemple', 0, 10), ('Francois Essai', 20, 24),
                                  ('Alice Exemple', 30, 40)), verbatim)
        self.assertIn('François Essai', [s['name'] for s in stats['speakers']])

    def test_entrees_hostiles_bornees(self):
        import time
        hostiles = [
            # Au-delà des bornes : refusé avant tout calcul.
            json.dumps({'version': 1, 'source': 'tracks',
                        'segments': [[1, 2, 3]] * 300000}),
            json.dumps({'version': 1, 'source': 'tracks',
                        'segments': [['N%d' % i, i, i + 0.5] for i in range(st.NOMS_MAX + 1)]}),
            # Dans les bornes : le plus lourd admis.
            json.dumps({'version': 1, 'source': 'tracks',
                        'segments': [['Ève Éloïse Ü%d' % (i % 150), i, i + 0.5]
                                     for i in range(st.SEGMENTS_MAX)]}, ensure_ascii=False)[:st.BRUT_MAX],
            json.dumps({'version': 1, 'source': 'tracks',
                        'segments': [['x' * 10000, i, i + 0.5] for i in range(200)]}),
        ]
        for brut in hostiles:
            with self.subTest(taille=len(brut)):
                t0 = time.process_time()
                st.exact(brut, VERBATIM, signature=st.signature_tours(VERBATIM))
                self.assertLess(time.process_time() - t0, 1.0)
        self.assertIsNone(st.lire_segments(hostiles[0]))
        self.assertIsNone(st.lire_segments(hostiles[1]))
        self.assertIsNone(st.lire_segments(hostiles[3]))
        # Un entier hors des flottants : refusé, sans erreur.
        self.assertIsNone(st.lire_segments(
            '{"version": 1, "source": "tracks", "segments": [["A", 0, 1%s]]}' % ('0' * 400)))
        # La borne compte des octets, pas des caractères.
        lourd = json.dumps({'version': 1, 'source': 'tracks',
                            'segments': [['A', 0, 1]], 'x': '€' * (st.BRUT_MAX // 2)}, ensure_ascii=False)
        self.assertLess(len(lourd), st.BRUT_MAX)
        self.assertIsNone(st.lire_segments(lourd))

    def test_valeurs_refusees(self):
        refus = [
            None, '', 'pas du json', '[]', '{}', json.dumps({'version': 2, 'source': 'tracks', 'segments': [['A', 0, 1]]}),
            segments(('A', 0, 1), source='autre'),
            json.dumps({'version': 1, 'source': 'tracks', 'segments': 'A'}),
            json.dumps({'version': 1, 'source': 'tracks', 'segments': []}),
            json.dumps({'version': 1, 'source': 'tracks', 'segments': [['A', 0]]}),
            json.dumps({'version': 1, 'source': 'tracks', 'segments': [[1, 0, 1]]}),
            json.dumps({'version': 1, 'source': 'tracks', 'segments': [['A', '0', 1]]}),
            json.dumps({'version': 1, 'source': 'tracks', 'segments': [['A', True, 1]]}),
            json.dumps({'version': 1, 'source': 'tracks', 'segments': [['A', -1, 1]]}),
            json.dumps({'version': 1, 'source': 'tracks', 'segments': [['A', 0, 1e12]]}),
            '{"version": 1, "source": "tracks", "segments": [["A", 0, NaN]]}',
            '{"version": 1, "source": "tracks", "segments": [["A", 0, Infinity]]}',
            # Rien d'utilisable : vide, à rebours, nom vide ou trop long.
            segments(('A', 5, 5), ('A', 6, 4), ('', 0, 1), ('x' * 81, 0, 1)),
            '[' * 100000,
        ]
        for brut in refus:
            with self.subTest(brut=str(brut)[:60]):
                self.assertIsNone(st.lire_segments(brut))
                self.assertIsNone(st.exact(brut, VERBATIM))

    def test_trop_de_segments(self):
        brut = json.dumps({'version': 1, 'source': 'tracks',
                           'segments': [['A', i, i + 0.5] for i in range(st.SEGMENTS_MAX + 1)]})
        self.assertIsNone(st.lire_segments(brut))

    def test_pistes(self):
        stats = st.exact(segments(('Alice Exemple', 0, 10), ('Bruno Essai', 5, 12),
                                  ('Alice Exemple', 30, 31), source='tracks'), VERBATIM)
        self.assertEqual(stats['origin'], 'tracks')
        # Deux pistes peuvent se chevaucher : chacune garde son temps.
        par_nom = {s['name']: s for s in stats['speakers']}
        self.assertEqual(par_nom['Alice Exemple']['seconds'], 11.0)
        self.assertEqual(par_nom['Bruno Essai']['seconds'], 7.0)

    def test_etiquette_generique(self):
        verbatim = VERBATIM.replace('Bruno Essai', 'Intervenant 2')
        stats = st.exact(segments(('Alice Exemple', 0, 10), ('Intervenant 2', 20, 24),
                                  ('Alice Exemple', 30, 40)), verbatim)
        self.assertEqual(stats['generic_turns'], 1)


@tagged('post_install', '-at_install')
class TestTempsExactAuCompteRendu(TransactionCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        for lang in ('fr_CA', 'en_US'):
            cls.env['res.lang']._activate_lang(lang)
        cls.env['ir.module.module']._load_module_terms(['bf_meeting'], ['fr_CA'], overwrite=True)
        cls.env = cls.env(context=dict(cls.env.context, skip_auto_refine=True))
        cls.env.company.meeting_speaking_time_in_report = True
        cls.project = cls.env['project.project'].create({'name': 'Projet du temps exact'})

    def _cr(self, segs=SEGMENTS, verbatim=VERBATIM, lang='fr_CA'):
        return self.env['meeting.record'].create({
            'name': 'Compte rendu exact', 'project_id': self.project.id, 'lang': lang,
            'verbatim': verbatim, 'speaking_segments_json': segs,
        })

    def test_cree_par_le_processeur(self):
        cr = self._cr()
        self.assertEqual(cr.speaking_time_source, 'exact')
        stats = cr._bf_speaking_stats()
        self.assertEqual(stats['origin'], 'diarization')
        html = str(cr.with_context(lang='fr_CA').speaking_time_html)
        self.assertIn('Exact : mesuré sur les segments de voix', html)
        self.assertIn('Les voix sont reconnues automatiquement', html)
        # Minutes et plus longue intervention affichées (pas le mode « parts seulement »).
        self.assertIn('min', html)
        self.assertIn('0:18', html)

    def test_pistes_sans_voix_confondues(self):
        cr = self._cr(segs=segments(('Alice Exemple', 0, 10), ('Bruno Essai', 20, 24),
                                    ('Alice Exemple', 30, 40), source='tracks'))
        html = str(cr.with_context(lang='fr_CA').speaking_time_html)
        self.assertIn('une piste audio par connexion', html)
        self.assertNotIn('peuvent être confondues', html)
        html_en = str(cr.with_context(lang='en_US').speaking_time_html)
        self.assertIn('one audio track per connection', html_en)

    def test_renommer_le_verbatim_revient_a_l_approche(self):
        cr = self._cr()
        cr.verbatim = VERBATIM.replace('Bruno Essai', 'Bruno Corrigé')
        self.assertEqual(cr.speaking_time_source, 'approx')
        noms = {s['name'] for s in cr._bf_speaking_stats()['speakers']}
        self.assertIn('Bruno Corrigé', noms)

    def test_noms_echanges_au_verbatim_reviennent_a_l_approche(self):
        cr = self._cr()
        self.assertTrue(cr.speaking_turns_sig)
        cr.verbatim = (VERBATIM.replace('Alice Exemple', '@@').replace('Bruno Essai', 'Alice Exemple')
                       .replace('@@', 'Bruno Essai'))
        self.assertEqual(cr.speaking_time_source, 'approx')
        # Le verbatim remis comme il était retrouve l'empreinte : le temps redevient exact.
        cr.verbatim = VERBATIM
        self.assertEqual(cr.speaking_time_source, 'exact')

    def test_segments_illisibles_reviennent_au_verbatim(self):
        cr = self._cr(segs='{"version": 1, "source": "tracks", "segments": "x"}')
        self.assertEqual(cr.speaking_time_source, 'approx')
        cr.speaking_segments_json = SEGMENTS
        self.assertEqual(cr.speaking_time_source, 'exact')

    def test_statistiques_ecrites_a_la_main(self):
        cr = self._cr()
        cr.speaking_stats_json = json.dumps({
            'source': 'exact', 'origin': '<script>', 'speakers': [
                {'name': 'A', 'share': 100, 'seconds': 10, 'turns': 1}]})
        stats = cr._bf_speaking_stats()
        self.assertIsNone(stats['origin'])
        html = str(cr.with_context(lang='en_US').speaking_time_html)
        self.assertIn('voice segments of the recording', html)
        self.assertNotIn('<script>', html)

    def test_copie_sans_segments(self):
        cr = self._cr()
        self.assertFalse(cr.copy().speaking_segments_json)
