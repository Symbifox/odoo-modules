"""Les adresses web d'une rencontre sont des liens, et la visio a son champ.

Les promesses :

* **échapper, puis lier** : une adresse `http(s)://` écrite dans un point,
  une question ouverte, un livrable ou le résumé devient un `<a>` au PDF, au
  courriel et dans `notes_html` ; tout le reste du texte reste du texte,
  `<script>` et `javascript:` compris ;
* **un lien existant reste tel quel** : `points_html` est déjà du HTML, seul
  le texte entre ses balises est touché, jamais l'intérieur d'un `<a>` ;
* **lieu et lien de visio sont deux champs** : une adresse SEULE écrite au
  lieu passe au lien de visio ; un lieu qui mêle texte et adresse reste tel
  quel ; le lien de la rencontre liée fait foi, et une rencontre sans lien
  n'efface pas celui de la fiche ;
* **la rencontre et l'OdJ s'échangent chacun son champ**, à la création de
  l'un depuis l'autre ;
* **la migration** déplace sans rien perdre, laisse une adresse qui contredit
  le lien posé, fait suivre le repère d'envoi, et récrit les traductions du
  courriel exactement comme le catalogue les livre.
"""

import importlib.util
import json
from datetime import timedelta
from pathlib import Path

from markupsafe import Markup

from odoo import Command, fields
from odoo.tests import Form, TransactionCase, tagged

from odoo.addons.bf_meeting.models.linkify import (
    fold_location,
    is_bare_url,
    linkify_html,
    linkify_text,
    unfold_location,
)

PNG_1PX = (
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mP8z8BQDwAEhQGAhKmM"
    "IQAAAABJRU5ErkJggg=="
)
URL = 'https://nuage.essai.test/s/Livrable?a=1&b=2'
VISIO = 'https://visio.essai.test/call/abc123'
AUTRE_VISIO = 'https://visio.essai.test/call/zzz999'


