"""Au nom de qui les gestes du portail sont consignés au fil.

Sur un mandat payé par un tiers, c'est le bénéficiaire qui lit la page et qui y
agit. Ses dépôts et ses « rien à fournir » sont consignés à SON nom : sous celui
du donneur d'ordre, le fil disait d'un organisme qui n'a rien cliqué qu'il
n'avait rien à fournir. Sans bénéficiaire, rien ne change : le client du projet
signe, comme avant le pont.
"""
import re

from odoo.tests import HttpCase, tagged

from odoo.addons.bf_stepbystep_clients.tests.test_portail import _Mandat


@tagged("post_install", "-at_install")
class TestAuteurDesNotesDuPortail(HttpCase, _Mandat):

    def setUp(self):
        super().setUp()
        self.projet, self.colonnes = self._mandat(self.env)
        Piece = self.env["bf.progression.document"]
        self.requise = Piece.create({
            "name": "États financiers fictifs", "stage_id": self.colonnes[1].id,
            "required": True})
        self.facultative = Piece.create({
            "name": "Étude de marché fictive", "stage_id": self.colonnes[1].id,
            "required": False})
        self.payeur = self.projet.partner_id
        self.beneficiaire = self.env["res.partner"].create({
            "name": "Bêta inc.", "is_company": True})
        self.projet.action_progression_portal_publish()

    @property
    def page(self):
        """Lue au moment de la requête : nommer le bénéficiaire remplace
        l'adresse de la page."""
        self.env.invalidate_all()
        return "/progression/%s/%s" % (
            self.projet.id, self.projet.sudo().progression_portal_token)

    def _agir(self):
        """Un dépôt et un « rien à fournir », par la vraie page. Rend les deux
        notes consignées au fil, et le fil qui les porte."""
        csrf = re.search(r'name="csrf_token" value="([^"]+)"',
                         self.url_open(self.page).text).group(1)
        depot = self.url_open(
            "%s/deposit/%s" % (self.page, self.requise.id), data={"csrf_token": csrf},
            files={"file": ("etats.pdf", b"%PDF-1.4 essai")}, allow_redirects=False)
        clic = self.url_open(
            "%s/nothing/%s" % (self.page, self.facultative.id), data={"csrf_token": csrf},
            allow_redirects=False)
        self.assertEqual((depot.status_code, clic.status_code), (303, 303))
        self.env.invalidate_all()
        fil = self.projet.sudo().progression_deposit_ids.task_id
        self.assertTrue(fil)
        self.assertEqual(self.projet.sudo().progression_waiver_ids.task_id, fil)
        notes = fil.sudo().message_ids
        du_depot = notes.filtered(lambda m: "États financiers fictifs" in (m.body or ""))
        du_clic = notes.filtered(lambda m: "Étude de marché fictive" in (m.body or ""))
        self.assertEqual((len(du_depot), len(du_clic)), (1, 1))
        return du_depot, du_clic, fil

    def test_avec_un_beneficiaire_les_notes_sont_a_son_nom(self):
        self.projet.bf_beneficiary_id = self.beneficiaire
        du_depot, du_clic, fil = self._agir()
        self.assertEqual(du_depot.author_id, self.beneficiaire)
        self.assertEqual(du_clic.author_id, self.beneficiaire)
        # Signer n'abonne personne : ni le bénéficiaire, ni le payeur.
        self.assertNotIn(self.beneficiaire, fil.sudo().message_partner_ids)
        self.assertNotIn(self.payeur, fil.sudo().message_partner_ids)

    def test_un_beneficiaire_saisi_comme_contact_signe_lui_meme(self):
        contact = self.env["res.partner"].create({
            "name": "Jean Fictif", "parent_id": self.beneficiaire.id})
        self.projet.bf_beneficiary_id = contact
        du_depot, du_clic, _fil = self._agir()
        self.assertEqual(du_depot.author_id, contact)
        self.assertEqual(du_clic.author_id, contact)

    def test_sans_beneficiaire_le_client_du_projet_signe_encore(self):
        self.assertFalse(self.projet.bf_beneficiary_id)
        du_depot, du_clic, _fil = self._agir()
        self.assertEqual(du_depot.author_id, self.payeur)
        self.assertEqual(du_clic.author_id, self.payeur)
