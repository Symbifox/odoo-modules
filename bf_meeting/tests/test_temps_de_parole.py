"""Temps de parole d'un compte rendu."""

import importlib.util
import json
from pathlib import Path

from odoo.tests import TransactionCase, tagged

from odoo.addons.bf_meeting.models import speaking_time as st

HORODATE = """Verbatim de la rencontre

**[00:00] Alice Exemple:** Bonjour à tous, on commence ?

**[00:10] Bruno Essai:** Oui. Allons-y.

**[00:14] Bruno Essai:** Je continue sur le même sujet, une deuxième phrase.

**[05:00] Intervenant 3:** Est-ce que je peux poser une question ? Et une autre ?

**[05:06] Alice Exemple:** Bien sûr.
"""

# Format des verbatims importés en texte, (noms fictifs).
TEXTE_IMPORTE = """[00:00:02] Hélène T. : Bonjour. Vous m'entendez ?
[00:00:10] Jules P. : Oui, très bien.
[00:00:12] Hélène T. : Excellent. On commence.
[00:00:20] Système téléphonique : L'enregistrement commence.
"""

SANS_HEURE = """**[Alice Exemple]:**
Un deux trois quatre cinq six sept huit neuf dix.

**[Unknown]:**
Un deux trois quatre cinq.
"""

# Anciens formats du processeur, noms fictifs.
# A : « Nom  mm:ss » seul sur sa ligne, le texte dessous, souvent après « - ».
NOM_PUIS_HEURE = """2026-09-23 05-58-21  - RENCONTRE ESSAI.MP4
Date    2026-09-22
Nadia L.  00:04
- Bonjour.
Pierre  00:10
- Bonjour Nadia. On se voit vers
Rendez-vous 00:02
- ensuite ?
Nadia L.  00:40
Sans tiret cette fois.
"""

# B : « Nom: texte », sans heure.
NOM_DEUX_POINTS = """Nadia L.: Bonjour, ça va ?
Pierre M.: Très bien. Note: on parle du budget.
Directrice générale adjointe: Allô.
Nadia L.: Un deux trois quatre cinq six.
Une ligne de suite.
"""


