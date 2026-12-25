"""Le taux de la fiche du client sur les devis."""
from odoo import Command
from odoo.tests import Form, TransactionCase, new_test_user, tagged


@tagged('post_install', '-at_install', 'bf_hour_bank_sale')
class TestTauxDevis(TransactionCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.heure = cls.env.ref('uom.product_uom_hour')
        cls.client = cls.env['res.partner'].create({
            'name': 'Client Devis Taux', 'is_company': True, 'bf_hourly_rate': 85.0})
        cls.contact = cls.env['res.partner'].create({
            'name': 'Contact Devis', 'parent_id': cls.client.id})
        cls.sans_taux = cls.env['res.partner'].create({'name': 'Client Sans Taux'})
        cls.heures = cls.env['product.product'].create({
            'name': 'Heures essai', 'type': 'service', 'list_price': 95.0,
            'uom_id': cls.heure.id, 'uom_po_id': cls.heure.id, 'taxes_id': False})
        cls.forfait = cls.env['product.product'].create({
            'name': 'Forfait essai', 'type': 'service', 'list_price': 300.0, 'taxes_id': False})
        cls.liste = cls.env['product.pricelist'].create({'name': 'Liste essai taux'})

    def _devis(self, partner, product=None, **ligne):
        return self.env['sale.order'].create({
            'partner_id': partner.id, 'pricelist_id': self.liste.id,
            'order_line': [Command.create({
                'product_id': (product or self.heures).id, 'product_uom_qty': 2, **ligne})],
        }).order_line

    def test_taux_du_client_et_de_son_contact(self):
        self.assertEqual(self._devis(self.client).price_unit, 85.0)
        self.assertEqual(self._devis(self.contact).price_unit, 85.0)
        self.assertEqual(self._devis(self.sans_taux).price_unit, 95.0)
        self.assertEqual(self._devis(self.client, self.forfait).price_unit, 300.0)

    def test_prix_tape_garde_et_lignes_existantes(self):
        # Tapé à l'écran : par l'API, Odoo ne tient pas un prix donné pour manuel.
        tape = self._devis(self.client)
        with Form(tape.order_id) as f, f.order_line.edit(0) as ligne:
            ligne.price_unit = 70.0
        auto = self._devis(self.client)
        self.client.bf_hourly_rate = 120.0
        self.env.flush_all()
        self.assertEqual((tape.price_unit, auto.price_unit), (70.0, 85.0))
        with Form(tape.order_id) as f, f.order_line.edit(0) as ligne:
            ligne.product_uom_qty = 5
        self.assertEqual((tape.product_uom_qty, tape.price_unit), (5, 70.0))

    def test_journee(self):
        jour = self.env.ref('uom.product_uom_day')
        self.assertAlmostEqual(
            self._devis(self.client, product_uom=jour.id).price_unit,
            self.heure._compute_price(85.0, jour), 2)

    def test_rabais_de_liste_non_cumule(self):
        self.env.user.groups_id += self.env.ref('sale.group_discount_per_so_line')
        self.liste.item_ids = [Command.create({
            'applied_on': '3_global', 'compute_price': 'percentage', 'percent_price': 10})]
        ligne = self._devis(self.client)
        self.assertEqual((ligne.price_unit, ligne.discount), (85.0, 0.0))
        temoin = self._devis(self.sans_taux)
        self.assertAlmostEqual(temoin.price_subtotal, 171.0, 2)

    def test_vendeur_a_l_ecran(self):
        vendeur = new_test_user(self.env, 'vendeur_taux_essai',
                                groups='sales_team.group_sale_salesman_all_leads')
        with Form(self.env['sale.order'].with_user(vendeur)) as f:
            f.partner_id = self.client
            with f.order_line.new() as ligne:
                ligne.product_id = self.heures
                self.assertEqual(ligne.price_unit, 85.0)
        self.assertEqual(self.client.with_user(vendeur).bf_hourly_rate, 85.0)
        self.assertIn('bf_hourly_rate', self.env['res.partner'].with_user(vendeur).get_view(
            self.env.ref('base.view_partner_form').id, 'form')['arch'])
