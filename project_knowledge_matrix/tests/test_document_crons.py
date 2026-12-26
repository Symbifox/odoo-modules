"""Entretien quotidien des documents : les trois passes fondues en une tâche.

Deux choses doivent tenir : la fusion ne doit pas rendre le module plus fragile
que les trois tâches séparées qu'elle remplace, et les rappels de révision ne
doivent plus étouffer les alertes d'expiration.
"""

from datetime import timedelta
from unittest.mock import patch

from lxml import etree

from odoo import fields
from odoo.modules.module import get_manifest
from odoo.tests import TransactionCase
from odoo.tools.misc import file_open


class DocumentCronCase(TransactionCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.type_doc = cls.env['project.document.type'].create({
            'name': 'Type cron', 'code': 'TEST-CRON',
        })
        cls.proprietaire = cls.env['res.users'].create({
            'name': 'Propriétaire d\'essai', 'login': 'proprio.essai.pkm',
        })
        cls.aujourdhui = fields.Date.today()

    def _allumer_distribution(self, allume=True):
        """Poser l'interrupteur du sous-système de distribution.

        Il est ÉTEINT sur une installation neuve, donc éteint dans les tests.
        Les scénarios qui éprouvent les trois passes doivent l'allumer eux-mêmes
        C'est ce qui rend le test de la version éteinte lisible en regard.
        """
        porteur = self.env.ref('project_knowledge_matrix.group_document_user')
        interrupteur = self.env.ref(
            'project_knowledge_matrix.group_document_distribution')
        porteur.write({
            'implied_ids': [(4 if allume else 3, interrupteur.id)],
        })

    def _document(self, code, **kwargs):
        valeurs = {
            'name': f'Document {code}',
            'code': code,
            'type_id': self.type_doc.id,
            'state': 'active',
            'owner_id': self.proprietaire.id,
        }
        valeurs.update(kwargs)
        return self.env['project.document'].create(valeurs)


class TestReviewAndExpirationReminders(DocumentCronCase):

    def test_a_document_with_both_dates_gets_both_activities(self):
        """Le cas majoritaire du parc, et celui qui ne marchait pas.

        Les deux échéances partageaient un drapeau par palier. La passe traitait
        les révisions d'abord, marquait le document, et la recherche
        d'expiration l'excluait aussitôt sur ce même drapeau : l'alerte
        d'expiration n'était jamais émise.
        """
        doc = self._document(
            'TEST-DEUX-DATES',
            review_date=self.aujourdhui + timedelta(days=50),
            expiration_date=self.aujourdhui + timedelta(days=80),
        )

        self.env['project.document']._cron_check_document_reviews()

        notes = ' '.join(doc.activity_ids.mapped('note'))
        self.assertIn('Rappel de révision', notes)
        self.assertIn("Alerte d'expiration", notes)
        self.assertTrue(doc.review_reminder_sent_90)
        self.assertTrue(doc.expiration_reminder_sent_90)

    def test_the_two_flags_are_independent(self):
        """Une échéance seule ne marque que son propre drapeau."""
        revision_seule = self._document(
            'TEST-REV', review_date=self.aujourdhui + timedelta(days=50))
        expiration_seule = self._document(
            'TEST-EXP', expiration_date=self.aujourdhui + timedelta(days=50))

        self.env['project.document']._cron_check_document_reviews()

        self.assertTrue(revision_seule.review_reminder_sent_90)
        self.assertFalse(revision_seule.expiration_reminder_sent_90)
        self.assertFalse(expiration_seule.review_reminder_sent_90)
        self.assertTrue(expiration_seule.expiration_reminder_sent_90)

    def test_a_second_run_does_not_repeat_the_reminder(self):
        doc = self._document(
            'TEST-REPEAT', review_date=self.aujourdhui + timedelta(days=50))
        Document = self.env['project.document']

        Document._cron_check_document_reviews()
        premier_compte = len(doc.activity_ids)
        Document._cron_check_document_reviews()

        self.assertEqual(len(doc.activity_ids), premier_compte)

    def test_the_thresholds_fire_as_the_deadline_approaches(self):
        """Un document à 5 jours d'échéance passe les quatre paliers, UN rappel.

        Les recherches n'ont pas de borne basse : tout ce qui est dû dans les 90
        jours entre dans le palier 90, dans les 60 dans le palier 60, etc. Un
        document proche traverse donc les quatre en une passe. Il en récoltait
        quatre rappels identiques ; chaque
        palier avance maintenant le même, qui finit au plus proche.
        """
        doc = self._document(
            'TEST-PALIERS', review_date=self.aujourdhui + timedelta(days=5))

        self.env['project.document']._cron_check_document_reviews()

        self.assertTrue(doc.review_reminder_sent_90)
        self.assertTrue(doc.review_reminder_sent_60)
        self.assertTrue(doc.review_reminder_sent_30)
        self.assertTrue(doc.review_reminder_sent_7)
        self.assertEqual(len(doc.activity_ids), 1)
        self.assertIn('(7 jours)', doc.activity_ids.note)

    def test_a_later_threshold_advances_the_open_reminder(self):
        """D'une passe à l'autre, le palier suivant avance le rappel ouvert.

        L'échéance déplacée entre deux passes est reprise, et l'assigné choisi
        à la main n'est pas écrasé.
        """
        doc = self._document(
            'TEST-AVANCE', review_date=self.aujourdhui + timedelta(days=80))
        Document = self.env['project.document']
        Document._cron_check_document_reviews()
        rappel = doc.activity_ids
        self.assertEqual(len(rappel), 1)
        self.assertIn('(90 jours)', rappel.note)

        autre = self.env['res.users'].create({
            'name': 'Relève', 'login': 'releve.essai.pkm'})
        rappel.user_id = autre
        doc.review_date = self.aujourdhui + timedelta(days=20)
        Document._cron_check_document_reviews()

        self.assertEqual(doc.activity_ids, rappel)
        self.assertIn('(30 jours)', rappel.note)
        self.assertEqual(rappel.date_deadline, doc.review_date)
        self.assertEqual(rappel.user_id, autre)

    def test_review_and_expiration_keep_one_reminder_each(self):
        """Les deux échéances d'un même document ne s'avalent pas l'une l'autre."""
        doc = self._document(
            'TEST-UN-CHACUN',
            review_date=self.aujourdhui + timedelta(days=5),
            expiration_date=self.aujourdhui + timedelta(days=6),
        )
        self.env['project.document']._cron_check_document_reviews()

        self.assertEqual(len(doc.activity_ids), 2)
        notes = doc.activity_ids.mapped('note')
        self.assertEqual(sum('Rappel de révision' in n for n in notes), 1)
        self.assertEqual(sum("Alerte d'expiration" in n for n in notes), 1)

    def test_a_handwritten_todo_is_never_taken_for_a_reminder(self):
        """Une To-Do écrite à la main sur le document reste à part."""
        doc = self._document(
            'TEST-MAIN', review_date=self.aujourdhui + timedelta(days=50))
        a_la_main = doc.activity_schedule(
            'mail.mail_activity_data_todo', note='<p>Relire la section 3</p>',
            user_id=self.proprietaire.id)
        self.env['project.document']._cron_check_document_reviews()

        self.assertEqual(len(doc.activity_ids), 2)
        self.assertEqual(a_la_main.note, '<p>Relire la section 3</p>')

    def test_a_postponed_deadline_moves_the_reminder_and_rearms_the_thresholds(self):
        """Une date repoussée : le rappel suit, les paliers déjà franchis se réarment."""
        doc = self._document(
            'TEST-REPOUSSE', review_date=self.aujourdhui + timedelta(days=20))
        Document = self.env['project.document']
        Document._cron_check_document_reviews()
        rappel = doc.activity_ids
        self.assertTrue(doc.review_reminder_sent_30)

        # Dans les paliers : le rappel suit la date, et seulement la date d'échéance.
        # str() : Markup.replace échapperait '</p>' et ne trouverait rien.
        rappel.note = str(rappel.note).replace('</p>', ' Voir le PV du 2025-06-12.</p>', 1)
        self.assertIn('2025-06-12', rappel.note)
        dans = self.aujourdhui + timedelta(days=50)
        doc.review_date = dans
        self.assertEqual(rappel.date_deadline, dans)
        self.assertIn('avant le %s' % dans, rappel.note)
        self.assertIn('2025-06-12', rappel.note)
        self.assertFalse(doc.review_reminder_sent_30)
        self.assertTrue(doc.review_reminder_sent_60)

        # Hors de tous les paliers : le rappel quitte le menu, les paliers se réarment.
        doc.review_date = self.aujourdhui + timedelta(days=200)
        self.assertFalse(doc.activity_ids)
        self.assertFalse(doc.review_reminder_sent_90)
        self.assertFalse(doc.review_reminder_sent_60)
        Document._cron_check_document_reviews()
        self.assertFalse(doc.activity_ids)

    def test_a_removed_deadline_closes_its_reminder(self):
        doc = self._document(
            'TEST-RETIREE', expiration_date=self.aujourdhui + timedelta(days=20))
        self.env['project.document']._cron_check_document_reviews()
        self.assertEqual(len(doc.activity_ids), 1)

        doc.expiration_date = False

        self.assertFalse(doc.activity_ids)

    def test_duplicates_left_by_older_versions_are_closed(self):
        """Deux rappels hérités pour la même échéance : le plus récent avance, l'autre ferme."""
        doc = self._document(
            'TEST-HERITES', review_date=self.aujourdhui + timedelta(days=50))
        note = ("<p><strong>Rappel de révision (90 jours)</strong></p>"
                "<p>Le document doit être révisé.</p>")
        vieux = doc.activity_schedule('mail.mail_activity_data_todo', note=note,
                                      date_deadline=doc.review_date,
                                      user_id=self.proprietaire.id)
        recent = doc.activity_schedule('mail.mail_activity_data_todo', note=note,
                                       date_deadline=doc.review_date,
                                       user_id=self.proprietaire.id)

        self.env['project.document']._cron_check_document_reviews()

        self.assertEqual(doc.activity_ids, recent)
        self.assertIn('(60 jours)', recent.note)
        self.assertFalse(vieux.exists() and vieux.active)

    def test_marking_reviewed_closes_the_open_review_reminder(self):
        """La révision faite ferme son rappel, pas l'alerte d'expiration."""
        doc = self._document(
            'TEST-FERME',
            review_date=self.aujourdhui + timedelta(days=5),
            expiration_date=self.aujourdhui + timedelta(days=6),
            review_interval_months=12,
        )
        self.env['project.document']._cron_check_document_reviews()
        self.assertEqual(len(doc.activity_ids), 2)

        rappel = doc.activity_ids.filtered(lambda a: 'Rappel de révision' in a.note)
        echeance_avant = str(doc.review_date)
        doc.action_mark_reviewed()

        self.assertEqual(len(doc.activity_ids), 1)
        self.assertIn("Alerte d'expiration", doc.activity_ids.note)
        # Fermé AVANT la nouvelle date : le fil garde l'échéance de la révision faite.
        fait = self.env['mail.message'].search([
            ('model', '=', 'project.document'), ('res_id', '=', doc.id),
            ('mail_activity_type_id', '!=', False)], order='id desc', limit=1)
        self.assertIn(echeance_avant, str(fait.body))
        self.assertNotIn(str(doc.review_date), str(fait.body))
        self.assertTrue(rappel)

    def test_a_past_deadline_raises_nothing(self):
        """La borne ``> aujourd'hui`` exclut le passé, par conception."""
        doc = self._document(
            'TEST-PASSE', review_date=self.aujourdhui - timedelta(days=1))
        self.env['project.document']._cron_check_document_reviews()
        self.assertFalse(doc.activity_ids)

    def test_an_archived_document_raises_nothing(self):
        doc = self._document(
            'TEST-ARCHIVE', state='archived',
            review_date=self.aujourdhui + timedelta(days=10))
        self.env['project.document']._cron_check_document_reviews()
        self.assertFalse(doc.activity_ids)

    def test_marking_reviewed_rearms_review_but_not_expiration(self):
        """Réviser un document ne repousse pas sa date d'expiration.

        Donc son drapeau d'expiration ne doit pas être réarmé : sinon l'alerte
        repartirait à chaque révision, pour une échéance qui n'a pas bougé.
        """
        doc = self._document(
            'TEST-REARME',
            review_date=self.aujourdhui + timedelta(days=50),
            expiration_date=self.aujourdhui + timedelta(days=80),
        )
        self.env['project.document']._cron_check_document_reviews()
        self.assertTrue(doc.review_reminder_sent_90)
        self.assertTrue(doc.expiration_reminder_sent_90)

        doc.action_mark_reviewed()

        self.assertFalse(doc.review_reminder_sent_90)
        self.assertTrue(doc.expiration_reminder_sent_90)


class TestDailyMaintenance(DocumentCronCase):

    def test_the_single_cron_runs_the_three_passes(self):
        self._allumer_distribution()
        appelees = []
        Document = self.env['project.document']
        Distribution = self.env['project.document.distribution']

        with patch.object(type(Distribution), '_cron_check_pending_acknowledgments',
                          lambda self: appelees.append('accuses')), \
             patch.object(type(Document), '_cron_check_document_reviews',
                          lambda self: appelees.append('revisions')), \
             patch.object(type(Document), '_cron_check_outdated_client_docs',
                          lambda self: appelees.append('obsoletes')):
            Document._cron_document_maintenance()

        self.assertEqual(appelees, ['accuses', 'revisions', 'obsoletes'])

    def test_a_failing_pass_does_not_stop_the_others(self):
        """C'est la contrepartie de la fusion.

        Trois tâches planifiées, c'était trois transactions : l'échec de l'une
        laissait les deux autres travailler. Une seule tâche sans point de
        reprise perdrait cette propriété en silence.
        """
        self._allumer_distribution()
        appelees = []
        Document = self.env['project.document']
        Distribution = self.env['project.document.distribution']

        def qui_leve(self):
            appelees.append('revisions')
            raise ValueError('panne simulée dans la passe des révisions')

        with patch.object(type(Distribution), '_cron_check_pending_acknowledgments',
                          lambda self: appelees.append('accuses')), \
             patch.object(type(Document), '_cron_check_document_reviews', qui_leve), \
             patch.object(type(Document), '_cron_check_outdated_client_docs',
                          lambda self: appelees.append('obsoletes')):
            Document._cron_document_maintenance()

        self.assertEqual(appelees, ['accuses', 'revisions', 'obsoletes'])

    def test_a_failing_pass_leaves_no_half_written_state(self):
        """Le point de reprise défait ce que la passe fautive avait écrit."""
        doc = self._document(
            'TEST-REPRISE', review_date=self.aujourdhui + timedelta(days=50))
        Document = self.env['project.document']

        def ecrit_puis_leve(self):
            self.env['project.document'].search([
                ('code', '=', 'TEST-REPRISE')]).write({'external_url': 'perdu'})
            raise ValueError('panne après écriture')

        with patch.object(type(Document), '_cron_check_document_reviews',
                          ecrit_puis_leve):
            Document._cron_document_maintenance()

        self.assertNotEqual(doc.external_url, 'perdu')

    def test_the_maintenance_pass_actually_creates_the_reminders(self):
        """Bout en bout : la tâche unique produit ce que les trois produisaient.

        Les deux dates sont posées entre 60 et 90 jours, donc chacune ne tombe
        que dans le palier 90 : deux activités, pas une de plus.
        """
        doc = self._document(
            'TEST-BOUT-EN-BOUT',
            review_date=self.aujourdhui + timedelta(days=80),
            expiration_date=self.aujourdhui + timedelta(days=85),
        )
        self.env['project.document']._cron_document_maintenance()
        self.assertEqual(len(doc.activity_ids), 2)


class TestCronInventory(TransactionCase):
    """Ce que le module doit planifier, et rien de plus."""

    def test_the_merged_crons_are_gone_and_the_new_one_is_there(self):
        entretien = self.env.ref(
            'project_knowledge_matrix.ir_cron_document_daily_maintenance',
            raise_if_not_found=False)
        self.assertTrue(entretien, "La tâche d'entretien quotidien est absente")
        # Ce que le module LIVRE se lit dans son fichier de données, pas dans la
        # base : l'enregistrement est en noupdate, donc une montée ne réécrit ni
        # `active` ni l'intervalle. En base, ils disent ce qu'un administrateur (ou
        # un environnement d'essai, qui éteint toutes les tâches planifiées) en a
        # fait depuis.
        # Une seule déclaration dans TOUT le module : une reprise ailleurs (autre
        # fichier, <function name="write">) l'éteindrait sans que ce fichier-ci bouge.
        manifeste = get_manifest('project_knowledge_matrix')
        declarations = []
        for chemin in manifeste['data']:
            if not chemin.endswith('.xml'):
                continue
            with file_open('project_knowledge_matrix/' + chemin, 'rb') as fichier:
                arbre = etree.parse(fichier)
            for noeud in arbre.iter(etree.Element):
                if 'ir_cron_document_daily_maintenance' in (noeud.get('id') or '') + (
                        noeud.get('ref') or '') + (noeud.get('eval') or ''):
                    declarations.append((chemin, noeud))
        self.assertEqual([c for c, _n in declarations], ['data/document_cron.xml'],
                         "Tâche d'entretien : une déclaration, aucune reprise")
        livre = declarations[0][1]
        self.assertEqual(livre.tag, 'record')
        champs = {champ.get('name'): (champ.get('eval') or champ.text or '').strip()
                  for champ in livre.iter('field')}
        # Sans champ `active`, le défaut d'ir.cron est vrai.
        self.assertIn(champs.get('active', 'True'), ('True', '1'), "livrée éteinte")
        self.assertEqual(
            (champs.get('interval_number'), champs.get('interval_type')), ('1', 'days'))

        for ancienne in ('ir_cron_document_pending_acknowledgments',
                         'ir_cron_document_review_expiration',
                         'ir_cron_document_outdated_client_docs'):
            with self.subTest(cron=ancienne):
                self.assertFalse(
                    self.env.ref(f'project_knowledge_matrix.{ancienne}',
                                 raise_if_not_found=False),
                    f'{ancienne} tourne encore à côté de l\'entretien quotidien : '
                    'chaque activité serait créée deux fois.',
                )

    def test_every_cron_of_the_module_points_at_a_method_that_exists(self):
        """Un cron dont la méthode a été renommée échoue en silence, une fois par jour."""
        donnees = self.env['ir.model.data'].search([
            ('module', '=', 'project_knowledge_matrix'),
            ('model', '=', 'ir.cron'),
        ])
        crons = self.env['ir.cron'].browse(donnees.mapped('res_id')).exists()
        self.assertTrue(crons, 'Aucune tâche planifiée recensée pour le module')

        fautifs = []
        for cron in crons:
            code = (cron.code or '').strip()
            if not code.startswith('model.') or not code.endswith('()'):
                continue
            methode = code[len('model.'):-2]
            modele = self.env.get(cron.model_id.model)
            if modele is None or not hasattr(modele, methode):
                fautifs.append(f'{cron.cron_name} → {cron.model_id.model}.{methode}')
        self.assertFalse(fautifs, 'Tâches pointant une méthode absente : %s' % fautifs)


class TestAssigneVivantDesRappels(DocumentCronCase):
    """Le rappel ne s'adresse jamais à un compte archivé.

    L'entretien quotidien tourne sous ``__system__`` (uid 1), archivé dans toute base :
    le repli ``doc.owner_id or doc.author_id or self.env.user`` posait les rappels sur
    ce compte, que personne n'ouvre.
    """

    def test_un_auteur_archive_ne_recoit_pas_le_rappel_de_revision(self):
        archive = self.env['res.users'].create({
            'name': 'Auteur archivé', 'login': 'auteur.archive.essai',
        })
        doc = self._document('TEST-VIVANT-ARCH', owner_id=False, author_id=archive.id,
                             review_date=self.aujourdhui + timedelta(days=90))
        archive.active = False

        self.env['project.document']._cron_check_document_reviews()

        activites = self.env['mail.activity'].search([
            ('res_model', '=', 'project.document'), ('res_id', '=', doc.id)])
        self.assertTrue(activites, 'le rappel à 90 jours doit exister')
        self.assertTrue(all(activites.mapped('user_id.active')),
                        'aucun rappel ne doit viser un compte archivé')

    def test_un_proprietaire_vivant_garde_la_priorite(self):
        """La garde ne change pas l'ordre : propriétaire d'abord, auteur ensuite."""
        autre = self.env['res.users'].create({
            'name': 'Auteur second', 'login': 'auteur.second.essai',
        })
        doc = self._document('TEST-VIVANT-PRIO', author_id=autre.id,
                             review_date=self.aujourdhui + timedelta(days=90))

        self.env['project.document']._cron_check_document_reviews()

        activites = self.env['mail.activity'].search([
            ('res_model', '=', 'project.document'), ('res_id', '=', doc.id)])
        self.assertEqual(activites.mapped('user_id'), self.proprietaire)
