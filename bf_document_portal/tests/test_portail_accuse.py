"""Qui accuse réception, et quel texte le portail sert.

Écrits négatifs d'abord : ce que le portail ne doit PAS permettre.
"""
import re

from odoo import http
from odoo.tests import HttpCase, tagged


@tagged('post_install', '-at_install')
class TestPortailAccuse(HttpCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        groupe_doc = cls.env.ref('project_knowledge_matrix.group_document_user')
        cls.employe_a = cls.env['res.users'].create({
            'name': 'Employé A', 'login': 'portail-employe-a', 'password': 'portail-employe-a',
            'groups_id': [(6, 0, [cls.env.ref('base.group_user').id, groupe_doc.id])],
        })
        cls.employe_b = cls.env['res.users'].create({
            'name': 'Employé B', 'login': 'portail-employe-b', 'password': 'portail-employe-b',
            'groups_id': [(6, 0, [cls.env.ref('base.group_user').id, groupe_doc.id])],
        })
        cls.societe = cls.env['res.partner'].create({'name': 'Client essai', 'is_company': True})
        cls.contact = cls.env['res.partner'].create({
            'name': 'Contact essai', 'parent_id': cls.societe.id, 'email': 'contact@example.test'})
        cls.portail = cls.env['res.users'].create({
            'name': 'Contact essai', 'login': 'portail-contact', 'password': 'portail-contact',
            'partner_id': cls.contact.id,
            'groups_id': [(6, 0, [cls.env.ref('base.group_portal').id])],
        })
        type_doc = cls.env['project.document.type'].create({
            'name': 'Politique essai', 'code': 'TEST-PORTAIL', 'is_internal': True})
        cls.document = cls.env['project.document'].create({
            'name': 'Politique essai', 'code': 'TEST-POL', 'type_id': type_doc.id})
        cls.v1 = cls.env['project.document.version'].create({
            'document_id': cls.document.id, 'version_number': '1.0', 'state': 'released',
            'release_date': '2026-01-15'})
        cls.v2 = cls.env['project.document.version'].create({
            'document_id': cls.document.id, 'version_number': '1.1', 'state': 'draft'})
        Distribution = cls.env['project.document.distribution']
        cls.pour_b = Distribution.create({
            'version_id': cls.v1.id, 'recipient_type': 'employee',
            'user_id': cls.employe_b.id, 'state': 'pending'})
        cls.pour_client = Distribution.create({
            'version_id': cls.v1.id, 'recipient_type': 'partner',
            'partner_id': cls.societe.id, 'state': 'pending'})

    # ── Qui accuse ──────────────────────────────────────────────────────

    def test_un_collegue_qui_lit_n_accuse_pas_pour_autrui(self):
        """🔴 A lit la distribution de B (règle du groupe documentaire) ;
        son clic n'enregistre plus l'accusé AU NOM de B."""
        self.assertTrue(self.pour_b.with_user(self.employe_a).has_access('read'))
        self.authenticate('portail-employe-a', 'portail-employe-a')
        self.url_open('/my/documents/%s/acknowledge' % self.pour_b.id,
                      data={'csrf_token': self._csrf()}, allow_redirects=False)
        self.pour_b.invalidate_recordset()
        self.assertEqual(self.pour_b.state, 'pending')
        self.assertFalse(self.pour_b._portal_peut_accuser(self.employe_a))

    def test_le_destinataire_accuse(self):
        self.authenticate('portail-employe-b', 'portail-employe-b')
        self.url_open('/my/documents/%s/acknowledge' % self.pour_b.id,
                      data={'csrf_token': self._csrf()}, allow_redirects=False)
        self.pour_b.invalidate_recordset()
        self.assertEqual(self.pour_b.state, 'acknowledged')
        self.assertEqual(self.pour_b.acknowledged_by_user_id, self.employe_b)

    def test_le_porteur_du_lien_accuse_sans_compte(self):
        jeton = self.pour_client._portal_ensure_token()
        self.assertFalse(self.pour_client._portal_peut_accuser(
            self.env.ref('base.public_user'), 'mauvais-jeton'))
        self.assertTrue(self.pour_client._portal_peut_accuser(
            self.env.ref('base.public_user'), jeton))

    def test_un_contact_de_la_societe_destinataire_accuse(self):
        self.assertTrue(self.pour_client._portal_peut_accuser(self.portail))
        self.assertFalse(self.pour_b._portal_peut_accuser(self.portail))

    # ── Quel texte ──────────────────────────────────────────────────────

    def test_le_portail_sert_la_version_distribuee(self):
        self.assertEqual(self.pour_b._portal_version_servie(), self.v1)

    def test_une_distribution_rappelee_ne_sert_rien(self):
        self.pour_b.state = 'recalled'
        self.assertFalse(self.pour_b._portal_version_servie())
        self.assertFalse(self.pour_b._portal_version_servie(corps=True))

    def test_le_corps_d_une_version_en_preparation_ne_se_sert_jamais(self):
        brouillon = self.env['project.document.distribution'].create({
            'version_id': self.v2.id, 'recipient_type': 'employee',
            'user_id': self.employe_b.id, 'state': 'pending'})
        self.assertFalse(brouillon._portal_version_servie(corps=True))
        # Son fichier joint, figé, reste servi.
        self.assertEqual(brouillon._portal_version_servie(), self.v2)

    # ── La liste ────────────────────────────────────────────────────────

    def test_la_liste_ouvre_les_documents_d_un_usager_portail(self):
        """Le lien de « Mes documents » porte le jeton : sans lui, un usager
        portail (aucun droit ORM) était renvoyé à /my."""
        self.authenticate('portail-contact', 'portail-contact')
        page = self.url_open('/my/documents').text
        self.pour_client.invalidate_recordset()
        self.assertTrue(self.pour_client.access_token)
        self.assertIn('access_token=%s' % self.pour_client.access_token, page)
        self.assertNotIn('/my/documents/%s' % self.pour_b.id, page)
        detail = self.url_open('/my/documents/%s?access_token=%s' % (
            self.pour_client.id, self.pour_client.access_token), allow_redirects=False)
        self.assertEqual(detail.status_code, 200)

    def _csrf(self):
        return http.Request.csrf_token(self)

    # ── Seconde passe : le jeton du formulaire, le corps sans instantané ──

    def test_la_page_ne_remet_pas_le_jeton_de_l_enregistrement(self):
        """🔴 B ouvre sa liste (un jeton est frappé pour SA distribution) ; A
        ouvre la page de B par son droit de lecture : le formulaire ne porte
        pas ce jeton, et le clic de A n'accuse rien au nom de B."""
        self.authenticate('portail-employe-b', 'portail-employe-b')
        self.url_open('/my/documents')
        self.pour_b.invalidate_recordset()
        jeton = self.pour_b.access_token
        self.assertTrue(jeton)
        self.authenticate('portail-employe-a', 'portail-employe-a')
        page = self.url_open('/my/documents/%s' % self.pour_b.id).text
        self.assertNotIn(jeton, page)
        champ = re.search(r'name="access_token" value="([^"]*)"', page)
        self.url_open('/my/documents/%s/acknowledge' % self.pour_b.id,
                      data={'csrf_token': self._csrf(),
                            'access_token': champ.group(1) if champ else ''},
                      allow_redirects=False)
        self.pour_b.invalidate_recordset()
        self.assertEqual(self.pour_b.state, 'pending')

    def test_le_porteur_du_lien_garde_son_jeton_dans_le_formulaire(self):
        """Contre-épreuve : qui arrive par le lien à jeton le retrouve dans le
        formulaire, et son accusé passe."""
        jeton = self.pour_client._portal_ensure_token()
        page = self.url_open('/my/documents/%s?access_token=%s' % (self.pour_client.id, jeton)).text
        self.assertIn('value="%s"' % jeton, page)

    def test_version_publiee_sans_instantane_ne_sert_pas_le_brouillon(self):
        """🔴 La 1.0 est publiée sans instantané figé, la 1.1 est en brouillon :
        le corps vivant est celui de la 1.1, il ne sort pas sous le numéro 1.0."""
        self.document.body_source = 'internal'
        self.env['project.document.section'].create({
            'document_id': self.document.id, 'code': 'PROCEDURE', 'name': 'Procedure',
            'sequence': 10, 'content': '<p>TEMOIN-BROUILLON-V2</p>'})
        self.assertFalse(self.v1.section_ids)
        jeton = self.pour_client._portal_ensure_token()
        page = self.url_open('/my/documents/%s?access_token=%s' % (self.pour_client.id, jeton)).text
        self.assertNotIn('TEMOIN-BROUILLON-V2', page)
        self.assertFalse(self.pour_client._portal_version_servie(corps=True))

    def test_version_publiee_sans_instantane_ni_brouillon_sert_son_corps(self):
        """Contre-épreuve : sans autre version en préparation, le corps vivant
        EST celui de la version publiée, et il se sert."""
        self.v2.unlink()
        self.document.body_source = 'internal'
        self.env['project.document.section'].create({
            'document_id': self.document.id, 'code': 'PROCEDURE', 'name': 'Procedure',
            'sequence': 10, 'content': '<p>TEMOIN-PUBLIE-V1</p>'})
        jeton = self.pour_client._portal_ensure_token()
        page = self.url_open('/my/documents/%s?access_token=%s' % (self.pour_client.id, jeton)).text
        self.assertIn('TEMOIN-PUBLIE-V1', page)
