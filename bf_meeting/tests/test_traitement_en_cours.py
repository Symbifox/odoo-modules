"""Le compte rendu existe dès la prise en charge de l'enregistrement.

Le processeur ouvre une fiche « en traitement » à la mise en file, la fait
avancer, puis la remplit sur place. Ces essais gardent sept promesses :

* **la fiche échappe par sa forme aux lecteurs de comptes rendus** : sans
  fichier source, sans type de source, sans état de rapport, sans projet. Les
  domaines des lecteurs connus (un script qui cherche le compte rendu d'un
  fichier, la liste des brouillons, le tableau de bord) ne la trouvent pas ;
* **elle se remplit sur place** : même identifiant, et le compte rendu rempli
  est celui qu'une création aurait donné (brouillon, société et destinataires
  du projet, préférence d'échange) ;
* **un traitement repris reprend sa fiche**, et un fichier qui a déjà son
  compte rendu n'en ouvre pas ;
* **rien d'autre que le processeur n'écrit dessus**, et aucun geste de compte
  rendu ne part (envoi, révision, raffinage), même par RPC ;
* **seuls les gestionnaires la voient** ;
* **un échec reste rouge jusqu'à l'acquittement**, qui archive sans supprimer ;
* **le voyant peut toujours s'éteindre** : un traitement sans signe de vie
  passe en échec, donc acquittable.

Tout passe par un compte gestionnaire sans sudo, comme le processeur en
production : en superusager, aucune garde ne jouerait et l'essai ne mesurerait
rien.
"""

from datetime import timedelta

from dateutil.relativedelta import relativedelta
from unittest.mock import patch

from lxml import etree

from odoo import Command, fields
from odoo.exceptions import AccessError, UserError
from odoo.tests import TransactionCase, new_test_user, tagged
from odoo.tools.safe_eval import safe_eval

from odoo.addons.bf_meeting.models.meeting_record_processing import (
    PROCESSING_QUEUED_STALE_HOURS,
    PROCESSING_STALE_HOURS,
    PROCESSING_SUMMARY,
)

FICHIER = '2026-12-04 20-28-42 - Séance témoin (Talk essai).webm'

GESTES = (
    'action_set_reviewed',
    'action_send_report',
    'action_send_report_direct',
    'action_send_report_auto',
    'action_mark_report_sent_manually',
    'action_open_refine_wizard',
    'action_refine_meeting',
    'action_auto_refine',
    'action_import_attendance',
)


