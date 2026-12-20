# -*- coding: utf-8 -*-
"""Temps de parole dans Progression.

Ce que ces essais gardent :
* l'appariement d'un nom à l'équipe ou au client : nom complet, prénom seul, prénom et
  initiale ; une étiquette de diarisation, un nom ambigu (même prénom des deux côtés)
  ou inconnu reste non identifié ; jamais de côté deviné ;
* le détail du mandat porte la section, de la plus ancienne rencontre à la plus
  récente, avec la moyenne pesée par la durée ; l'interrupteur de la société l'enlève ;
* un usager sans droit sur les rencontres reçoit le détail sans la section ;
* une valeur de statistiques illisible (écrite par RPC) n'emporte pas le détail.
"""

import json

from odoo import fields
from odoo.tests import TransactionCase, new_test_user, tagged

from odoo.addons.bf_meeting.models.speaking_time import etiquette_generique

from ..models.appariement import AUTRE, CLIENT, EQUIPE, classer, cle, repartir


@tagged('post_install', '-at_install')
class TestAppariement(TransactionCase):

    CANDIDATS = [
        ("Alexis Martel", True),
        ("Hugo Exemple", True),
        ("Françoise Élan", False),
        ("Marc Exemple", False),
        ("Marc Dubois", False),
        ("Julie Roy", True),
        ("Julie Côté", False),
    ]

    def c(self, nom):
        return classer(nom, self.CANDIDATS, etiquette_generique)

    def test_cle(self):
        self.assertEqual(cle("  FRANÇOISE   Élan "), "francoise elan")
        self.assertEqual(cle("Alexis M."), "alexis m")
        self.assertEqual(cle(""), "")

    def test_nom_complet(self):
        self.assertEqual(self.c("Alexis Martel"), EQUIPE)
        self.assertEqual(self.c("francoise elan"), CLIENT)

    def test_prenom_seul(self):
        self.assertEqual(self.c("Alexis"), EQUIPE)
        self.assertEqual(self.c("Françoise"), CLIENT)
        # Deux Marc, tous deux du client : le côté est sûr.
        self.assertEqual(self.c("Marc"), CLIENT)

    def test_prenom_et_initiale(self):
        self.assertEqual(self.c("Alexis M."), EQUIPE)
        self.assertEqual(self.c("Julie R."), EQUIPE)
        self.assertEqual(self.c("Julie C."), CLIENT)
        # Une initiale qui ne répond à personne : non identifié.
        self.assertEqual(self.c("Alexis X."), AUTRE)

    def test_jamais_deviner(self):
        # Une Julie de chaque côté.
        self.assertEqual(self.c("Julie"), AUTRE)
        self.assertEqual(self.c("Intervenant 2"), AUTRE)
        self.assertEqual(self.c("Pascal D. - Boîte vocale"), AUTRE)
        self.assertEqual(self.c("Inconnue Totale"), AUTRE)
        # Un nom complet sans correspondance ne se réduit pas à son prénom.
        self.assertEqual(self.c("Alexis Lapointe"), AUTRE)
        self.assertEqual(self.c(""), AUTRE)
        self.assertEqual(self.c(None), AUTRE)
        self.assertEqual(self.c("!!!"), AUTRE)

    def test_role_qui_nomme_l_organisation(self):
        orgs = [("Blue Fox inc.", True), ("Acme Capital", False)]

        def c(nom):
            return classer(nom, self.CANDIDATS, etiquette_generique, orgs)
        self.assertEqual(c("Consultant Blue Fox"), EQUIPE)
        self.assertEqual(c("Consultant technique Blue Fox Inc."), EQUIPE)
        self.assertEqual(c("Représentante Acme Capital"), CLIENT)
        # Une partie du nom seulement ne suffit pas.
        self.assertEqual(c("Consultant Blue"), AUTRE)
        self.assertEqual(c("Représentante Acme"), AUTRE)
        # Les deux organisations dans la même étiquette : on ne tranche pas.
        self.assertEqual(c("Blue Fox chez Acme Capital"), AUTRE)
        # Un nom d'organisation trop court ne se cherche pas.
        self.assertEqual(classer("Consultant XYZ", [], etiquette_generique, [("XYZ", True)]), AUTRE)
        # Sans organisations, la règle ne joue pas.
        self.assertEqual(classer("Consultant Blue Fox", self.CANDIDATS, etiquette_generique), AUTRE)

    def test_prenom_seul_jamais_contre_l_equipe_absente(self):
        # Un « Alexis » du client, ni présent ni contact : l'Alexis de l'équipe qui
        # n'était pas à la rencontre ne le réclame pas.
        equipe = [("Alexis Martel", True)]
        self.assertEqual(classer("Alexis", [("Marc Exemple", False)], etiquette_generique,
                                 complets=equipe), AUTRE)
        self.assertEqual(classer("Alexis M.", [], etiquette_generique, complets=equipe), AUTRE)
        # Son nom complet, lui, répond.
        self.assertEqual(classer("Alexis Martel", [], etiquette_generique, complets=equipe), EQUIPE)
        # Un homonyme complet de part et d'autre : on ne tranche pas.
        self.assertEqual(classer("Alexis Martel", [("Alexis Martel", False)], etiquette_generique,
                                 complets=equipe), AUTRE)

    def test_homonymes_des_deux_cotes(self):
        candidats = [("Alex Martin", True), ("Alex Martin", False)]
        self.assertEqual(classer("Alex Martin", candidats, etiquette_generique), AUTRE)

    def test_repartir(self):
        personnes = [{'name': 'Alexis', 'share': 50.0}, {'name': 'Françoise', 'share': 30.0},
                     {'name': 'Intervenant 3', 'share': 20.0}]
        self.assertEqual(repartir(personnes, self.CANDIDATS, etiquette_generique),
                         {EQUIPE: 50.0, CLIENT: 30.0, AUTRE: 20.0})
        self.assertIsNone(repartir([], self.CANDIDATS, etiquette_generique))
        self.assertIsNone(repartir([{'name': 'x', 'share': 0}], self.CANDIDATS, etiquette_generique))


