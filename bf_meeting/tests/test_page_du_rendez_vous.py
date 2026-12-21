"""La page du rendez-vous dans l'OdJ et le compte rendu.

Les promesses :

* **le lieu ne répète pas la salle** : « Nextcloud Talk — <salle> », une salle
  seule ou la page elle-même sortent du lieu quand un lien est montré à côté ;
  une vraie adresse reste, et une AUTRE adresse reste avec son texte ;
* **avec une page**, les courriels d'OdJ et de compte rendu montrent un lien
  court « Page du rendez-vous », sans adresse visible ni ligne « Lien de
  visio », et une phrase qui dit ce que la page réunit ;
* **sans page**, le lien de visio reste, en lien court « Rejoindre la visio » ;
* le PDF de l'OdJ montre la page à la place du lien de visio ;
* le champ `meeting_page_url` suit le crochet `_bf_meeting_page_url`
  (bf_meeting le laisse vide ; bf_meeting_landing le remplit) ;
* la migration récrit chaque traduction exactement comme le catalogue la
  livre, une seule fois, et laisse une traduction retouchée à la main.
"""

import importlib.util
from datetime import timedelta
from pathlib import Path
from unittest.mock import patch

from odoo import Command, fields
from odoo.tests import TransactionCase, tagged

from odoo.addons.bf_meeting.models.linkify import place_without_links

SALLE = 'https://visio.essai.test/call/abc123'
AUTRE = 'https://autre.essai.test/salle/zz'
PAGE = 'https://odoo.essai.test/rencontre/JetonDEssai0123456789abcdefghijklmnopqrstuv'
PNG_1PX = (
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mP8z8BQDwAEhQGAhKmM"
    "IQAAAABJRU5ErkJggg=="
)