def _load_migration():
    path = (Path(__file__).resolve().parent.parent
            / "migrations" / "18.0.3.80.0" / "post-migrate.py")
    spec = importlib.util.spec_from_file_location("bf_meeting_mig_3_80_0", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@tagged('post_install', '-at_install')
class TestAnalyseurDeParole(TransactionCase):
    """L'analyseur seul : du texte en entrée, un dict en sortie."""

    def _par_nom(self, stats):
        return {s['name']: s for s in stats['speakers']}

    def test_rien_a_lire(self):
        self.assertIsNone(st.analyser(''))
        self.assertIsNone(st.analyser(False))
        self.assertIsNone(st.analyser('Une note sans aucun tour de parole.'))

    def test_tours_horodates(self):
        stats = st.analyser(HORODATE)
        self.assertEqual(stats['source'], 'approx')
        p = self._par_nom(stats)
        # Alice : 10 s jusqu'au tour suivant (sous le plafond de 6 mots / 1,2 + 5 = 10 s),
        # puis le dernier tour, estimé : 2 mots / 2,67 mots par seconde.
        self.assertAlmostEqual(p['Alice Exemple']['seconds'], 10 + 2 / st.MOTS_PAR_SECONDE, places=1)
        # Bruno : 4 s, puis un écart de 286 s ramené au plafond de 9 mots : 9 / 1,2 + 5.
        self.assertAlmostEqual(p['Bruno Essai']['seconds'], 4 + 9 / 1.2 + 5, places=1)

    def test_deux_tours_de_suite_font_une_intervention(self):
        p = self._par_nom(st.analyser(HORODATE))
        self.assertEqual(p['Bruno Essai']['turns'], 1)
        self.assertEqual(p['Alice Exemple']['turns'], 2)
        self.assertAlmostEqual(p['Bruno Essai']['longest_s'], p['Bruno Essai']['seconds'], places=1)

    def test_questions(self):
        p = self._par_nom(st.analyser(HORODATE))
        self.assertEqual(p['Alice Exemple']['questions'], 1)
        self.assertEqual(p['Intervenant 3']['questions'], 2)
        self.assertEqual(p['Bruno Essai']['questions'], 0)

    def test_etiquettes_generiques(self):
        for nom in ('Intervenant 3', 'Intervenant', 'intervenante 2', 'Speaker 1',
                    'SPEAKER_00', 'Unknown', 'Inconnu', 'spk2',
                    # Ni une machine ni un rôle.
                    'Système automatisé', 'Système téléphonique', 'Boîte vocale',
                    'Messagerie vocale', 'Appelant', 'Réceptionniste', 'Voicemail',
                    # Formes qu'une première version manquait.
                    'Speaker A', 'Speaker X', 'Intervenant X', 'Intervenant acheteur',
                    'Inconnu 2', 'Unknown speaker', 'Locutrice', 'Paul D. - Boîte vocale',
                    'Lucie B. (messagerie vocale)', 'Anne N. (répondeur)',
                    "Message d'accueil automatique"):
            self.assertTrue(st.etiquette_generique(nom), nom)
        for nom in ('Alice Exemple', 'Pierre', 'Appelante Marie', 'Speakerman Joe',
                    'Systématique Inc.', 'Inès Connu'):
            self.assertFalse(st.etiquette_generique(nom), nom)
        stats = st.analyser(HORODATE)
        self.assertEqual((stats['generic_turns'], stats['turns']), (1, 4))

    def test_ancien_format_nom_puis_heure(self):
        stats = st.analyser(NOM_PUIS_HEURE)
        self.assertEqual(stats['source'], 'approx')
        p = self._par_nom(stats)
        # « Rendez-vous 00:02 » recule : c'est du texte, pas un tour.
        self.assertEqual(set(p), {'Nadia L.', 'Pierre'})
        self.assertEqual(p['Pierre']['questions'], 1)
        # 30 s jusqu'au tour suivant, plafonnées à 10 mots / 1,2 + 5.
        self.assertAlmostEqual(p['Pierre']['seconds'], 10 / 1.2 + 5, places=1)
        tours = st.lire_tours(NOM_PUIS_HEURE)
        self.assertEqual([t['texte'] for t in tours],
                         ['Bonjour.', 'Bonjour Nadia. On se voit vers Rendez-vous 00:02 ensuite ?',
                          'Sans tiret cette fois.'])
        # Moins de trois lignes « Nom  heure » : ce n'est pas ce format.
        self.assertIsNone(st.analyser('Pierre  00:10\n- Bonjour.\nNadia 00:20\n'))

    def test_ancien_format_nom_deux_points(self):
        stats = st.analyser(NOM_DEUX_POINTS)
        self.assertEqual(stats['source'], 'words')
        p = self._par_nom(stats)
        self.assertEqual(set(p), {'Nadia L.', 'Pierre M.', 'Directrice générale adjointe'})
        self.assertEqual(p['Nadia L.']['turns'], 2)
        self.assertEqual(p['Nadia L.']['words'], 4 + 6 + 4)
        # Moins de la moitié des lignes « Nom: texte » : ce n'est pas ce format.
        self.assertIsNone(st.analyser('Ordre du jour: budget.\nUne ligne.\nUne autre.\n'))
        # Plus de six mots avant le « : » : une phrase, pas un nom.
        tours = st.lire_tours('Nadia: Bonjour.\nVoici ce qu on a convenu hier soir: rien.\n')
        self.assertEqual([t['nom'] for t in tours], ['Nadia'])
        # Ni un chiffre, ni un tiret, ni une adresse ne sont un nom.
        self.assertIsNone(st.analyser('00:00:01,000 --> 00:00:02,000\n- Liste: un\nhttps://x.test/a: b\n'))
        # Toutes ces lignes ont la forme « X: texte », mais aucun X n'est un nom.
        self.assertIsNone(st.analyser('- Liste: un\n- Point: deux\n12 h: trois\n# Titre: quatre\n'))

    def test_un_verbatim_deja_lu_ne_change_pas(self):
        """Les anciens formats ne s'essaient que si rien n'est lu autrement."""
        texte = HORODATE + '\nNadia L.: une ligne\nPierre  09:00\nPierre  09:10\nPierre  09:20\n'
        self.assertEqual(set(self._par_nom(st.analyser(texte))),
                         {'Alice Exemple', 'Bruno Essai', 'Intervenant 3'})

    def test_parts_et_tri(self):
        stats = st.analyser(HORODATE)
        self.assertAlmostEqual(sum(s['share'] for s in stats['speakers']), 100.0, delta=0.2)
        secondes = [s['seconds'] for s in stats['speakers']]
        self.assertEqual(secondes, sorted(secondes, reverse=True))

    def test_sans_heure_on_estime_aux_mots(self):
        stats = st.analyser(SANS_HEURE)
        self.assertEqual(stats['source'], 'words')
        p = self._par_nom(stats)
        self.assertAlmostEqual(p['Alice Exemple']['seconds'], 10 / st.MOTS_PAR_SECONDE, places=1)
        self.assertAlmostEqual(p['Alice Exemple']['share'], 66.7, places=1)
        self.assertTrue(p['Unknown']['generic'])

    def test_un_tour_sans_heure_apres_les_heures_est_garde(self):
        """La règle « 90 % horodatés » jetait de vrais tours en silence : un tour
        sans heure après le premier tour horodaté est gardé, estimé à ses mots, et compté."""
        texte = HORODATE + '\n**[Claire Essai]:** ' + ' '.join(['mot'] * 200) + '\n'
        stats = st.analyser(texte)
        self.assertEqual(stats['source'], 'approx')
        self.assertEqual(stats['untimed_turns'], 1)
        p = self._par_nom(stats)
        self.assertAlmostEqual(p['Claire Essai']['seconds'], 200 / st.MOTS_PAR_SECONDE, places=1)
        # Le tour d'Alice qui le précède n'a plus d'heure suivante : estimé à ses mots.
        self.assertAlmostEqual(p['Alice Exemple']['seconds'], 10 + 2 / st.MOTS_PAR_SECONDE, places=1)

    def test_format_importe_en_texte(self):
        """Verbatim importé en texte : `[00:00:02] Nom : texte`."""
        stats = st.analyser(TEXTE_IMPORTE)
        self.assertEqual(stats['source'], 'approx')
        p = self._par_nom(stats)
        self.assertEqual(set(p), {'Hélène T.', 'Jules P.', 'Système téléphonique'})
        self.assertEqual(p['Hélène T.']['turns'], 2)
        self.assertEqual(p['Hélène T.']['questions'], 1)
        self.assertAlmostEqual(p['Jules P.']['seconds'], 2.0, places=1)
        self.assertTrue(p['Système téléphonique']['generic'])
        # Une heure dans le texte n'ouvre pas de tour ; un nom trop long non plus.
        tours = st.lire_tours('[00:00:05] Ana : rendez-vous à 14:00 ?\n'
                              '[00:00:09] ' + 'x' * 90 + ' : suite\n')
        self.assertEqual([(t['nom'], t['debut']) for t in tours], [('Ana', 5)])
        self.assertIn('suite', tours[0]['texte'])
        # Un nom qui porte « [ » ouvre un tour.
        tours = st.lire_tours('[00:06:25] Marc [. : bonjour\n')
        self.assertEqual([(t['nom'], t['debut']) for t in tours], [('Marc [.', 385)])

    def test_un_titre_en_gras_ne_fait_pas_tout_basculer(self):
        """Un tour sans heure AVANT le premier tour horodaté est un en-tête : écarté."""
        texte = '**[Résumé]:** points clés\n' + '\n'.join(
            '**[00:%02d] %s:** un deux trois' % (i * 3, 'A' if i % 2 else 'B') for i in range(12))
        stats = st.analyser(texte)
        self.assertEqual(stats['source'], 'approx')
        self.assertNotIn('Résumé', self._par_nom(stats))
        self.assertEqual(stats['untimed_turns'], 0)
        # Même sur un verbatim court (6 tours : 86 % horodatés).
        court = '**[Résumé]:** points clés\n' + '\n'.join(
            '**[00:%02d] %s:** un deux' % (i * 3, 'A' if i % 2 else 'B') for i in range(6))
        stats = st.analyser(court)
        self.assertEqual((stats['source'], stats['untimed_turns']), ('approx', 0))
        self.assertNotIn('Résumé', self._par_nom(stats))

    def test_ecart_nul_on_estime(self):
        texte = '**[00:00] A:** un deux trois quatre cinq six sept huit neuf dix\n**[00:00] B:** un\n**[00:05] A:** un\n'
        p = self._par_nom(st.analyser(texte))
        self.assertAlmostEqual(p['A']['seconds'], 10 / st.MOTS_PAR_SECONDE + 1 / st.MOTS_PAR_SECONDE, places=1)

    def test_noms_normalises(self):
        texte = ('**[00:00] Alice:** un\n'
                 '**[00:02] alice:** deux\n'
                 '**[00:04] \u202eBob\u202c:** trois\n'
                 '**[00:06] \u202e:** ceci continue Bob\n'
                 '**[00:08] Bob:** quatre\n')
        p = self._par_nom(st.analyser(texte))
        self.assertEqual(set(p), {'Alice', 'Bob'})
        self.assertEqual(p['Alice']['turns'], 1)
        self.assertEqual(p['Bob']['turns'], 1)

    def test_un_point_d_interrogation_d_adresse_n_est_pas_une_question(self):
        p = self._par_nom(st.analyser('**[00:00] A:** voir https://x.test/?a=1 et www.y.test/?b ok ?\n'))
        self.assertEqual(p['A']['questions'], 1)

    def test_lignes_hostiles_en_temps_lineaire(self):
        import time
        for texte in ('**[00:00] a' + ' ' * 32000 + 'b\n',
                      '[00:00:00] a' + ' ' * 32000 + 'b\n',
                      '**[' + 'x' * 32000 + '\n',
                      ''.join('**[00:%02d] N%d:** mot\n' % (i % 60, i) for i in range(20000)),
                      # Long jeton sans espace (26 s à 100 000 caractères, avant).
                      '**[00:00] A:** ' + 'x' * 100000 + ' ?\n',
                      '**[00:00] A:** h://' + '?' * 100000 + '\n',
                      # Long tour en lignes courtes (4 à 23 s pour 800 Ko, avant).
                      '**[00:00] A:** début\n' + 'mot\n' * 200000):
            t0 = time.process_time()
            st.analyser(texte)
            self.assertLess(time.process_time() - t0, 1.0)

    def test_heures_au_dela_d_une_heure(self):
        texte = ('**[59:50] A:** un deux\n'
                 '**[125:10] B:** un\n'
                 '**[1:00:05] C:** un\n')
        tours = st.lire_tours(texte)
        self.assertEqual([t['debut'] for t in tours], [3590, 7510, 3605])
        # Un écart négatif (C avant B) ne compte pas : B est estimé à ses mots.
        p = self._par_nom(st.analyser(texte))
        self.assertAlmostEqual(p['B']['seconds'], 1 / st.MOTS_PAR_SECONDE, places=1)


@tagged('post_install', '-at_install')
class TestTempsDeParoleAuCompteRendu(TransactionCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        # Les deux langues, actives quelle que soit la base : là où en_US est
        # inactif, un compte rendu anglais se rendait en français.
        for lang in ('fr_CA', 'en_US'):
            cls.env['res.lang']._activate_lang(lang)
        cls.env['ir.module.module']._load_module_terms(['bf_meeting'], ['fr_CA'], overwrite=True)
        cls.env = cls.env(context=dict(cls.env.context, skip_auto_refine=True))
        cls.env.company.meeting_speaking_time_in_report = True
        cls.project = cls.env['project.project'].create({'name': 'Projet de la parole'})

    def _cr(self, verbatim=HORODATE, lang='fr_CA'):
        return self.env['meeting.record'].create({
            'name': 'Compte rendu de la parole',
            'project_id': self.project.id,
            'lang': lang,
            'verbatim': verbatim,
        })

    def _courriel(self, rec, lang):
        template = self.env.ref('bf_meeting.meeting_report_mail_template')
        return str(template.with_context(lang=lang)._render_field('body_html', rec.ids)[rec.id])

    def _pdf(self, rec):
        html = self.env['ir.actions.report']._render_qweb_html(
            'bf_meeting.action_report_meeting_record', rec.ids)[0]
        return html.decode() if isinstance(html, bytes) else html

    def test_calcule_et_garde(self):
        cr = self._cr()
        self.assertEqual(cr.speaking_time_source, 'approx')
        stats = json.loads(cr.speaking_stats_json)
        self.assertEqual({s['name'] for s in stats['speakers']},
                         {'Alice Exemple', 'Bruno Essai', 'Intervenant 3'})
        cr.verbatim = SANS_HEURE
        self.assertEqual(cr.speaking_time_source, 'words')
        cr.verbatim = False
        self.assertFalse(cr.speaking_stats_json)
        self.assertFalse(cr.speaking_time_source)
        self.assertFalse(cr.speaking_time_html)

    def test_nom_echappe(self):
        cr = self._cr(verbatim='**[00:00] <b>Ève</b> & Cie:** Bonjour.\n')
        html = str(cr.speaking_time_html)
        self.assertIn('&lt;b&gt;Ève&lt;/b&gt; &amp; Cie', html)
        self.assertNotIn('<b>Ève', html)

    def test_formulaire_dans_la_langue_de_l_usager(self):
        cr = self._cr(lang='en_US')
        html = str(cr.with_context(lang='fr_CA').speaking_time_html)
        self.assertIn('Interventions', html)
        self.assertIn('1 intervention sur 4 n&#39;est attribuée à aucune personne nommée', html)
        html_en = str(cr.with_context(lang='en_US').speaking_time_html)
        self.assertIn('Turns', html_en)
        arch = self.env['meeting.record'].get_views([(False, 'form')])['views']['form']['arch']
        self.assertIn('name="speaking_time"', arch)
        self.assertIn('speaking_time_html', arch)

    def test_pdf_dans_la_langue_d_envoi(self):
        pdf = self._pdf(self._cr(lang='fr_CA'))
        self.assertIn('Temps de parole', pdf)
        self.assertIn('Plus longue intervention', pdf)
        self.assertIn('Alice Exemple', pdf)
        pdf_en = self._pdf(self._cr(lang='en_US'))
        self.assertIn('Speaking time', pdf_en)
        self.assertNotIn('Temps de parole', pdf_en)

    def test_courriel_dans_les_deux_langues(self):
        cr_fr = self._cr(lang='fr_CA')
        corps = self._courriel(cr_fr, 'fr_CA')
        self.assertIn('Temps de parole', corps)
        self.assertIn('bf-speaking-time', corps)
        corps_en = self._courriel(self._cr(lang='en_US'), 'en_US')
        self.assertIn('Speaking time', corps_en)
        self.assertIn('bf-speaking-time', corps_en)
        # Sur un téléphone (272 px de contenu), une carte par personne, pas six colonnes.
        self.assertIn('interventions · la plus longue', corps)
        self.assertIn('turns · longest', corps_en)
        section = corps[corps.index('bf-speaking-time'):]
        self.assertNotIn('<th', section[:section.index('Les voix sont reconnues')])

    def test_accords_petites_durees_et_noms_longs(self):
        long = 'N' * 75
        texte = ('**[00:00] Alice Exemple:** Une seule phrase.\n'
                 '**[00:00] %s:** ok\n'
                 '**[00:20] Alice Exemple:** Fin.\n' % long)
        cr = self._cr(verbatim=texte, lang='fr_CA')
        corps = self._courriel(cr, 'fr_CA')
        self.assertIn('1 intervention · ', corps)
        self.assertIn('0 question', corps)
        self.assertNotIn('0 questions', corps)
        self.assertIn('&lt; 0,1 min', corps)
        self.assertIn('N' * 59 + '…', corps)
        self.assertNotIn('N' * 61, corps)
        cr_en = self._cr(verbatim=texte, lang='en_US')
        corps_en = self._courriel(cr_en, 'en_US')
        self.assertIn('1 turn · ', corps_en)
        self.assertIn('0 questions', corps_en)
        cr_un = self._cr(verbatim='**[00:00] Intervenant 2:** un\n**[00:03] Alice:** deux\n')
        self.assertIn("1 intervention sur 2 n'est attribuée", str(cr_un.with_context(lang='fr_CA').speaking_time_html).replace('&#39;', "'"))
        self.assertIn('1 of 2 turns is not attributed', str(cr_un.with_context(lang='en_US').speaking_time_html))

    def test_statistiques_ecrites_a_la_main(self):
        """Le champ gardé s'écrit par RPC : une valeur qui ne tient pas ne s'affiche pas,
        et ne fait planter ni le formulaire, ni le PDF, ni le courriel."""
        cr = self._cr()
        for brut in ('{"speakers":[{"name":"<b>x</b>","share":"abc"}]}', 'pas du json',
                     '[1, 2]', '{"speakers": "abc"}', '{"speakers": [null]}'):
            cr.speaking_stats_json = brut
            self.assertIsNone(cr._bf_speaking_stats(), brut)
            self.assertFalse(cr.speaking_time_html, brut)
            self.assertNotIn('bf-speaking-time', self._pdf(cr))
            self.assertNotIn('bf-speaking-time', self._courriel(cr, 'fr_CA'))

    def test_pied_des_tours_sans_heure(self):
        cr = self._cr(verbatim=HORODATE + '\n**[Claire Essai]:** encore un mot\n')
        html = str(cr.with_context(lang='fr_CA').speaking_time_html).replace('&#39;', "'")
        self.assertIn("1 intervention sans heure est estimée d'après ses mots.", html)
        self.assertIn('Approché', html)

    def test_aux_mots_les_parts_seulement(self):
        """Sans heures, les minutes sont sous-estimées : on ne montre que les parts."""
        cr = self._cr(verbatim=SANS_HEURE, lang='en_US')
        for html in (str(cr.with_context(lang='en_US').speaking_time_html),
                     self._pdf(cr), self._courriel(cr, 'en_US')):
            debut = html.index('bf-speaking-time')
            section = html[debut:html.index('</p>', debut)]
            self.assertNotIn(' min', section)
            self.assertNotIn('Longest turn', section)
            self.assertNotIn('longest', section)
            self.assertIn('66.7 %', section)
            self.assertIn('Shares estimated from the number of words', section)
        html = str(cr.with_context(lang='fr_CA').speaking_time_html).replace('&#39;', "'")
        self.assertIn("Parts estimées d'après le nombre de mots", html)
        self.assertIn('66,7 %', html)
        # Avec des heures, les minutes et la plus longue intervention restent.
        html = str(self._cr().with_context(lang='en_US').speaking_time_html)
        self.assertIn(' min · ', html)
        self.assertIn('Longest turn', html)

    def test_interrupteur_decoche_par_defaut(self):
        """Décoché par défaut : chaque société choisit de le montrer."""
        self.assertFalse(self.env['res.company'].create({'name': 'Société neuve'})
                         .meeting_speaking_time_in_report)

    def test_interrupteur_de_la_societe(self):
        cr = self._cr()
        self.env.company.meeting_speaking_time_in_report = False
        self.assertNotIn('bf-speaking-time', self._pdf(cr))
        self.assertNotIn('Temps de parole', self._pdf(cr))
        self.assertNotIn('bf-speaking-time', self._courriel(cr, 'fr_CA'))
        # Le formulaire le garde : l'interrupteur ne vise que ce qui part au client.
        self.assertIn('bf-speaking-time', str(cr.speaking_time_html))

    def test_sans_verbatim_rien_ne_parait(self):
        cr = self._cr(verbatim=False)
        self.assertNotIn('bf-speaking-time', self._pdf(cr))
        self.assertNotIn('bf-speaking-time', self._courriel(cr, 'fr_CA'))

    def test_migration_ajoute_la_ligne_une_fois(self):
        mig = _load_migration()
        corps = 'avant\n' + mig.ANCRE + '\naprès'
        une = mig.rewrite_body(corps)
        self.assertEqual(une.count(mig.LIGNE), 1)
        self.assertLess(une.index(mig.LIGNE), une.index(mig.ANCRE))
        self.assertIsNone(mig.rewrite_body(une))
        self.assertIsNone(mig.rewrite_body('retouché à la main, sans ancre'))
        self.assertIsNone(mig.rewrite_body(mig.ANCRE + mig.ANCRE))

    def test_la_migration_rend_le_corps_du_catalogue(self):
        """Corps 3.79 en base (sans la ligne) : la migration rend exactement le corps
        du catalogue. Le `setUpClass` recharge le .po : lire la base seule ne
        mesurerait rien."""
        mig = _load_migration()
        template = self.env.ref('bf_meeting.meeting_report_mail_template')
        self.env.cr.execute("SELECT body_html FROM mail_template WHERE id = %s", [template.id])
        avant = self.env.cr.fetchone()[0]
        self.assertEqual(avant['fr_CA'].count(mig.LIGNE), 1)
        ancien = avant['fr_CA'].replace(mig.LIGNE + "\n\n", "")
        self.assertEqual(ancien.count(mig.LIGNE), 0)
        self.env.cr.execute(
            "UPDATE mail_template SET body_html = jsonb_set(body_html, '{fr_CA}', to_jsonb(%s::text)) "
            "WHERE id = %s", [ancien, template.id])
        mig.migrate(self.env.cr, '18.0.3.79.0')
        mig.migrate(self.env.cr, '18.0.3.79.0')
        self.env.cr.execute("SELECT body_html FROM mail_template WHERE id = %s", [template.id])
        apres = self.env.cr.fetchone()[0]
        self.assertEqual(apres['fr_CA'], avant['fr_CA'])
        self.assertEqual(apres['en_US'], avant['en_US'])