@tagged('post_install', '-at_install')
class TestDetailDuMandat(TransactionCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.company = cls.env.company
        cls.company.progression_speaking_time = True
        cls.client = cls.env['res.partner'].create({'name': 'Client Essai Parole', 'is_company': True})
        cls.contact = cls.env['res.partner'].create({'name': 'Françoise Essai', 'parent_id': cls.client.id})
        cls.membre = new_test_user(
            cls.env, login='equipe_essai', name='Alexis Essai',
            groups='base.group_user,project.group_project_user,bf_meeting.group_meeting_user')
        cls.projet = cls.env['project.project'].create({
            'name': 'Mandat Parole', 'partner_id': cls.client.id, 'company_id': cls.company.id,
            'privacy_visibility': 'employees'})
        # La règle « membres du projet » de bf_meeting cache les comptes rendus d'un
        # projet dont on n'est pas abonné.
        cls.projet.message_subscribe(partner_ids=[cls.membre.partner_id.id])
        Record = cls.env['meeting.record']
        cls.r1 = Record.create({
            'name': 'Rencontre A', 'project_id': cls.projet.id, 'organizer_id': cls.membre.id,
            'date': fields.Datetime.to_datetime('2026-11-02 15:00:00'), 'duration_minutes': 60,
            'verbatim': "**[00:00] Alexis:** " + "mot " * 60 + "\n\n**[00:30] Françoise:** " + "mot " * 20
                        + "\n\n**[00:40] Intervenant 3:** " + "mot " * 10 + "\n"})
        cls.r2 = Record.create({
            'name': 'Rencontre B', 'project_id': cls.projet.id, 'organizer_id': cls.membre.id,
            'date': fields.Datetime.to_datetime('2026-12-01 15:00:00'), 'duration_minutes': 20,
            'verbatim': "**[Françoise]:** " + "mot " * 30 + "\n\n**[Alexis]:** " + "mot " * 10 + "\n"})

    def detail(self, user=None):
        Dashboard = self.env['bf.stepbystep.dashboard']
        if user:
            Dashboard = Dashboard.with_user(user)
        return Dashboard.get_client_detail(self.projet.id)

    def test_section_presente_et_ordonnee(self):
        st = self.detail(self.membre)['speaking_time']
        self.assertTrue(st)
        self.assertEqual([m['id'] for m in st['meetings']], [self.r1.id, self.r2.id])
        a, b = st['meetings']
        self.assertGreater(a['team'], a['client'])
        self.assertGreater(a['other'], 0)
        self.assertGreater(b['client'], b['team'])
        self.assertEqual(b['source'], 'words')
        self.assertEqual(st['count'], 2)
        # Moyenne pesée par la durée (60 et 20 min).
        attendu = round((a['team'] * 60 + b['team'] * 20) / 80.0, 1)
        self.assertAlmostEqual(st['team'], attendu, places=1)
        for m in st['meetings']:
            self.assertAlmostEqual(m['team'] + m['client'] + m['other'], 100.0, delta=0.2)

    def test_rencontre_sans_duree_pesee_par_sa_parole(self):
        self.r2.write({'duration_minutes': 0, 'verbatim': "**[Françoise]:** " + "mot " * 900
                       + "\n\n**[Alexis]:** " + "mot " * 300 + "\n"})
        st = self.detail(self.membre)['speaking_time']
        a, b = st['meetings']
        w = max(sum(p['seconds'] for p in self.r2._bf_speaking_stats()['speakers']) / 60.0, 1)
        # Assez de parole pour peser plus que le plancher d'une minute.
        self.assertGreater(w, 2)
        self.assertEqual(st['team'], round((a['team'] * 60 + b['team'] * w) / (60 + w), 1))
        self.assertNotIn('_parole_min', a)

    def test_prenom_de_l_equipe_du_mandat(self):
        # Sans organisateur ni présence, « Alexis » répond encore à Alexis Essai, abonné
        # du mandat.
        self.r1.organizer_id = False
        a = self.detail(self.membre)['speaking_time']['meetings'][0]
        self.assertGreater(a['team'], 0.0)

    def test_prenom_d_un_usager_hors_du_mandat(self):
        # Un usager interne qui n'est ni dans la rencontre ni dans l'équipe du mandat ne
        # répond qu'à son nom complet : « Gaston » reste non identifié.
        new_test_user(self.env, login='gaston_essai', name='Gaston Ailleurs', groups='base.group_user')
        self.r1.verbatim = self.r1.verbatim.replace('Alexis:', 'Gaston:')
        a = self.detail(self.membre)['speaking_time']['meetings'][0]
        self.assertEqual(a['team'], 0.0)
        self.r1.verbatim = self.r1.verbatim.replace('Gaston:', 'Gaston Ailleurs:')
        a = self.detail(self.membre)['speaking_time']['meetings'][0]
        self.assertGreater(a['team'], 0.0)

    def test_libelles_dans_la_langue_de_l_usager(self):
        # Les largeurs gardent le point du CSS ; les libellés prennent la virgule du français.
        self.env['res.lang']._activate_lang('fr_CA')
        Dashboard = self.env['bf.stepbystep.dashboard'].with_user(self.membre).with_context(lang='fr_CA')
        st = Dashboard.get_client_detail(self.projet.id)['speaking_time']
        self.assertIsInstance(st['team'], float)
        self.assertIn(',', st['labels']['team'])
        self.assertEqual(st['labels']['team'].replace(',', '.'), '%.1f' % st['team'])
        for m in st['meetings']:
            self.assertEqual(set(m['labels']), {'team', 'client', 'other'})

    def test_projet_interne(self):
        # Le « client » d'un projet interne est la société elle-même : ses contacts sont
        # l'équipe, pas le client.
        self.projet.partner_id = self.company.partner_id
        collegue = self.env['res.partner'].create({'name': 'Françoise Essai', 'parent_id': self.company.partner_id.id})
        new_test_user(self.env, login='collegue_essai', name='Françoise Essai', partner_id=collegue.id,
                      groups='base.group_user')
        st = self.detail(self.membre)['speaking_time']
        for m in st['meetings']:
            self.assertEqual(m['client'], 0.0)

    def test_contact_du_client_qui_est_un_usager_interne(self):
        new_test_user(self.env, login='francoise_essai', name='Françoise Essai', partner_id=self.contact.id,
                      groups='base.group_user')
        st = self.detail(self.membre)['speaking_time']
        b = st['meetings'][1]
        self.assertEqual(b['client'], 0.0)
        self.assertEqual(b['team'], 100.0)

    def test_hors_du_projet_rien(self):
        etranger = new_test_user(
            self.env, login='etranger_essai', name='Étranger Essai',
            groups='base.group_user,project.group_project_user,bf_meeting.group_meeting_user')
        self.assertFalse(self.detail(etranger)['speaking_time'])

    def test_interrupteur(self):
        self.company.progression_speaking_time = False
        self.assertFalse(self.detail(self.membre)['speaking_time'])

    def test_sans_droit_sur_les_rencontres(self):
        sans = new_test_user(self.env, login='sansrencontre_essai', name='Sans Rencontre',
                             groups='base.group_user,project.group_project_user')
        res = self.detail(sans)
        self.assertNotIn('error', res)
        self.assertFalse(res['speaking_time'])
        self.assertIn('project', res)

    def test_statistiques_illisibles(self):
        self.r1.write({'speaking_stats_json': json.dumps({'speakers': 'pas une liste'})})
        st = self.detail(self.membre)['speaking_time']
        self.assertEqual([m['id'] for m in st['meetings']], [self.r2.id])