@tagged('post_install', '-at_install')
class TestTraitementEnCours(TransactionCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.robot = new_test_user(
            cls.env, login='essai-robot-traitement', name='Processeur témoin',
            email='robot@essai.test',
            groups='base.group_user,bf_meeting.group_meeting_manager')
        cls.simple = new_test_user(
            cls.env, login='essai-simple-traitement', name='Utilisatrice témoin',
            email='simple@essai.test',
            groups='base.group_user,bf_meeting.group_meeting_user')
        cls.destinataire = cls.env['res.partner'].create({
            'name': 'Alice Exemple', 'email': 'alice@essai.test'})
        cls.projet = cls.env['project.project'].create({
            'name': 'Projet témoin',
            'meeting_report_recipient_ids': [Command.set(cls.destinataire.ids)],
        })
        # Comme le processeur : gestionnaire, sans sudo.
        cls.Processeur = cls.env['meeting.record'].with_user(cls.robot)

    # ── Outils ────────────────────────────────────────────────────────────

    def _ouvrir(self, fichier=FICHIER, **extra):
        vals = dict({'filename': fichier, 'title': 'Séance témoin'}, **extra)
        fiche_id = self.Processeur.bf_processing_open(vals)
        self.assertIsInstance(fiche_id, int)
        return self.Processeur.browse(fiche_id)

    def _contenu(self, **extra):
        return dict({
            'project_id': self.projet.id,
            'date': '2026-12-04 20:30:00',
            'room_name': 'Séance témoin',
            'summary': 'Ce qui s\'est dit.',
            'verbatim': 'Bonjour.',
            'duration_minutes': 42,
            'source_filename': FICHIER,
            'source_type': 'audio',
        }, **extra)

    def _courriels(self):
        return self.env['mail.mail'].sudo().search_count([])

    # ── La forme de la fiche ──────────────────────────────────────────────

    def test_la_fiche_ouverte_n_a_rien_d_un_compte_rendu(self):
        fiche = self._ouvrir()
        self.assertTrue(fiche.id)
        self.assertEqual(fiche.processing_state, 'queued')
        self.assertEqual(fiche.processing_filename, FICHIER)
        self.assertTrue(fiche.processing_started)
        self.assertEqual(fiche.room_name, 'Séance témoin')
        self.assertEqual(fiche.summary, PROCESSING_SUMMARY)
        self.assertFalse(fiche.source_filename, "un lecteur qui cherche le compte rendu du fichier la trouverait")
        self.assertFalse(fiche.source_type)
        self.assertFalse(fiche.report_state, "elle passerait pour un brouillon")
        self.assertFalse(fiche.project_id)
        self.assertFalse(fiche.report_recipient_ids)
        self.assertTrue(fiche.active)

    def test_les_lecteurs_connus_ne_la_trouvent_pas(self):
        fiche = self._ouvrir()
        Record = self.env['meeting.record']
        domaines = {
            'compte rendu du fichier (scripts de l\'hôte, garde anti-doublon)':
                [('source_filename', '=', FICHIER)],
            'comptes rendus de plusieurs fichiers': [('source_filename', 'in', [FICHIER])],
            'appels à lier': [('source_filename', 'like', '2026%')],
            'brouillons': [('report_state', '=', 'draft')],
            'non envoyés (accueil)': [('report_state', 'in', ['draft', 'reviewed'])],
            'transcriptions texte': [('source_type', '=', 'text')],
        }
        for nom, domaine in domaines.items():
            self.assertNotIn(fiche.id, Record.search(domaine).ids, nom)
        # Et elle est bien dans la liste de tous les comptes rendus.
        self.assertIn(fiche.id, Record.search([]).ids)

    def test_le_tableau_de_bord_l_ignore_puis_la_compte(self):
        fiche = self._ouvrir()
        self.env.flush_all()
        Ligne = self.env['meeting.dashboard.line']
        self.assertFalse(Ligne.search([('record_id', '=', fiche.id)]),
                         "une fiche en traitement n'est pas un compte rendu à réviser")
        fiche.bf_processing_fill(self._contenu())
        self.env.flush_all()
        Ligne.invalidate_model()
        self.assertTrue(Ligne.search([('record_id', '=', fiche.id)]),
                        "remplie, elle est un compte rendu comme un autre")

    def test_le_delai_median_ne_compte_pas_la_fiche(self):
        # 18.0.3.83.0 : le taux sur 30 jours cède la place au délai
        # médian rencontre → CR envoyé ; la garde reste la même.
        Tableau = self.env['meeting.dashboard']
        total = lambda: Tableau.get_dashboard_data()['kpis']['median_sample_90d']  # noqa: E731
        avant = total()
        fiche = self._ouvrir()
        maintenant = fields.Datetime.now()
        # Une fiche en file depuis deux jours, marquée envoyée : dans la fenêtre.
        fiche.sudo().write({'date': maintenant - timedelta(days=2),
                            'report_state': 'sent', 'report_sent_date': maintenant})
        self.env.flush_all()
        self.assertEqual(total(), avant, "une fiche en traitement compte au délai d'envoi")
        fiche.sudo().write({'processing_state': False})
        self.env.flush_all()
        self.assertEqual(total(), avant + 1)

    # ── Ouvrir, reprendre ─────────────────────────────────────────────────

    def test_un_traitement_repris_reprend_sa_fiche(self):
        fiche = self._ouvrir()
        fiche.bf_processing_fail('Whisper injoignable')
        self.assertEqual(fiche.processing_state, 'failed')
        reprise = self._ouvrir()
        self.assertEqual(reprise, fiche, "une seconde fiche pour le même fichier")
        self.assertEqual(fiche.processing_state, 'queued')
        self.assertFalse(fiche.processing_error)
        self.assertEqual(self.env['meeting.record'].search_count(
            [('processing_filename', '=', FICHIER)]), 1)

    def test_un_fichier_deja_rendu_n_ouvre_pas_de_fiche(self):
        self.env['meeting.record'].create({
            'room_name': 'Déjà rendu', 'date': '2026-12-04 20:30:00',
            'source_filename': FICHIER})
        avant = self.env['meeting.record'].search_count([])
        self.assertEqual(self.Processeur.bf_processing_open({'filename': FICHIER}), 0)
        self.assertEqual(self.env['meeting.record'].search_count([]), avant)

    def test_le_processeur_retrouve_la_fiche_d_un_fichier(self):
        """La réponse à l'ouverture s'est perdue : pour fermer la fiche, le
        processeur la cherche par son fichier. La recherche n'ouvre rien."""
        avant = self.env['meeting.record'].with_context(active_test=False).search_count([])
        self.assertEqual(self.Processeur.bf_processing_find(FICHIER), 0)
        self.assertEqual(self.Processeur.bf_processing_find(''), 0)
        self.assertEqual(self.Processeur.bf_processing_find(False), 0)
        self.assertEqual(
            self.env['meeting.record'].with_context(active_test=False).search_count([]), avant)
        fiche = self._ouvrir()
        self._ouvrir('voisine-traitement.mp3')
        self.assertEqual(self.Processeur.bf_processing_find(FICHIER), fiche.id)
        self.assertEqual(self.Processeur.bf_processing_find('  %s ' % FICHIER), fiche.id)
        fiche.bf_processing_fail('motif')
        self.assertEqual(self.Processeur.bf_processing_find(FICHIER), fiche.id)
        # Acquittée, elle est close : il n'y a plus rien à fermer.
        fiche.action_processing_acknowledge()
        self.assertEqual(self.Processeur.bf_processing_find(FICHIER), 0)

    def test_un_compte_rendu_n_est_pas_une_fiche_a_retrouver(self):
        fiche = self._ouvrir()
        fiche.bf_processing_fill(self._contenu())
        self.assertEqual(self.Processeur.bf_processing_find(FICHIER), 0)

    def test_un_usager_simple_ne_cherche_pas_de_fiche(self):
        self._ouvrir()
        with self.assertRaises(AccessError):
            self.env['meeting.record'].with_user(self.simple).bf_processing_find(FICHIER)

    def test_sans_nom_de_fichier_rien_ne_s_ouvre(self):
        self.assertEqual(self.Processeur.bf_processing_open({'title': 'Sans fichier'}), 0)

    def test_le_type_d_appel_suit_et_un_type_inconnu_est_ecarte(self):
        appel = self._ouvrir('rec_1_essai_15145550100@261204_204525.mp3', meeting_type='phone')
        self.assertEqual(appel.meeting_type, 'phone')
        autre = self._ouvrir('autre-traitement.mp3', meeting_type='inconnu')
        self.assertTrue(autre.meeting_type)
        self.assertNotEqual(autre.meeting_type, 'inconnu')

    # ── Avancer ───────────────────────────────────────────────────────────

    def test_la_fiche_avance_d_etape_en_etape(self):
        fiche = self._ouvrir()
        for etape in ('transcribing', 'correcting', 'writing'):
            self.assertIs(fiche.bf_processing_stage(etape), True)
            self.assertEqual(fiche.processing_state, etape)
        with self.assertRaises(UserError):
            fiche.bf_processing_stage('failed')
        with self.assertRaises(UserError):
            fiche.bf_processing_stage('nimporte')

    def test_une_etape_ne_touche_pas_un_vrai_compte_rendu(self):
        vrai = self.Processeur.create({
            'room_name': 'Vrai compte rendu', 'date': '2026-12-04 20:30:00'})
        self.assertIs(vrai.bf_processing_stage('writing'), False)
        self.assertIs(vrai.bf_processing_fail('rien'), False)
        self.assertIs(vrai.bf_processing_discard(), False)
        self.assertTrue(vrai.exists())
        self.assertFalse(vrai.processing_state)
        self.assertEqual(vrai.report_state, 'draft')

    # ── Remplir ───────────────────────────────────────────────────────────

    def test_la_fiche_se_remplit_sur_place(self):
        fiche = self._ouvrir()
        fiche.bf_processing_stage('writing')
        fiche_id = fiche.id
        self.assertIs(fiche.bf_processing_fill(self._contenu()), True)
        self.assertEqual(fiche.id, fiche_id)
        self.assertFalse(fiche.processing_state)
        self.assertEqual(fiche.report_state, 'draft')
        self.assertEqual(fiche.source_filename, FICHIER)
        self.assertEqual(fiche.source_type, 'audio')
        self.assertEqual(fiche.project_id, self.projet)
        self.assertEqual(fiche.summary, 'Ce qui s\'est dit.')
        self.assertEqual(fiche.duration_minutes, 42)
        self.assertEqual(fiche.report_recipient_ids, self.destinataire,
                         "les destinataires par défaut du projet, comme à la création")
        self.assertEqual(fiche.processing_filename, FICHIER)
        self.assertTrue(fiche.processing_started)

    def test_le_compte_rendu_rempli_egale_un_compte_rendu_cree(self):
        """Ce que `create()` pose, le remplissage le pose aussi."""
        self.env.company.sudo().meeting_exchange_default = False
        fiche = self._ouvrir()
        # La préférence se lit au remplissage, pas à l'ouverture de la fiche.
        self.env.company.sudo().meeting_exchange_default = True
        fiche.bf_processing_fill(self._contenu())
        cree = self.Processeur.create(self._contenu(source_filename='autre-traitement.webm'))
        for champ in ('name', 'report_state', 'project_id', 'company_id',
                      'report_recipient_ids', 'exchange_include_json', 'source_type',
                      'duration_minutes', 'summary', 'refine_state', 'meeting_type',
                      'lang', 'active'):
            self.assertEqual(fiche[champ], cree[champ], champ)
        self.assertTrue(fiche.exchange_include_json)

    def test_la_langue_envoyee_reste_figee_comme_a_la_creation(self):
        """`create()` fige toute langue fournie ; `write()` ne la fige que si elle
        diffère de la règle. Égale à la règle au remplissage, elle redeviendrait
        suiveuse et basculerait au premier changement de projet."""
        regle = self.Processeur.create(self._contenu(source_filename='regle-traitement.webm')).lang
        self.assertTrue(regle)
        cree = self.Processeur.create(self._contenu(
            source_filename='langue-traitement.webm', lang=regle))
        self.assertTrue(cree.lang_manual, "la création ne fige plus : l'essai ne mesure rien")
        fiche = self._ouvrir()
        fiche.bf_processing_fill(self._contenu(lang=regle))
        self.assertEqual(fiche.lang, regle)
        self.assertTrue(fiche.lang_manual)
        # Sans langue envoyée, rien n'est figé, comme à la création.
        suiveuse = self._ouvrir('suiveuse-traitement.mp3')
        suiveuse.bf_processing_fill(self._contenu(source_filename='suiveuse-traitement.mp3'))
        self.assertFalse(suiveuse.lang_manual)

    def test_le_titre_du_compte_rendu_n_est_pas_celui_de_la_fiche(self):
        """Le titre est un calcul qui garde ce qu'il trouve."""
        fiche = self._ouvrir(title='2026-12-04 20-28-42 - Titre provisoire')
        self.assertIn('Titre provisoire', fiche.name)
        fiche.bf_processing_fill(self._contenu())
        self.assertEqual(fiche.name, 'Séance témoin — 2026-12-04')
        # Sans salon ni date dans les valeurs, le titre se recalcule quand même.
        autre = self._ouvrir('autre-traitement.mp3', title='Autre titre')
        autre.bf_processing_fill({'summary': 'Résumé seul'})
        self.env.flush_all()
        self.assertTrue(autre.name)
        # Un titre envoyé par le processeur est gardé tel quel.
        nomme = self._ouvrir('nomme-traitement.mp3')
        nomme.bf_processing_fill(self._contenu(name='Titre choisi',
                                               source_filename='nomme-traitement.mp3'))
        self.assertEqual(nomme.name, 'Titre choisi')

    def test_le_remplissage_ne_note_rien_au_fil(self):
        """Une création ne laisse pas de suivi de champs : le remplissage non plus."""
        fiche = self._ouvrir()
        fiche.bf_processing_stage('writing')
        # L'ouverture et le remplissage sont deux appels du processeur, donc
        # deux transactions : on joue ici la fin de la première. Sans cela,
        # Odoo ne suit aucun champ d'un enregistrement né dans la transaction,
        # et l'essai passerait sans rien mesurer.
        self.env.flush_all()
        self.env.cr.precommit.run()
        Message = self.env['mail.message'].sudo()
        domaine = [('model', '=', 'meeting.record'), ('res_id', '=', fiche.id)]
        avant = Message.search_count(domaine)
        fiche.bf_processing_fill(self._contenu())
        self.env.flush_all()
        self.env.cr.precommit.run()
        self.assertEqual(Message.search_count(domaine), avant)
        # Témoin : une écriture ordinaire, elle, laisse bien son suivi.
        fiche.write({'room_name': 'Titre corrigé à la main'})
        self.env.flush_all()
        self.env.cr.precommit.run()
        self.assertEqual(Message.search_count(domaine), avant + 1)

    def _projet_d_une_autre_societe(self):
        """Le processeur n'est membre que de sa société ; la préférence d'échange
        est celle de la société du PROJET, qu'il n'a pas le droit de lire."""
        Societe = self.env['res.company']
        autre = Societe.search([('id', 'not in', self.robot.company_ids.ids)], limit=1) \
            or Societe.create({'name': 'Autre société témoin'})
        self.assertNotIn(autre, self.robot.company_ids)
        autre.sudo().meeting_exchange_default = True
        self.env.company.sudo().meeting_exchange_default = False
        ailleurs = self.env['project.project'].create({
            'name': 'Projet d\'une autre société', 'company_id': autre.id})
        return autre, ailleurs

    def _transaction_neuve(self):
        """Deux appels du processeur sont deux transactions : sans vider le
        cache, les valeurs lues ici en superusager masqueraient un refus."""
        self.env.flush_all()
        self.env.invalidate_all()

    def test_un_projet_d_une_autre_societe_se_remplit(self):
        autre, ailleurs = self._projet_d_une_autre_societe()
        fiche = self._ouvrir()
        self._transaction_neuve()
        self.assertIs(fiche.bf_processing_fill(self._contenu(project_id=ailleurs.id)), True)
        self.assertEqual(fiche.company_id, autre)
        self.assertTrue(fiche.exchange_include_json)

    def test_un_projet_d_une_autre_societe_se_cree(self):
        """Hors fiche aussi : la création directe refusait ces projets."""
        autre, ailleurs = self._projet_d_une_autre_societe()
        self._transaction_neuve()
        cree = self.Processeur.create(self._contenu(
            project_id=ailleurs.id, source_filename='autre-societe-traitement.webm'))
        self.assertEqual(cree.company_id, autre)
        self.assertTrue(cree.exchange_include_json)

    def test_un_resume_absent_efface_la_phrase_d_attente(self):
        fiche = self._ouvrir()
        contenu = self._contenu()
        del contenu['summary']
        fiche.bf_processing_fill(contenu)
        self.assertFalse(fiche.summary, "la phrase d'attente resterait dans un vrai compte rendu")

    def test_un_second_remplissage_est_refuse(self):
        fiche = self._ouvrir()
        self.assertIs(fiche.bf_processing_fill(self._contenu()), True)
        self.assertIs(fiche.bf_processing_fill(self._contenu(summary='Écrasé')), False)
        self.assertEqual(fiche.summary, 'Ce qui s\'est dit.')

    def test_une_fiche_en_echec_ou_archivee_ne_se_remplit_pas(self):
        echec = self._ouvrir()
        echec.bf_processing_fail('Claude muet')
        self.assertIs(echec.bf_processing_fill(self._contenu()), False)
        self.assertEqual(echec.processing_state, 'failed')
        self.assertIs(self.Processeur.browse(999999999).bf_processing_fill(self._contenu()), False)
        # Archivée alors que le traitement courait encore (un superusager, une
        # reprise de données) : elle ne se remplit pas davantage.
        archivee = self._ouvrir('archivee-traitement.mp3')
        archivee.sudo().write({'active': False})
        self.assertEqual(archivee.processing_state, 'queued')
        self.assertIs(archivee.bf_processing_fill(self._contenu()), False)
        self.assertFalse(archivee.report_state)

    def test_une_fiche_acquittee_ne_repart_pas(self):
        """Un signe de vie tardif la remettrait en traitement hors des listes."""
        fiche = self._ouvrir()
        fiche.bf_processing_fail('Claude muet')
        fiche.action_processing_acknowledge()
        self.assertIs(fiche.bf_processing_stage('transcribing'), False)
        self.assertEqual(fiche.processing_state, 'failed')
        self.assertIs(fiche.bf_processing_fail('autre motif'), False)
        self.assertEqual(fiche.processing_error, 'Claude muet')

    # ── La fiche ne survit pas au compte rendu de son fichier ─────────────

    def test_le_compte_rendu_cree_sans_sa_fiche_la_retire(self):
        """La réponse à l'ouverture s'est perdue : le processeur crée le compte
        rendu sans connaître la fiche, qui finirait « en échec » à tort."""
        orpheline = self._ouvrir()
        en_echec = self._ouvrir('echec-traitement.mp3')
        en_echec.bf_processing_fail('motif')
        voisine = self._ouvrir('voisine-traitement.mp3')
        cree = self.Processeur.create(self._contenu())
        self.assertTrue(cree.exists())
        self.assertFalse(orpheline.exists(), "la fiche reste à côté de son compte rendu")
        self.assertTrue(voisine.exists(), "la fiche d'un autre fichier a été retirée")
        self.Processeur.create(self._contenu(source_filename='echec-traitement.mp3'))
        self.assertFalse(en_echec.exists(), "un échec résolu reste rouge")

    def test_un_echec_acquitte_survit_au_compte_rendu_de_son_fichier(self):
        """L'échec acquitté est une trace : le fichier redéposé donne un compte
        rendu, le motif de l'échec d'avant reste sous « Échecs acquittés »."""
        ancien = self._ouvrir()
        ancien.bf_processing_fail('Claude muet')
        ancien.action_processing_acknowledge()
        self.Processeur.create(self._contenu())
        self.assertTrue(ancien.exists())
        self.assertEqual(ancien.processing_error, 'Claude muet')

    def test_un_menage_qui_leve_ne_coute_pas_le_compte_rendu(self):
        orpheline = self._ouvrir()
        Modele = self.env.registry['meeting.record']
        origine = Modele.unlink

        def leve(records):
            if records.sudo().exists().filtered('processing_state'):
                raise UserError("suppression refusée par un autre module")
            return origine(records)

        with patch.object(Modele, 'unlink', leve), \
                self.assertLogs('odoo.addons.bf_meeting.models.meeting_record_processing',
                                level='WARNING') as journal:
            cree = self.Processeur.create(self._contenu())
        self.assertTrue(cree.exists())
        self.assertEqual(cree.source_filename, FICHIER)
        self.assertTrue(orpheline.exists())
        self.assertIn('non retirées', journal.output[0])

    def test_le_remplissage_retire_une_seconde_fiche_du_meme_fichier(self):
        fiche = self._ouvrir()
        double = self.env['meeting.record'].create({
            'room_name': 'Double', 'date': '2026-12-04 20:30:00', 'report_state': False,
            'processing_state': 'queued', 'processing_filename': FICHIER})
        fiche.bf_processing_fill(self._contenu())
        self.assertTrue(fiche.exists())
        self.assertFalse(fiche.processing_state)
        self.assertFalse(double.exists())

    def test_un_usager_simple_ne_retire_la_fiche_de_personne(self):
        fiche = self._ouvrir()
        self.env['meeting.record'].with_user(self.simple).create({
            'room_name': 'Import', 'date': '2026-12-04 20:30:00', 'source_filename': FICHIER})
        self.assertTrue(fiche.exists())

    # ── Rien ne se rattache à une fiche en traitement ─────────────────────

    def _enfants(self, meeting):
        return (
            ('meeting.topic', {'meeting_id': meeting.id, 'name': 'Sujet'}),
            ('meeting.decision', {'meeting_id': meeting.id, 'name': 'Décision'}),
            ('meeting.attendance', {'meeting_id': meeting.id,
                                    'partner_id': self.destinataire.id}),
            ('project.task', {'meeting_id': meeting.id, 'name': 'Tâche',
                              'project_id': self.projet.id}),
        )

    def test_rien_ne_se_rattache_a_une_fiche_en_traitement(self):
        fiche = self._ouvrir()
        for qui in (self.robot, self.simple):
            for modele, vals in self._enfants(fiche):
                with self.subTest(modele=modele, qui=qui.login), \
                        self.assertRaisesRegex(UserError, "rien ne s'y rattache"):
                    self.env[modele].with_user(qui).create(vals)
        for modele, _vals in self._enfants(fiche):
            self.assertFalse(self.env[modele].search_count([('meeting_id', '=', fiche.id)]), modele)

    def test_rien_ne_se_deplace_vers_une_fiche_ni_ne_s_y_modifie(self):
        fiche = self._ouvrir()
        vrai = self.Processeur.create(self._contenu(source_filename='vrai-traitement.webm'))
        for modele, vals in self._enfants(vrai):
            enfant = self.env[modele].with_user(self.robot).create(vals)
            with self.subTest(modele=modele, cas='déplacé'):
                with self.assertRaisesRegex(UserError, "rien ne s'y rattache"):
                    enfant.write({'meeting_id': fiche.id})
                self.assertEqual(enfant.meeting_id, vrai)
        # Posé par le superusager, l'enfant d'une fiche ne se modifie pas non plus.
        for modele, vals in self._enfants(fiche)[:3]:
            enfant = self.env[modele].create(vals)
            champ = 'role' if modele == 'meeting.attendance' else 'name'
            with self.subTest(modele=modele, cas='modifié'), \
                    self.assertRaisesRegex(UserError, "rien ne s'y rattache"):
                enfant.with_user(self.robot).write({champ: 'Autre'})

    def test_un_defaut_de_contexte_ne_rattache_rien_non_plus(self):
        """`default_meeting_id` n'est pas dans les valeurs reçues : Odoo ne
        l'injecte qu'en créant. La garde le résout donc avant, et rien n'est écrit."""
        fiche = self._ouvrir()
        for qui in (self.robot, self.simple):
            for modele, vals in self._enfants(fiche):
                sans = {k: v for k, v in vals.items() if k != 'meeting_id'}
                with self.subTest(modele=modele, qui=qui.login), \
                        self.assertRaisesRegex(UserError, "rien ne s'y rattache"):
                    self.env[modele].with_user(qui).with_context(
                        default_meeting_id=fiche.id).create(sans)
        for modele, _vals in self._enfants(fiche):
            self.assertFalse(self.env[modele].search_count([('meeting_id', '=', fiche.id)]), modele)
        # Une valeur explicite prime sur le défaut, comme dans Odoo.
        libre = self.env['project.task'].with_user(self.robot).with_context(
            default_meeting_id=fiche.id).create(
                {'meeting_id': False, 'name': 'Tâche libre', 'project_id': self.projet.id})
        self.assertFalse(libre.meeting_id)
        # Sans fiche au bout, le même défaut rattache comme avant.
        vrai = self.Processeur.create(self._contenu(source_filename='vrai-traitement.webm'))
        for modele, vals in self._enfants(vrai):
            sans = {k: v for k, v in vals.items() if k != 'meeting_id'}
            enfant = self.env[modele].with_user(self.robot).with_context(
                default_meeting_id=vrai.id).create(sans)
            self.assertEqual(enfant.meeting_id, vrai, modele)

    def test_rien_ne_se_rattache_a_un_echec_acquitte(self):
        fiche = self._ouvrir()
        fiche.bf_processing_fail('motif')
        fiche.action_processing_acknowledge()
        self.assertFalse(fiche.active)
        for modele, vals in self._enfants(fiche):
            with self.subTest(modele=modele), \
                    self.assertRaisesRegex(UserError, "rien ne s'y rattache"):
                self.env[modele].with_user(self.robot).create(vals)

    def _ordre_du_jour(self, **extra):
        return dict({'project_id': self.projet.id, 'date': '2026-12-04 20:30:00',
                     'meeting_type': 'video'}, **extra)

    def test_un_ordre_du_jour_ne_se_lie_pas_a_une_fiche(self):
        """Lié, il passerait « terminé » pour un compte rendu qui n'existe pas."""
        fiche = self._ouvrir()
        Odj = self.env['meeting.agenda'].with_user(self.robot).with_context(
            skip_auto_refine=True)
        with self.subTest(cas='créé'), \
                self.assertRaisesRegex(UserError, "rien ne s'y rattache"):
            Odj.create(self._ordre_du_jour(meeting_record_id=fiche.id))
        with self.subTest(cas='créé par défaut de contexte'), \
                self.assertRaisesRegex(UserError, "rien ne s'y rattache"):
            Odj.with_context(default_meeting_record_id=fiche.id).create(self._ordre_du_jour())
        odj = Odj.create(self._ordre_du_jour())
        with self.subTest(cas='lié'):
            with self.assertRaisesRegex(UserError, "rien ne s'y rattache"):
                odj.write({'meeting_record_id': fiche.id, 'state': 'done'})
            self.assertFalse(odj.meeting_record_id)
        self.assertFalse(self.env['meeting.agenda'].search_count(
            [('meeting_record_id', '=', fiche.id)]))
        # Une fois la fiche remplie, l'ordre du jour s'y lie.
        fiche.bf_processing_fill(self._contenu())
        odj.write({'meeting_record_id': fiche.id})
        self.assertEqual(odj.meeting_record_id, fiche)

    def test_un_element_de_matrice_ne_se_lie_pas_a_une_fiche(self):
        fiche = self._ouvrir()
        vrai = self.Processeur.create(self._contenu(source_filename='vrai-traitement.webm'))
        expert = new_test_user(
            self.env, login='essai-matrice-traitement', name='Matrice témoin',
            email='matrice@essai.test',
            groups='base.group_user,bf_meeting.group_meeting_manager,'
                   'project_knowledge_matrix.group_knowledge_user')
        section = self.env['project.knowledge.section'].create(
            {'name': 'Section', 'code': 'TTRT'})
        matrice = self.env['project.knowledge.matrix'].create(
            {'name': 'Matrice', 'project_id': self.projet.id})
        # Les éléments d'une matrice ne s'ouvrent qu'aux membres de son projet.
        self.projet.message_subscribe(partner_ids=expert.partner_id.ids)
        Element = self.env['project.knowledge.item'].with_user(expert)

        def element(code, **extra):
            return dict({'decision_id': code, 'name': 'Élément %s' % code,
                         'matrix_id': matrice.id, 'section_id': section.id}, **extra)

        with self.subTest(cas='créé'), \
                self.assertRaisesRegex(UserError, "rien ne s'y rattache"):
            Element.create(element('Q1', meeting_ids=[Command.link(fiche.id)]))
        with self.subTest(cas='créé par défaut de contexte'), \
                self.assertRaisesRegex(UserError, "rien ne s'y rattache"):
            Element.with_context(default_meeting_ids=[Command.link(fiche.id)]).create(
                element('Q2'))
        libre = Element.create(element('Q3', meeting_ids=[Command.link(vrai.id)]))
        for commande in (Command.link(fiche.id), Command.set([vrai.id, fiche.id])):
            with self.subTest(cas='lié', commande=commande[0]), \
                    self.assertRaisesRegex(UserError, "rien ne s'y rattache"):
                libre.write({'meeting_ids': [commande]})
        # Le refus défait l'écriture lui-même : rien ne reste, même pour un
        # appelant qui attrape l'erreur.
        with self.subTest(cas='rien ne reste du lien'):
            self.assertEqual(libre.meeting_ids, vrai)
        with self.subTest(cas='rien ne reste de la création'):
            self.assertFalse(self.env['project.knowledge.item'].search_count(
                [('matrix_id', '=', matrice.id), ('decision_id', '=', 'Q1')]))
        with self.subTest(cas='rien ne pend à la fiche'):
            self.assertFalse(self.env['project.knowledge.item'].search_count(
                [('meeting_ids', 'in', fiche.ids)]))
        # Sans toucher au lien, un élément s'écrit comme avant.
        libre.write({'name': 'Élément renommé'})
        self.assertEqual(libre.name, 'Élément renommé')
        # Une fois la fiche remplie, l'élément s'y lie.
        fiche.bf_processing_fill(self._contenu())
        libre.write({'meeting_ids': [Command.link(fiche.id)]})
        self.assertEqual(libre.meeting_ids, vrai | fiche)

    def test_le_refus_de_rattachement_ne_dit_rien_de_la_fiche(self):
        fiche = self._ouvrir(title='Titre confidentiel')
        with self.assertRaises(UserError) as refus:
            self.env['meeting.topic'].with_user(self.simple).create(
                {'meeting_id': fiche.id, 'name': 'Sujet'})
        self.assertNotIn('confidentiel', str(refus.exception))

    def test_une_fois_remplie_tout_se_rattache(self):
        fiche = self._ouvrir()
        fiche.bf_processing_fill(self._contenu())
        for modele, vals in self._enfants(fiche):
            enfant = self.env[modele].with_user(self.robot).create(vals)
            self.assertEqual(enfant.meeting_id, fiche, modele)
            champ = 'role' if modele == 'meeting.attendance' else 'name'
            enfant.write({champ: 'Autre'})

    def test_le_remplissage_ne_pose_pas_les_champs_de_traitement(self):
        fiche = self._ouvrir()
        fiche.bf_processing_fill(self._contenu(
            processing_state='failed', processing_error='glissé', processing_filename='x'))
        self.assertFalse(fiche.processing_state)
        self.assertFalse(fiche.processing_error)
        self.assertEqual(fiche.processing_filename, FICHIER)

    def test_un_remplissage_qui_leve_laisse_la_fiche_en_traitement(self):
        fiche = self._ouvrir()
        fiche.bf_processing_stage('writing')
        with self.assertRaises(ValueError), self.env.cr.savepoint():
            fiche.bf_processing_fill(self._contenu(meeting_type='inexistant'))
        fiche.invalidate_recordset()
        self.assertEqual(fiche.processing_state, 'writing')
        self.assertFalse(fiche.source_filename)

    def test_le_remplissage_garde_les_gardes_de_l_appelant(self):
        """Rien de ce que le processeur envoie n'est écrit en sudo."""
        fiche = self._ouvrir()
        with self.assertRaises(AccessError), self.env.cr.savepoint():
            fiche.bf_processing_fill(self._contenu(refine_auto=True))
        fiche.invalidate_recordset()
        self.assertTrue(fiche.processing_state)

    # ── Échec, retrait, acquittement ──────────────────────────────────────

    def test_l_echec_garde_son_motif_borne(self):
        fiche = self._ouvrir()
        self.assertIs(fiche.bf_processing_fail('x' * 900), True)
        self.assertEqual(fiche.processing_state, 'failed')
        self.assertEqual(len(fiche.processing_error), 500)
        vide = self._ouvrir('vide-traitement.mp3')
        vide.bf_processing_fail('')
        self.assertTrue(vide.processing_error)

    def test_un_enregistrement_sans_parole_retire_sa_fiche(self):
        fiche = self._ouvrir()
        self.assertIs(fiche.bf_processing_discard(), True)
        self.assertFalse(fiche.exists())

    def test_l_acquittement_archive_sans_supprimer(self):
        # Le compte se lit contre l'état de départ : la base peut porter des
        # traitements en vol au moment où les essais tournent.
        depart = self.Processeur.bf_processing_counts()
        fiche = self._ouvrir()
        fiche.bf_processing_fail('Claude muet')
        gestionnaire = fiche.with_user(self.robot)
        self.assertEqual(self.Processeur.bf_processing_counts(),
                         {'running': depart['running'], 'failed': depart['failed'] + 1})
        self.assertIs(gestionnaire.action_processing_acknowledge(), True)
        self.assertTrue(fiche.exists())
        self.assertFalse(fiche.active)
        self.assertEqual(fiche.processing_error, 'Claude muet')
        self.assertEqual(self.Processeur.bf_processing_counts(), depart)
        # Le fichier, redéposé, ouvre une fiche neuve.
        self.assertNotEqual(self._ouvrir(), fiche)

    def test_seul_un_echec_s_acquitte(self):
        fiche = self._ouvrir()
        with self.assertRaises(UserError):
            fiche.action_processing_acknowledge()
        self.assertTrue(fiche.active)
        echec = self._ouvrir('echec-traitement.mp3')
        echec.bf_processing_fail('motif')
        with self.assertRaises(UserError):
            (fiche | echec).action_processing_acknowledge()
        self.assertTrue(echec.active)

    # ── Gardes ────────────────────────────────────────────────────────────

    def test_personne_n_ecrit_sur_une_fiche_en_traitement(self):
        fiche = self._ouvrir()
        for vals in ({'project_id': self.projet.id}, {'room_name': 'Autre'},
                     {'report_state': 'reviewed'}, {'active': False},
                     {'source_filename': FICHIER}):
            with self.assertRaisesRegex(UserError, 'encore en traitement', msg=str(vals)):
                fiche.write(vals)
        fiche.invalidate_recordset()
        self.assertFalse(fiche.project_id)
        self.assertFalse(fiche.source_filename)
        self.assertTrue(fiche.active)

    def test_l_etat_de_traitement_ne_s_ecrit_pas_a_la_main(self):
        fiche = self._ouvrir()
        for vals in ({'processing_state': False}, {'processing_state': 'writing'},
                     {'processing_filename': 'x'}, {'processing_error': 'x'}):
            with self.assertRaises(AccessError, msg=str(vals)):
                fiche.write(vals)
        vrai = self.Processeur.create({
            'room_name': 'Vrai compte rendu', 'date': '2026-12-04 20:30:00'})
        with self.assertRaises(AccessError):
            vrai.write({'processing_state': 'queued'})
        with self.assertRaises(AccessError):
            vrai.with_user(self.simple).write({'processing_state': 'queued'})

    def test_un_usager_simple_n_ouvre_ni_ne_fabrique_de_fiche(self):
        Simple = self.env['meeting.record'].with_user(self.simple)
        # Le refus se lit à son motif : sans la garde, la règle d'accès ferait
        # lever la relecture de la fiche créée, et l'essai passerait quand même.
        with self.assertRaisesRegex(AccessError, 'processeur de rencontres'):
            Simple.bf_processing_open({'filename': FICHIER})
        for champ, valeur in (('processing_state', 'queued'), ('processing_filename', FICHIER),
                              ('processing_error', 'x')):
            with self.subTest(champ=champ), \
                    self.assertRaisesRegex(AccessError, 'processeur de rencontres'):
                Simple.create({'room_name': 'Fabriquée', 'date': '2026-12-04 20:30:00',
                               champ: valeur})
        # Ni par un défaut de contexte, que l'ORM n'injecte qu'après la garde.
        glissee = Simple.with_context(default_processing_state='queued').create({
            'room_name': 'Glissée', 'date': '2026-12-04 20:30:00'})
        self.assertFalse(glissee.processing_state)

    def test_seul_le_processeur_fait_avancer_une_fiche(self):
        """Chaque méthode du parcours refuse l'usager simple à son MOTIF : sans la
        garde, la règle d'accès ferait lever la lecture de la fiche avec la même
        classe d'erreur, et l'essai passerait quand même."""
        fiche = self._ouvrir()
        echec = self._ouvrir('echec-traitement.mp3')
        echec.bf_processing_fail('motif')
        appels = (
            (fiche, 'bf_processing_stage', ('writing',)),
            (fiche, 'bf_processing_fail', ('motif',)),
            (fiche, 'bf_processing_discard', ()),
            (fiche, 'bf_processing_fill', (self._contenu(),)),
            (echec, 'action_processing_acknowledge', ()),
        )
        for cible, methode, arguments in appels:
            with self.subTest(methode=methode), \
                    self.assertRaisesRegex(AccessError, 'processeur de rencontres'):
                getattr(cible.with_user(self.simple), methode)(*arguments)
        self.assertEqual(fiche.processing_state, 'queued')
        self.assertTrue(echec.active)

    def test_aucun_geste_de_compte_rendu_ne_part(self):
        fiche = self._ouvrir()
        avant = self._courriels()
        # Le refus se lit à son MOTIF : une fiche vide fait aussi lever ces
        # gestes pour d'autres raisons (aucun destinataire, aucun contenu), et
        # un essai qui n'attendrait qu'une erreur passerait sans la garde.
        #
        # Et il doit venir de l'ENTRÉE du geste : les autres gardes (`write`, la
        # pièce d'échange, les données du rapport, le lancement de la passe,
        # l'envoi direct que l'envoi automatique appelle) rendent le même motif,
        # mais plus loin, après l'envoi du courriel ou le lancement de Gen.
        # Elles sont donc toutes neutralisées ici, sauf celle qu'on éprouve :
        # si l'entrée ne refuse pas, le geste en atteint une et l'essai tombe.
        Modele = type(self.env['meeting.record'])

        def atteinte(*_a, **_k):
            raise AssertionError("le geste a dépassé sa garde d'entrée")

        appels = [(geste, ()) for geste in GESTES] + [
            ('_bf_launch_refine', ('', 'en file')),
            ('_get_report_data', ()),
            ('_bf_exchange_attachment', ()),
        ]
        gardees = ('write',) + tuple(geste for geste, _arguments in appels)
        for geste, arguments in appels:
            neutralisees = [patch.object(Modele, nom, atteinte)
                            for nom in gardees if nom != geste]
            for neutralisee in neutralisees:
                neutralisee.start()
            try:
                with self.subTest(geste=geste), \
                        self.assertRaisesRegex(UserError, 'encore en traitement'), \
                        self.env.cr.savepoint():
                    getattr(fiche, geste)(*arguments)
            finally:
                for neutralisee in neutralisees:
                    neutralisee.stop()
        fiche.invalidate_recordset()
        self.assertEqual(self._courriels(), avant, "un courriel est parti d'une fiche vide")
        self.assertFalse(fiche.report_state)
        self.assertEqual(fiche.refine_state, 'none')
        self.assertEqual(fiche.processing_state, 'queued')

    def test_une_fiche_en_traitement_ne_se_duplique_pas(self):
        fiche = self._ouvrir()
        with self.assertRaisesRegex(UserError, 'encore en traitement'):
            fiche.copy()
        fiche.bf_processing_fill(self._contenu())
        copie = fiche.copy()
        self.assertFalse(copie.processing_state)
        self.assertFalse(copie.processing_filename)

    def test_les_gestes_refusent_aussi_une_fiche_en_echec(self):
        fiche = self._ouvrir()
        fiche.bf_processing_fail('motif')
        for geste in ('action_send_report_direct', 'action_set_reviewed', 'action_auto_refine'):
            with self.subTest(geste=geste), \
                    self.assertRaisesRegex(UserError, 'a échoué'), \
                    self.env.cr.savepoint():
                getattr(fiche, geste)()

    def test_les_gestes_repartent_une_fois_la_fiche_remplie(self):
        fiche = self._ouvrir()
        fiche.bf_processing_fill(self._contenu())
        fiche.action_set_reviewed()
        self.assertEqual(fiche.report_state, 'reviewed')
        fiche.write({'room_name': 'Titre corrigé'})
        self.assertEqual(fiche.room_name, 'Titre corrigé')

    # ── Qui la voit ───────────────────────────────────────────────────────

    def test_seuls_les_gestionnaires_voient_une_fiche_en_traitement(self):
        depart = self.Processeur.bf_processing_counts()
        fiche = self._ouvrir()
        Simple = self.env['meeting.record'].with_user(self.simple)
        self.assertNotIn(fiche.id, Simple.search([]).ids,
                         "sans projet, la règle « membres du projet » la montrait à tous")
        with self.assertRaises(AccessError):
            fiche.with_user(self.simple).read(['room_name'])
        self.assertEqual(Simple.bf_processing_counts(), {'running': 0, 'failed': 0})
        self.assertIn(fiche.id, self.Processeur.search([]).ids)
        self.assertEqual(self.Processeur.bf_processing_counts(),
                         {'running': depart['running'] + 1, 'failed': depart['failed']})

    def test_un_compte_rendu_sans_projet_reste_visible_de_l_usager(self):
        """La règle neuve ne retire rien de ce que l'usager lisait."""
        vrai = self.env['meeting.record'].create({
            'room_name': 'Sans projet', 'date': '2026-12-04 20:30:00'})
        self.assertIn(vrai.id, self.env['meeting.record'].with_user(self.simple).search([]).ids)

    def test_qui_n_est_pas_des_rencontres_compte_zero(self):
        etranger = new_test_user(self.env, login='essai-etranger-traitement',
                                 email='etranger@essai.test', groups='base.group_user')
        self._ouvrir()
        self.assertEqual(
            self.env['meeting.record'].with_user(etranger).bf_processing_counts(),
            {'running': 0, 'failed': 0})

    # ── Le voyant ─────────────────────────────────────────────────────────

    def test_le_compte_suit_le_parcours(self):
        base = self.Processeur.bf_processing_counts()
        fiche = self._ouvrir()
        autre = self._ouvrir('autre-traitement.mp3')
        compte = self.Processeur.bf_processing_counts
        self.assertEqual(compte()['running'], base['running'] + 2)
        autre.bf_processing_fail('motif')
        self.assertEqual(compte(), {'running': base['running'] + 1, 'failed': base['failed'] + 1})
        fiche.bf_processing_fill(self._contenu())
        self.assertEqual(compte(), {'running': base['running'], 'failed': base['failed'] + 1})
        autre.action_processing_acknowledge()
        self.assertEqual(compte(), base)

    def test_chaque_changement_est_annonce_aux_navigateurs(self):
        Groupes = type(self.env['res.groups'])
        with patch.object(Groupes, '_bus_send', autospec=True) as bus:
            fiche = self._ouvrir()
            self.assertEqual(bus.call_count, 1, 'ouverture')
            fiche.bf_processing_stage('transcribing')
            self.assertEqual(bus.call_count, 2, 'étape')
            fiche.bf_processing_fill(self._contenu())
            self.assertGreaterEqual(bus.call_count, 3, 'remplissage')
            canaux = {appel.args[1] for appel in bus.call_args_list}
            self.assertEqual(canaux, {'bf_meeting.processing'})
            apres = bus.call_count
            fiche.write({'room_name': 'Vrai compte rendu, autre titre'})
            self.assertEqual(bus.call_count, apres, "une écriture ordinaire n'annonce rien")
            fiche.write({'active': False})
            self.assertEqual(bus.call_count, apres, "archiver un vrai compte rendu n'annonce rien")
            # Les deux sorties qui éteignent la pastille sans changer d'étape.
            echec = self._ouvrir('echec-traitement.mp3')
            echec.bf_processing_fail('motif')
            apres = bus.call_count
            echec.action_processing_acknowledge()
            self.assertEqual(bus.call_count, apres + 1, 'acquittement')
            retiree = self._ouvrir('retiree-traitement.mp3')
            apres = bus.call_count
            retiree.bf_processing_discard()
            self.assertEqual(bus.call_count, apres + 1, 'retrait')

    def test_supprimer_un_identifiant_deja_supprime_ne_leve_pas(self):
        """La lecture qui décide d'annoncer ne doit rien changer à `unlink`."""
        fiche = self._ouvrir()
        fantome = self.Processeur.browse(fiche.id)
        fiche.bf_processing_discard()
        self.assertFalse(fantome.exists())
        self.assertIs(fantome.unlink(), True)

    def test_un_bus_en_panne_ne_coute_pas_la_fiche(self):
        Groupes = type(self.env['res.groups'])
        with patch.object(Groupes, '_bus_send', autospec=True, side_effect=RuntimeError('bus')):
            fiche = self._ouvrir()
            self.assertIs(fiche.bf_processing_stage('writing'), True)
        self.assertEqual(fiche.processing_state, 'writing')

    def test_un_traitement_sans_signe_de_vie_passe_en_echec(self):
        vieux = self._ouvrir('vieux-traitement.mp3')
        vieux.bf_processing_stage('transcribing')
        frais = self._ouvrir('frais-traitement.mp3')
        frais.bf_processing_stage('correcting')
        rempli = self._ouvrir()
        rempli.bf_processing_fill(self._contenu())
        maintenant = fields.Datetime.now()
        vieux.sudo().write({'processing_heartbeat': maintenant - timedelta(
            hours=PROCESSING_STALE_HOURS, minutes=5)})
        frais.sudo().write({'processing_heartbeat': maintenant - timedelta(
            hours=PROCESSING_STALE_HOURS - 1)})
        rempli.sudo().write({'processing_heartbeat': maintenant - timedelta(days=3)})
        self.assertIs(self.env['meeting.record']._cron_bf_processing_stale(), True)
        self.assertEqual(vieux.processing_state, 'failed')
        self.assertIn('Interrompu', vieux.processing_error)
        self.assertIn('%d heures' % PROCESSING_STALE_HOURS, vieux.processing_error)
        self.assertEqual(frais.processing_state, 'correcting')
        self.assertFalse(rempli.processing_state)
        # Déclaré interrompu à tort, il repart au premier signe de vie.
        self.assertIs(vieux.bf_processing_stage('writing'), True)
        self.assertEqual(vieux.processing_state, 'writing')
        self.assertFalse(vieux.processing_error)

    def test_une_fiche_en_file_attend_plus_longtemps(self):
        """En file, la fiche n'a aucun signe de vie à donner : un lot de rattrapage
        sur la voie média la ferait passer en échec à tort au délai ordinaire."""
        self.assertGreater(PROCESSING_QUEUED_STALE_HOURS, PROCESSING_STALE_HOURS)
        patiente = self._ouvrir('patiente-traitement.mp3')
        perdue = self._ouvrir('perdue-traitement.mp3')
        maintenant = fields.Datetime.now()
        patiente.sudo().write({'processing_heartbeat': maintenant - timedelta(
            hours=PROCESSING_STALE_HOURS, minutes=5)})
        perdue.sudo().write({'processing_heartbeat': maintenant - timedelta(
            hours=PROCESSING_QUEUED_STALE_HOURS, minutes=5)})
        self.env['meeting.record']._cron_bf_processing_stale()
        self.assertEqual(patiente.processing_state, 'queued')
        self.assertEqual(perdue.processing_state, 'failed')
        self.assertIn('%d heures' % PROCESSING_QUEUED_STALE_HOURS, perdue.processing_error)

    # ── Les vues ──────────────────────────────────────────────────────────

    def _domaine_du_filtre(self, nom):
        """Le domaine du filtre, évalué comme le client web l'évalue."""
        recherche = etree.fromstring(self.env.ref('bf_meeting.meeting_record_view_search').arch)
        texte = recherche.xpath("//filter[@name='%s']" % nom)[0].get('domain')
        return safe_eval(texte, {
            'context_today': lambda: fields.Date.context_today(self.Processeur),
            'relativedelta': relativedelta,
        })

    def test_la_recherche_montre_ce_que_la_pastille_compte(self):
        """Le filtre de l'ouverture laisse passer toute fiche, même prise en
        charge le mois d'avant : sinon la pastille compterait une ligne absente.
        Il garde ses deux bornes pour les vrais comptes rendus."""
        aujourd_hui = fields.Date.context_today(self.Processeur)
        debut = aujourd_hui + relativedelta(day=1)
        fiche = self._ouvrir()
        fiche.sudo().write({'date': debut - relativedelta(months=2)})

        def compte_rendu(nom, jour):
            return self.Processeur.create(self._contenu(
                source_filename=nom, date='%s 12:00:00' % jour))

        du_mois = compte_rendu('mois-traitement.webm', debut + relativedelta(days=1))
        d_avant = compte_rendu('avant-traitement.webm', debut - relativedelta(days=2))
        d_apres = compte_rendu('apres-traitement.webm', debut + relativedelta(months=1, days=1))
        trouves = self.Processeur.search(self._domaine_du_filtre('filter_this_month'))
        for cas, record, attendu in (
                ('fiche', fiche, True), ('du mois', du_mois, True),
                ('avant', d_avant, False), ('après', d_apres, False)):
            with self.subTest(cas=cas):
                self.assertEqual(record in trouves, attendu)

    def test_le_filtre_des_echecs_acquittes_ne_montre_qu_eux(self):
        acquitte = self._ouvrir()
        acquitte.bf_processing_fail('Claude muet')
        acquitte.action_processing_acknowledge()
        rouge = self._ouvrir('rouge-traitement.mp3')
        rouge.bf_processing_fail('motif')
        archive = self.Processeur.create(self._contenu(source_filename='archive-traitement.webm'))
        archive.write({'active': False})
        en_file = self._ouvrir('file-traitement.mp3')
        en_file.sudo().write({'active': False})
        trouves = self.Processeur.search(
            self._domaine_du_filtre('filter_processing_acknowledged'))
        for cas, record, attendu in (
                ('acquitté', acquitte, True), ('rouge', rouge, False),
                ('archivé', archive, False), ('en file', en_file, False)):
            with self.subTest(cas=cas):
                self.assertEqual(record in trouves, attendu)

    def test_la_liste_et_la_fiche_portent_l_etape_et_l_acquittement(self):
        liste = etree.fromstring(self.env.ref('bf_meeting.meeting_record_view_list').arch)
        self.assertTrue(liste.xpath("//field[@name='processing_state']"))
        self.assertTrue(liste.xpath("//header/button[@name='action_processing_acknowledge']"))
        fiche = etree.fromstring(self.env.ref('bf_meeting.meeting_record_view_form').arch)
        self.assertTrue(fiche.xpath("//header/button[@name='action_processing_acknowledge']"))
        for bouton in fiche.xpath("//header/button[@type='object']"):
            if bouton.get('name') in ('action_processing_acknowledge',
                                      'action_unmark_report_sent_manually'):
                continue
            self.assertIn('processing_state', bouton.get('invisible') or '',
                          "%s reste offert sur une fiche en traitement" % bouton.get('name'))