def _migration():
    path = (Path(__file__).resolve().parent.parent
            / "migrations" / "18.0.3.82.0" / "post-migrate.py")
    spec = importlib.util.spec_from_file_location("bf_meeting_mig_3_82_0_page", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _quand(**delta):
    return fields.Datetime.to_string(fields.Datetime.now() + timedelta(**delta))


@tagged('post_install', '-at_install')
class TestLieuSansLaSalle(TransactionCase):

    def test_salle_repliee_sort_du_lieu(self):
        self.assertEqual(place_without_links(f'Nextcloud Talk — {SALLE}', [SALLE]), '')

    def test_salle_seule_sort_du_lieu(self):
        self.assertEqual(place_without_links(SALLE, [SALLE, PAGE]), '')

    def test_page_seule_sort_du_lieu(self):
        self.assertEqual(place_without_links(PAGE, [SALLE, PAGE]), '')

    def test_libelle_virtuel_seul_sort_a_cote_d_un_lien(self):
        self.assertEqual(place_without_links('Nextcloud Talk', [PAGE]), '')
        self.assertEqual(place_without_links('Visio :', [SALLE]), '')

    def test_vraie_adresse_reste(self):
        lieu = '1100, rue Exemple, bureau 200, Montréal'
        self.assertEqual(place_without_links(lieu, [SALLE, PAGE]), lieu)
        self.assertEqual(place_without_links(f'Bureau 200 — {SALLE}', [SALLE]), 'Bureau 200')

    def test_autre_adresse_reste_avec_son_texte(self):
        lieu = f'Nextcloud Talk — {AUTRE}'
        self.assertEqual(place_without_links(lieu, [SALLE, PAGE]), lieu)

    def test_sans_lien_a_cote_le_lieu_reste(self):
        self.assertEqual(place_without_links('Nextcloud Talk', []), 'Nextcloud Talk')
        self.assertEqual(place_without_links(SALLE, [False, '']), SALLE)


@tagged('post_install', '-at_install')
class TestPageDuRendezVous(TransactionCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.env.company.meeting_logo = PNG_1PX
        cls.env['res.lang']._activate_lang('fr_CA')
        cls.env['ir.module.module']._load_module_terms(['bf_meeting'], ['fr_CA'], overwrite=True)
        cls.env = cls.env(context=dict(cls.env.context, lang='fr_CA', skip_auto_refine=True))
        cls.project = cls.env['project.project'].create({'name': 'Projet de la page'})
        cls.alice = cls.env['res.partner'].create({
            'name': 'Alice Exemple', 'email': 'alice@essai.test', 'lang': 'fr_CA'})

    def _odj(self, **vals):
        base = {
            'name': 'OdJ de la page',
            'project_id': self.project.id,
            'participant_ids': [Command.set(self.alice.ids)],
            'date': _quand(days=3),
            'lang': 'fr_CA',
            'videocall_location': SALLE,
            'location': f'Nextcloud Talk — {SALLE}',
        }
        base.update(vals)
        return self.env['meeting.agenda'].create(base)

    def _cr(self, **vals):
        base = {
            'name': 'Compte rendu de la page',
            'project_id': self.project.id,
            'date': _quand(days=-1),
            'lang': 'fr_CA',
            'videocall_location': SALLE,
            'location': f'Nextcloud Talk — {SALLE}',
        }
        base.update(vals)
        return self.env['meeting.record'].create(base)

    def _courriel(self, rec, lang='fr_CA'):
        xmlid = ('bf_meeting.meeting_agenda_mail_template' if rec._name == 'meeting.agenda'
                 else 'bf_meeting.meeting_report_mail_template')
        template = self.env.ref(xmlid)
        return str(template.with_context(lang=lang)._render_field('body_html', rec.ids)[rec.id])

    def _pdf(self, rec):
        html = self.env['ir.actions.report']._render_qweb_html(
            'bf_meeting.action_report_meeting_agenda', rec.ids)[0]
        return html.decode() if isinstance(html, bytes) else html

    # -- avec la page ------------------------------------------------------

    def test_courriel_d_odj_avec_la_page(self):
        odj = self._odj()
        with _Crochet(self.env, PAGE):
            corps = self._courriel(odj)
        self.assertIn('href="%s"' % PAGE, corps)
        self.assertIn('>Page du rendez-vous</a>', corps)
        self.assertEqual(corps.count(PAGE), 1, "un seul lien vers la page")
        self.assertNotIn(SALLE, corps, "ni la salle au lieu, ni le lien de visio")
        self.assertNotIn('Lien de visio', corps)
        self.assertNotIn('Lieu :', corps, "« Nextcloud Talk » seul n'est pas un lieu")
        self.assertIn('La page du rendez-vous réunit le lien de visio', corps)

    def test_courriel_de_compte_rendu_avec_la_page(self):
        cr = self._cr()
        with _Crochet(self.env, PAGE):
            corps = self._courriel(cr)
        self.assertIn('>Page du rendez-vous</a>', corps)
        self.assertNotIn(SALLE, corps)
        self.assertNotIn('Lien de visio', corps)
        self.assertIn("l'ordre du jour et ce compte rendu", corps)

    def test_courriel_en_anglais(self):
        odj = self._odj(lang='en_US')
        with _Crochet(self.env, PAGE):
            corps = self._courriel(odj, 'en_US')
        self.assertIn('>Meeting page</a>', corps)
        self.assertIn('The meeting page gathers', corps)
        self.assertNotIn('Video link', corps)

    def test_la_page_ecrite_au_lieu_ne_se_repete_pas(self):
        """Un Lieu qui porte la page elle-même (écrit à la main ou par une vieille passe)."""
        odj = self._odj(location=PAGE)
        self.assertEqual(odj.location, PAGE, "la page n'est pas prise pour la salle")
        with _Crochet(self.env, PAGE):
            corps = self._courriel(odj)
        self.assertEqual(corps.count(PAGE), 1)
        self.assertNotIn('Lieu :', corps)

    def test_vraie_adresse_garde_son_lieu(self):
        odj = self._odj(location='1100, rue Exemple, bureau 200', meeting_type='hybrid')
        with _Crochet(self.env, PAGE):
            corps = self._courriel(odj)
        self.assertIn('Lieu :', corps)
        self.assertIn('1100, rue Exemple, bureau 200', corps)
        self.assertIn('>Page du rendez-vous</a>', corps)

    def test_pdf_de_l_odj_avec_la_page(self):
        odj = self._odj()
        with _Crochet(self.env, PAGE):
            pdf = self._pdf(odj)
        self.assertIn('Page du rendez-vous', pdf)
        self.assertIn('href="%s"' % PAGE, pdf)
        self.assertNotIn(SALLE, pdf)

    def test_le_champ_suit_le_crochet(self):
        odj = self._odj()
        self.assertFalse(odj.meeting_page_url)
        odj.invalidate_recordset(['meeting_page_url'])
        with _Crochet(self.env, PAGE):
            self.assertEqual(odj.meeting_page_url, PAGE)

    # -- sans la page ------------------------------------------------------

    def test_sans_page_le_lien_de_visio_est_court(self):
        odj = self._odj()
        with _Crochet(self.env, False):
            corps = self._courriel(odj)
        self.assertIn('Lien de visio :', corps)
        self.assertIn('href="%s"' % SALLE, corps)
        self.assertIn('>Rejoindre la visio</a>', corps)
        self.assertNotIn('>%s</a>' % SALLE, corps, "plus d'adresse brute affichée")
        self.assertNotIn('Lieu :', corps)
        self.assertNotIn('La page du rendez-vous', corps)

    def test_sans_page_un_lien_de_visio_qui_n_est_pas_une_adresse(self):
        odj = self._odj(videocall_location='Téléphone : 514 555-0100', location=False)
        with _Crochet(self.env, False):
            corps = self._courriel(odj)
        self.assertIn('Téléphone : 514 555-0100', corps)
        self.assertNotIn('Rejoindre la visio', corps)

    def test_sans_page_un_javascript_reste_du_texte(self):
        odj = self._odj(videocall_location='javascript:alert(1)', location=False)
        with _Crochet(self.env, False):
            corps = self._courriel(odj)
        self.assertNotIn('href="javascript', corps)

    # -- migration ---------------------------------------------------------

    def test_migration_recrit_comme_le_catalogue(self):
        mig = _migration()
        for xmlid in mig.GABARITS:
            template = self.env.ref(xmlid)
            self.env.flush_all()
            for lang in ('fr_CA', 'en_US'):
                self.env.cr.execute(
                    "SELECT body_html ->> %s FROM mail_template WHERE id = %s",
                    [lang, template.id])
                livre = self.env.cr.fetchone()[0]
                self.assertIn(mig.MARQUEUR, livre, (xmlid, lang))
                avant = mig.defaire(livre, xmlid, lang)
                self.assertNotIn(mig.MARQUEUR, avant)
                self.assertNotIn('meeting_place', avant)
                self.assertEqual(mig.rewrite_body(avant, xmlid, lang), livre, (xmlid, lang))
                self.assertIsNone(mig.rewrite_body(livre, xmlid, lang), "déjà récrite")
                retouchee = avant.replace(mig.ANCRE_DETAILS, mig.ANCRE_DETAILS * 2)
                self.assertIsNone(mig.rewrite_body(retouchee, xmlid, lang), "ancre en double")

    def test_migration_en_base(self):
        """Une traduction d'avant est récrite ; une retouchée à la main reste."""
        mig = _migration()
        odj_tpl = self.env.ref('bf_meeting.meeting_agenda_mail_template')
        cr_tpl = self.env.ref('bf_meeting.meeting_report_mail_template')
        self.env.flush_all()
        lire = "SELECT body_html ->> 'fr_CA' FROM mail_template WHERE id = %s"
        self.env.cr.execute(lire, [odj_tpl.id])
        livre_odj = self.env.cr.fetchone()[0]
        self.env.cr.execute(lire, [cr_tpl.id])
        livre_cr = self.env.cr.fetchone()[0]
        poser = ("UPDATE mail_template SET body_html = jsonb_set(body_html, '{fr_CA}', "
                 "to_jsonb(%s::text)) WHERE id = %s")
        avant_cr = mig.defaire(livre_cr, 'bf_meeting.meeting_report_mail_template', 'fr_CA')
        self.env.cr.execute(poser, [mig.defaire(
            livre_odj, 'bf_meeting.meeting_agenda_mail_template', 'fr_CA'), odj_tpl.id])
        self.env.cr.execute(poser, [avant_cr + 'Note à la main' + mig.ANCRE_DETAILS,
                                    cr_tpl.id])
        laissees = mig.rewrite_templates(self.env)
        self.assertEqual(laissees, [('bf_meeting.meeting_report_mail_template', 'fr_CA')])
        self.env.cr.execute(lire, [odj_tpl.id])
        self.assertEqual(self.env.cr.fetchone()[0], livre_odj)
        self.env.cr.execute(lire, [cr_tpl.id])
        self.assertNotIn(mig.MARQUEUR, self.env.cr.fetchone()[0])


class _Crochet:
    """Remplace `_bf_meeting_page_url` le temps d'un bloc."""

    def __init__(self, env, page):
        self.env = env
        self.page = page
        self._patches = []

    def __enter__(self):
        page = self.page
        for name in ('meeting.agenda', 'meeting.record'):
            cls = type(self.env[name])
            p = patch.object(cls, '_bf_meeting_page_url',
                             lambda rec, _page=page: _page or False)
            p.start()
            self._patches.append(p)
        self.env.invalidate_all()
        return self

    def __exit__(self, *exc):
        for p in self._patches:
            p.stop()
        self.env.invalidate_all()
        return False