def _load_migration():
    path = (Path(__file__).resolve().parent.parent
            / "migrations" / "18.0.3.77.0" / "post-migrate.py")
    spec = importlib.util.spec_from_file_location("bf_meeting_mig_3_77_0", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _load_migration_82():
    """La 18.0.3.82.0 a récrit le même bloc : les essais de la 77.0
    ramènent d'abord le corps livré à sa forme d'avant la 82.0."""
    path = (Path(__file__).resolve().parent.parent
            / "migrations" / "18.0.3.82.0" / "post-migrate.py")
    spec = importlib.util.spec_from_file_location("bf_meeting_mig_3_82_0", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _quand(**delta):
    return fields.Datetime.to_string(fields.Datetime.now() + timedelta(**delta))


COUPURE = 'word-break:break-word;overflow-wrap:anywhere;'


def _lien_stocke(url):
    """Le lien tel qu'un champ HTML STOCKÉ le garde : `sanitize_style` retire le style
    de coupure (ni `word-break` ni `overflow-wrap` ne sont dans la liste d'Odoo). Ces
    champs ne partent dans aucun courriel."""
    return '<a href="%s" target="_blank" rel="noopener noreferrer">%s</a>' % (
        url.replace('&', '&amp;'), url.replace('&', '&amp;'))


def _lien(url):
    return ('<a href="%s" target="_blank" rel="noopener noreferrer" '
            'style="word-break:break-word;overflow-wrap:anywhere;">%s</a>') % (
        url.replace('&', '&amp;'), url.replace('&', '&amp;'))


@tagged('post_install', '-at_install')
class TestAutolien(TransactionCase):
    """La fonction seule : ce qu'elle lie, ce qu'elle laisse en texte."""

    def test_echappe_avant_de_lier(self):
        rendu = linkify_text('<script>x</script> voir %s.' % URL)
        self.assertIsInstance(rendu, Markup)
        self.assertIn('&lt;script&gt;x&lt;/script&gt;', rendu)
        self.assertIn(_lien(URL) + '.', rendu)

    def test_javascript_reste_du_texte(self):
        rendu = linkify_text('<a href="javascript:alert(1)">clic</a>')
        self.assertNotIn('<a', rendu)
        self.assertNotIn('href="javascript', rendu)

    def test_un_guillemet_ferme_l_adresse(self):
        rendu = linkify_text('https://x.test/"onmouseover=alert(1)')
        self.assertIn(_lien('https://x.test/'), rendu)
        self.assertIn('&#34;onmouseover', rendu)

    def test_ponctuation_et_parentheses(self):
        self.assertEqual(
            linkify_text('(voir https://x.test/a), puis https://x.test/b;'),
            '(voir %s), puis %s;' % (_lien('https://x.test/a'), _lien('https://x.test/b')))
        wiki = 'https://fr.wikipedia.test/wiki/A_(b)'
        self.assertIn(_lien(wiki), linkify_text('Page %s.' % wiki))

    def test_rien_a_lier(self):
        self.assertEqual(linkify_text(False), '')
        self.assertEqual(linkify_text(None), '')
        self.assertEqual(linkify_text('https://'), 'https://')
        self.assertEqual(linkify_text('ftp://x.test'), 'ftp://x.test')

    def test_html_lie_le_texte_pas_les_liens(self):
        source = Markup('<ul><li>Voir %s.</li><li><a href="https://b.test">https://b.test</a>'
                        ' et https://c.test</li><li>&lt;b&gt; http://d.test</li></ul>'
                        % URL.replace('&', '&amp;'))
        rendu = linkify_html(source)
        self.assertIn(_lien(URL) + '.', rendu)
        self.assertIn('<a href="https://b.test">https://b.test</a>', rendu)
        self.assertIn(_lien('https://c.test'), rendu)
        self.assertIn('&lt;b&gt; ' + _lien('http://d.test'), rendu)
        self.assertEqual(rendu.count('<a '), 4)

    def test_lien_fabrique_porte_la_coupure(self):
        """Le style est posé sur le lien lui-même, jamais sur ce qui l'entoure."""
        rendu = str(linkify_text('Salle — %s' % VISIO))
        self.assertEqual(rendu.count('overflow-wrap:anywhere'), 1)
        self.assertTrue(rendu.startswith('Salle — <a '))

    def test_html_deja_markup_passe_par_le_html(self):
        source = Markup('<b>gras</b> https://x.test')
        self.assertEqual(linkify_text(source), '<b>gras</b> ' + _lien('https://x.test'))

    def test_temps_lineaire(self):
        """`https://x` suivi de 100 000 « ) » prenait 3,6 s."""
        import time
        debut = time.monotonic()
        linkify_text('https://x' + ')' * 100000)
        self.assertLess(time.monotonic() - debut, 1)

    def test_adresse_courte(self):
        self.assertIn(_lien('http://x'), linkify_text('http://x'))

    def test_html_non_assaini_est_du_texte(self):
        """Un `str` n'a pas été assaini : ses balises sortent en texte."""
        rendu = linkify_html('<img src=x alt="a>https://x/onerror=alert(1)//">')
        self.assertNotIn('<img', rendu)

    def test_replier_et_deplier(self):
        for lieu, lien in (('Salle 3', VISIO), ('', VISIO), ('Salle 3', ''), ('', '')):
            with self.subTest(lieu=lieu, lien=lien):
                self.assertEqual(unfold_location(fold_location(lieu, lien)), (lieu, lien))
        # Un lien qui ressemble au début du lieu n'y est pas « déjà » (second tour, point 2).
        room = 'https://v.test/room1'
        self.assertEqual(unfold_location(fold_location(room + '2', room)), (room + '2', room))
        self.assertEqual(fold_location('Meet — ' + room, room), 'Meet — ' + room)
        # Un lieu mixte d'avant reste un lieu : le morceau de droite n'est pas une adresse.
        self.assertEqual(unfold_location('Meet — en ligne'), ('Meet — en ligne', ''))

    def test_adresse_seule(self):
        self.assertTrue(is_bare_url('  %s ' % VISIO))
        self.assertFalse(is_bare_url('Visioconférence — %s' % VISIO))
        self.assertFalse(is_bare_url('Salle 3'))
        self.assertFalse(is_bare_url(False))


@tagged('post_install', '-at_install')
class TestLiensCliquables(TransactionCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.env.company.meeting_logo = PNG_1PX
        cls.env['res.lang']._activate_lang('fr_CA')
        cls.env['ir.module.module']._load_module_terms(['bf_meeting'], ['fr_CA'], overwrite=True)
        cls.env = cls.env(context=dict(cls.env.context, lang='fr_CA', skip_auto_refine=True))
        cls.project = cls.env['project.project'].create({'name': 'Projet des liens'})
        cls.alice = cls.env['res.partner'].create({
            'name': 'Alice Exemple', 'email': 'alice@essai.test', 'lang': 'fr_CA'})
        # Les formulaires de rencontre s'ouvrent au nom d'une organisatrice qui a le
        # groupe des rencontres. Ouverts au nom de l'utilisateur de l'essai (__system__),
        # ils dépendaient de la base : là où __system__ n'a pas ce groupe, la vue ne
        # porte pas `meeting_agenda_id` et l'OdJ ne remplit rien.
        cls.organisatrice = cls.env['res.users'].create({
            'name': 'Organisatrice des liens',
            'login': 'organisatrice.liens@essai.test',
            'groups_id': [Command.set([cls.env.ref('base.group_user').id,
                                       cls.env.ref('bf_meeting.group_meeting_user').id])],
        })
        # Membre du projet : la règle des ordres du jour ne lui ouvre que ceux-là.
        cls.project.message_subscribe(partner_ids=cls.organisatrice.partner_id.ids)

    # -- outils ------------------------------------------------------------

    def _notes(self):
        return json.dumps({
            'summary': 'Résumé',
            'topics': [{'title': 'Sujet', 'points': [
                'Le gabarit est à %s.' % URL, '<script>alert(1)</script>']}],
            'open_questions': ['Qui relit %s ?' % URL],
            'deliverables': [{'description': 'Livrable : %s' % URL}],
        })

    def _cr(self, **vals):
        base = {
            'name': 'Compte rendu des liens',
            'project_id': self.project.id,
            'date': _quand(days=-1),
            'lang': 'fr_CA',
        }
        base.update(vals)
        return self.env['meeting.record'].create(base)

    def _odj(self, **vals):
        base = {
            'name': 'OdJ des liens',
            'project_id': self.project.id,
            'participant_ids': [Command.set(self.alice.ids)],
            'date': _quand(days=3),
            'lang': 'fr_CA',
        }
        base.update(vals)
        return self.env['meeting.agenda'].create(base)

    def _event(self, **vals):
        base = {'name': 'Rencontre des liens', 'start': _quand(days=3),
                'stop': _quand(days=3, hours=1)}
        base.update(vals)
        return self.env['calendar.event'].create(base)

    def _form_rencontre(self, odj):
        return Form(self.env['calendar.event'].with_user(self.organisatrice).with_context(
            default_meeting_agenda_id=odj.id))

    def _courriel(self, rec, lang='fr_CA'):
        xmlid = ('bf_meeting.meeting_agenda_mail_template' if rec._name == 'meeting.agenda'
                 else 'bf_meeting.meeting_report_mail_template')
        template = self.env.ref(xmlid)
        return template.with_context(lang=lang)._render_field('body_html', rec.ids)[rec.id]

    def _pdf(self, rec):
        report = ('bf_meeting.action_report_meeting_agenda' if rec._name == 'meeting.agenda'
                  else 'bf_meeting.action_report_meeting_record')
        html = self.env['ir.actions.report']._render_qweb_html(report, rec.ids)[0]
        return html.decode() if isinstance(html, bytes) else html

    # -- le texte du compte rendu ----------------------------------------

    def test_notes_html_lie_et_echappe(self):
        cr = self._cr(structured_notes_json=self._notes())
        self.assertIn(_lien_stocke(URL), cr.notes_html)
        self.assertIn('&lt;script&gt;', cr.notes_html)
        self.assertNotIn('<script>', cr.notes_html)
        self.assertIn(_lien_stocke(URL), cr.open_questions_html)

    def test_pdf_du_compte_rendu(self):
        cr = self._cr(structured_notes_json=self._notes(),
                      summary='Tout est à %s' % URL)
        pdf = self._pdf(cr)
        # Résumé, point, question ouverte, livrable : quatre liens.
        self.assertEqual(pdf.count(_lien(URL)), 4)
        self.assertIn('&lt;script&gt;', pdf)
        self.assertNotIn('<script>alert', pdf)

    def test_courriel_du_compte_rendu(self):
        cr = self._cr(summary='Tout est à %s' % URL)
        cr.topic_ids = [Command.create({
            'name': 'Sujet',
            'points_html': '<ul><li>Voir %s</li><li><a href="https://b.test">B</a></li></ul>'
                           % URL.replace('&', '&amp;'),
        })]
        # Le courriel ne recopie plus les sujets (18.0.3.77.5) : le résumé y est
        # cliquable, les points et leurs liens partent au PDF joint.
        for lang in ('fr_CA', 'en_US'):
            body = str(self._courriel(cr, lang))
            self.assertEqual(body.count(_lien(URL)), 1, lang)
            self.assertNotIn('https://b.test', body, lang)
        pdf = self._pdf(cr)
        self.assertEqual(pdf.count(_lien(URL)), 2)
        self.assertIn('href="https://b.test"', pdf)
        cr.videocall_location = VISIO
        # Sans page du rendez-vous, le lien de visio part en lien court.
        corps = str(self._courriel(cr, 'fr_CA'))
        self.assertIn('Lien de visio :', corps)
        self.assertIn('href="%s"' % VISIO, corps)
        self.assertIn('>Rejoindre la visio</a>', corps)

    # -- lieu et lien de visio -------------------------------------------

    def test_adresse_seule_au_lieu_passe_au_lien(self):
        odj = self._odj(location='  %s ' % VISIO)
        self.assertFalse(odj.location)
        self.assertEqual(odj.videocall_location, VISIO)
        cr = self._cr(location=VISIO)
        self.assertFalse(cr.location)
        self.assertEqual(cr.videocall_location, VISIO)

    def test_en_personne_l_adresse_reste_au_lieu(self):
        """Un plan d'accès n'est pas une salle de visio."""
        carte = 'https://maps.app.goo.test/abc'
        odj = self._odj(location=carte, meeting_type='in_person')
        self.assertEqual((odj.location, odj.videocall_location), (carte, False))
        odj.location = carte + 'd'
        self.assertEqual(odj.location, carte + 'd')
        event = self._event(location=carte)
        lie = self._odj(meeting_type='in_person', calendar_event_id=event.id)
        self.assertFalse(lie.videocall_location)
        with self._form_rencontre(odj) as form:
            form.name = 'Visite'
            self.assertEqual(form.location, carte + 'd')
            self.assertFalse(form.videocall_location)

    def test_hors_visio_le_lien_va_au_lieu_de_la_rencontre(self):
        odj = self._odj(meeting_type='phone', videocall_location=VISIO)
        with self._form_rencontre(odj) as form:
            form.name = 'Appel'
            self.assertEqual(form.location, VISIO)

    def test_changer_de_rencontre_emporte_l_ancien_lien(self):
        """B1 : relier l'OdJ à une rencontre sans lien ne garde pas celui de l'ancienne."""
        a = self._event(videocall_location=VISIO)
        b = self._event(location='Salle 3')
        odj = self._odj(calendar_event_id=a.id)
        self.assertEqual(odj.videocall_location, VISIO)
        odj.calendar_event_id = b
        self.assertFalse(odj.videocall_location)
        odj.calendar_event_id = False
        self.assertFalse(odj.videocall_location)
        # Un lien tapé à la main n'était pas celui de la rencontre : il reste.
        odj.write({'calendar_event_id': a.id})
        odj.videocall_location = AUTRE_VISIO
        odj.calendar_event_id = b
        self.assertEqual(odj.videocall_location, AUTRE_VISIO)

    def test_dupliquer_garde_le_lien(self):
        odj = self._odj(videocall_location=VISIO)
        self.assertEqual(odj.copy().videocall_location, VISIO)

    def test_lieu_mixte_reste_tel_quel(self):
        mixte = 'Visioconférence (Google Meet) — %s' % VISIO
        odj = self._odj(location=mixte)
        self.assertEqual(odj.location, mixte)
        self.assertFalse(odj.videocall_location)
        self.assertIn(_lien(VISIO), str(self._courriel(odj)))

    def test_ecrire_une_adresse_au_lieu(self):
        odj = self._odj()
        odj.location = VISIO
        self.assertEqual((odj.location, odj.videocall_location), (False, VISIO))
        # Déjà le lien : l'adresse n'est pas répétée au lieu.
        odj.location = VISIO
        self.assertFalse(odj.location)
        # Une AUTRE adresse n'écrase pas le lien : elle reste où on l'a mise.
        odj.location = AUTRE_VISIO
        self.assertEqual((odj.location, odj.videocall_location), (AUTRE_VISIO, VISIO))

    def test_lien_de_la_rencontre_fait_foi(self):
        event = self._event(videocall_location=VISIO)
        odj = self._odj(calendar_event_id=event.id)
        self.assertEqual(odj.videocall_location, VISIO)
        event.videocall_location = AUTRE_VISIO
        self.assertEqual(odj.videocall_location, AUTRE_VISIO)
        # Une rencontre qui perd son lien n'efface pas celui de l'OdJ.
        event.videocall_location = False
        self.assertEqual(odj.videocall_location, AUTRE_VISIO)

    def test_adresse_au_lieu_de_la_rencontre(self):
        """L'agenda Nextcloud écrit la salle Talk au LIEU de la rencontre."""
        event = self._event(location=VISIO)
        action = event.action_create_meeting_record()
        cr = self.env['meeting.record'].browse(action['res_id'])
        self.assertFalse(cr.location)
        self.assertEqual(cr.videocall_location, VISIO)

    def test_rencontre_vers_odj_et_compte_rendu(self):
        event = self._event(location='Salle 3', videocall_location=VISIO)
        ctx = event.action_create_meeting_agenda()['context']
        self.assertEqual(ctx['default_location'], 'Salle 3')
        self.assertEqual(ctx['default_videocall_location'], VISIO)
        cr = self.env['meeting.record'].browse(event.action_create_meeting_record()['res_id'])
        self.assertEqual((cr.location, cr.videocall_location), ('Salle 3', VISIO))

    def test_odj_vers_rencontre(self):
        odj = self._odj(location='Salle 3', videocall_location=VISIO, meeting_type='hybrid')
        with self._form_rencontre(odj) as form:
            form.name = 'Rencontre'
            self.assertEqual(form.videocall_location, VISIO)
            self.assertEqual(form.location, 'Salle 3')

    def test_odj_vers_compte_rendu(self):
        odj = self._odj(location='Salle 3', videocall_location=VISIO)
        cr = self.env['meeting.record'].browse(odj.action_create_meeting_record()['res_id'])
        self.assertEqual((cr.location, cr.videocall_location), ('Salle 3', VISIO))

    def test_courriel_et_pdf_de_l_odj(self):
        odj = self._odj(location='Salle 3', videocall_location=VISIO)
        # Sans page du rendez-vous : lien court vers la salle.
        fr = str(self._courriel(odj, 'fr_CA'))
        self.assertIn('Lien de visio :', fr)
        self.assertIn('href="%s"' % VISIO, fr)
        self.assertIn('>Rejoindre la visio</a>', fr)
        en = str(self._courriel(odj, 'en_US'))
        self.assertIn('Video link:', en)
        self.assertIn('href="%s"' % VISIO, en)
        self.assertIn('>Join the call</a>', en)
        pdf = self._pdf(odj)
        self.assertIn(_lien(VISIO), pdf)
        self.assertIn('Lien de visio', pdf)

    def test_repere_d_avant_ignore_le_lien(self):
        odj = self._odj(location='Salle 3')
        odj._capture_sent_snapshot()
        snap = json.loads(odj.sudo().sent_snapshot_json)
        del snap['head']['videocall']
        odj.sudo().sent_snapshot_json = json.dumps(snap)
        odj.videocall_location = VISIO
        diff = odj._changes_since_sent()
        self.assertFalse(diff and diff['count'])
        # Un repère qui porte la clé voit le changement.
        odj._capture_sent_snapshot()
        odj.videocall_location = AUTRE_VISIO
        self.assertEqual([h['key'] for h in odj._changes_since_sent()['head']], ['videocall'])

    # -- la migration ------------------------------------------------------

    def test_migration_deplace_sans_rien_perdre(self):
        mig = _load_migration()
        event = self._event(videocall_location=AUTRE_VISIO)
        seule = self._odj()
        egale = self._odj()
        contraire = self._odj(calendar_event_id=event.id)
        mixte = self._odj()
        presentiel = self._odj(meeting_type='in_person')
        cr = self._cr()
        # L'état d'avant la version : l'adresse au lieu, écrite en SQL pour
        # passer outre la règle de l'écran.
        self.env.flush_all()
        cr_ = self.env.cr
        for rec, lieu, lien in ((seule, VISIO, None), (egale, VISIO, VISIO),
                                (contraire, VISIO, AUTRE_VISIO),
                                (mixte, 'Meet — %s' % VISIO, None),
                                (presentiel, VISIO, None)):
            cr_.execute("UPDATE meeting_agenda SET location = %s, videocall_location = %s "
                        "WHERE id = %s", [lieu, lien, rec.id])
        cr_.execute("UPDATE meeting_record SET location = %s, videocall_location = NULL "
                    "WHERE id = %s", [VISIO, cr.id])
        seule.invalidate_recordset()
        seule._capture_sent_snapshot()
        self.env.flush_all()

        moved = mig.move_links(cr_, 'meeting_agenda')
        moved_cr = mig.move_links(cr_, 'meeting_record')
        self.assertEqual(mig.fix_snapshots(cr_, moved), 1)
        self.env.invalidate_all()

        self.assertEqual((seule.location, seule.videocall_location), (False, VISIO))
        self.assertEqual((egale.location, egale.videocall_location), (False, VISIO))
        self.assertEqual((contraire.location, contraire.videocall_location),
                         (VISIO, AUTRE_VISIO))
        self.assertEqual(mixte.location, 'Meet — %s' % VISIO)
        self.assertEqual((presentiel.location, presentiel.videocall_location), (VISIO, False))
        self.assertIn(cr.id, moved_cr)
        self.assertEqual((cr.location, cr.videocall_location), (False, VISIO))
        # Le repère suit : rien n'est annoncé comme changé depuis l'envoi.
        diff = seule._changes_since_sent()
        self.assertFalse(diff and diff['count'], diff)

    def test_migration_recrit_comme_le_catalogue(self):
        """Ramener chaque traduction livrée à sa forme d'AVANT, la passer à la
        migration, et retrouver exactement ce que le catalogue livre."""
        mig = _load_migration()
        for xmlid, remplacements in mig.TEMPLATES.items():
            visio = True
            template = self.env.ref(xmlid)
            self.env.flush_all()
            self.env.cr.execute("SELECT body_html ->> 'fr_CA' FROM mail_template WHERE id = %s",
                                [template.id])
            livre = _load_migration_82().defaire(self.env.cr.fetchone()[0], xmlid, 'fr_CA')
            self.assertIn('_bf_linkify', livre)
            avant = livre
            if visio:
                bloc = mig.BLOC_VISIO % mig.libelle_visio('fr_CA')
                self.assertEqual(avant.count(bloc), 1, xmlid)
                avant = avant.replace(bloc, '')
            for ancien, nouveau in remplacements:
                avant = avant.replace(nouveau, ancien)
            self.assertNotIn('_bf_linkify', avant)
            self.assertEqual(mig.rewrite_body(avant, remplacements, 'fr_CA', visio), livre)
            # Déjà récrite : on n'y touche plus.
            self.assertIsNone(mig.rewrite_body(livre, remplacements, 'fr_CA', visio))
            # Une ancre retouchée à la main : la traduction reste telle quelle.
            self.assertIsNone(mig.rewrite_body(avant + remplacements[0][0], remplacements,
                                               'fr_CA', visio))

    def test_migration_recalcule_les_notes(self):
        mig = _load_migration()
        cr = self._cr(structured_notes_json=self._notes())
        self.env.flush_all()
        self.env.cr.execute("UPDATE meeting_record SET notes_html = '<p>ancien</p>' WHERE id = %s",
                            [cr.id])
        cr.invalidate_recordset()
        self.assertNotIn('href', cr.notes_html)
        self.assertGreaterEqual(mig.recompute_notes(self.env), 1)
        cr.invalidate_recordset()
        self.assertIn(_lien_stocke(URL), cr.notes_html)

    def test_migration_ne_deplace_rien_si_une_traduction_reste(self):
        """C2 : sans le libellé dans les courriels, déplacer le lien le ferait disparaître."""
        mig = _load_migration()
        odj = self._odj()
        self.env.flush_all()
        self.env.cr.execute("UPDATE meeting_agenda SET location = %s, videocall_location = NULL "
                            "WHERE id = %s", [VISIO, odj.id])
        template = self.env.ref('bf_meeting.meeting_agenda_mail_template')
        self.env.cr.execute(
            "UPDATE mail_template SET body_html = jsonb_set(body_html, '{fr_CA}', "
            "to_jsonb('<p>retouché à la main : <t t-out=\"object.location\"/></p>'::text)) "
            "WHERE id = %s", [template.id])
        mig.migrate(self.env.cr, '18.0.3.76.1')
        odj.invalidate_recordset()
        self.assertEqual((odj.location, odj.videocall_location), (VISIO, False))

    def test_echange_porte_le_lien(self):
        cr = self._cr(location='Salle 3', videocall_location=VISIO)
        Exchange = self.env['meeting.exchange']
        payload = Exchange.build_payload(cr)
        # Une seule clé, lisible par un pair encore en 3.76.1.
        self.assertEqual(payload['meeting']['location'], 'Salle 3 — %s' % VISIO)
        recu = Exchange.apply_payload(Exchange.parse_payload(json.dumps(payload)),
                                      project=self.project)
        recu = recu if recu._name == 'meeting.record' else recu.get('record')
        self.assertEqual((recu.location, recu.videocall_location), ('Salle 3', VISIO))

    def test_libelle_selon_la_langue(self):
        mig = _load_migration()
        self.assertEqual(mig.libelle_visio('fr_CA'), 'Lien de visio :')
        self.assertEqual(mig.libelle_visio('en_CA'), 'Video link:')
