"""Le jeton de la page change quand le BÉNÉFICIAIRE nommé change.

La partie que la page nomme est ici le bénéficiaire. Le nommer, le changer ou
le retirer remplace le jeton : le payeur qui avait ouvert la page avant qu'on
nomme le bénéficiaire ne la voit plus, et l'ancien bénéficiaire non plus. Ce
qui change la partie hors du mandat (fiche du bénéficiaire rattachée à une
autre société, fusionnée) aussi. Changer le payeur sous un bénéficiaire
nommé, ou passer à un autre contact du même bénéficiaire, ne change rien.
"""
from odoo.tests import TransactionCase, tagged

from odoo.addons.bf_stepbystep_clients.tests.test_portail import _Mandat


class _MandatPayeParUnTiers(_Mandat):

    def _monter(self):
        self.projet, _colonnes = self._mandat(self.env)
        Partenaire = self.env["res.partner"]
        self.payeur = Partenaire.create({
            "name": "Association qui paie", "is_company": True,
            "email": "payeur@essai.invalid"})
        self.autre_payeur = Partenaire.create({
            "name": "Fonds qui paie aussi", "is_company": True,
            "email": "fonds@essai.invalid"})
        self.beneficiaire = Partenaire.create({
            "name": "Bêta inc.", "is_company": True, "email": "info@beta.invalid"})
        self.aurelie = Partenaire.create({
            "name": "Aurélie Fictive", "parent_id": self.beneficiaire.id,
            "email": "aurelie@beta.invalid"})
        self.jean = Partenaire.create({
            "name": "Jean Fictif", "parent_id": self.beneficiaire.id,
            "email": "jean@beta.invalid"})
        self.gamma = Partenaire.create({
            "name": "Gamma coop", "is_company": True, "email": "info@gamma.invalid"})
        self.projet.partner_id = self.payeur
        self.projet.action_progression_portal_publish()

    def _jeton(self):
        self.env.invalidate_all()
        return self.projet.sudo().progression_portal_token


@tagged("post_install", "-at_install")
class TestJetonEtBeneficiaire(TransactionCase, _MandatPayeParUnTiers):

    def setUp(self):
        super().setUp()
        self._monter()

    def test_nommer_un_beneficiaire_remplace_le_jeton(self):
        """Le payeur tenait le lien avant qu'on nomme le
        bénéficiaire ; il ne doit pas voir la page de celui-ci."""
        avant = self._jeton()
        self.projet.bf_beneficiary_id = self.aurelie
        self.assertNotEqual(self._jeton(), avant)

    def test_changer_ou_retirer_le_beneficiaire_remplace_le_jeton(self):
        self.projet.bf_beneficiary_id = self.beneficiaire
        for cas, valeur in (("changer", self.gamma), ("retirer", False)):
            with self.subTest(cas):
                avant = self._jeton()
                self.projet.bf_beneficiary_id = valeur
                self.assertNotEqual(self._jeton(), avant)

    def test_un_autre_contact_du_meme_beneficiaire_garde_le_jeton(self):
        self.projet.bf_beneficiary_id = self.aurelie
        avant = self._jeton()
        self.projet.bf_beneficiary_id = self.jean
        self.projet.bf_beneficiary_id = self.beneficiaire
        self.assertEqual(self._jeton(), avant)

    def test_changer_le_payeur_sous_un_beneficiaire_garde_le_jeton(self):
        self.projet.bf_beneficiary_id = self.beneficiaire
        avant = self._jeton()
        self.projet.partner_id = self.autre_payeur
        self.assertEqual(self._jeton(), avant)

    def test_rattacher_le_beneficiaire_a_une_autre_societe_remplace_le_jeton(self):
        self.projet.bf_beneficiary_id = self.aurelie
        avant = self._jeton()
        self.aurelie.parent_id = self.gamma
        self.assertNotEqual(self._jeton(), avant)

    def test_rattacher_le_payeur_sous_un_beneficiaire_garde_le_jeton(self):
        contact = self.env["res.partner"].create({
            "name": "Paul du Payeur", "parent_id": self.payeur.id})
        self.projet.partner_id = contact
        self.projet.bf_beneficiary_id = self.beneficiaire
        avant = self._jeton()
        contact.parent_id = self.gamma
        self.assertEqual(self._jeton(), avant)

    def test_fusionner_le_beneficiaire_remplace_le_jeton(self):
        self.projet.bf_beneficiary_id = self.beneficiaire
        avant = self._jeton()
        self.env["base.partner.merge.automatic.wizard"]._merge(
            (self.beneficiaire | self.gamma).ids, dst_partner=self.gamma)
        self.env.invalidate_all()
        self.assertEqual(self.projet.bf_beneficiary_id, self.gamma, "prémisse : la fusion a déplacé le bénéficiaire")
        self.assertNotEqual(self._jeton(), avant)

    def test_supprimer_le_beneficiaire_remplace_le_jeton(self):
        self.projet.bf_beneficiary_id = self.gamma
        avant = self._jeton()
        self.gamma.unlink()
        self.env.invalidate_all()
        self.assertFalse(self.projet.bf_beneficiary_id)
        self.assertNotEqual(self._jeton(), avant)
