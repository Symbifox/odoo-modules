"""Le taux horaire vit sur la fiche du client."""
import importlib.util
from pathlib import Path

from odoo import Command
from odoo.exceptions import AccessError
from odoo.tests import Form, TransactionCase, new_test_user, tagged


@tagged('post_install', '-at_install', 'bf_hour_bank')
class TestTauxClient(TransactionCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.heure = cls.env.ref('uom.product_uom_hour')
        cls.client = cls.env['res.partner'].create({
            'name': 'Client Taux Co', 'is_company': True, 'bf_hourly_rate': 85.0})
        cls.contact = cls.env['res.partner'].create({
            'name': 'Comptes payables', 'parent_id': cls.client.id})
        cls.heures = cls.env['product.product'].create({
            'name': 'Heures essai', 'type': 'service', 'list_price': 95.0,
            'uom_id': cls.heure.id, 'uom_po_id': cls.heure.id, 'taxes_id': False})
        cls.unite = cls.env['product.product'].create({
            'name': "Banque à l'unité", 'type': 'service', 'list_price': 300.0, 'taxes_id': False})

    def _banque(self, **vals):
        return self.env['hour.bank.client'].create({'partner_id': self.client.id, **vals})

    def _ligne(self, product=None, partner=None, move_type='out_invoice', **vals):
        return self.env['account.move'].create({
            'move_type': move_type, 'partner_id': (partner or self.client).id,
            'invoice_line_ids': [Command.create({'product_id': (product or self.heures).id, **vals})],
        }).invoice_line_ids

    def test_banque_lit_et_ecrit_la_fiche(self):
        a, b = self._banque(name='A'), self._banque(name='B', partner_id=self.contact.id)
        self.assertEqual((a.invoice_hourly_rate, b.invoice_hourly_rate), (85.0, 85.0))
        b.invoice_hourly_rate = 90.0
        self.assertEqual((self.client.bf_hourly_rate, a.invoice_hourly_rate), (90.0, 90.0))
        self.assertFalse(self.contact.bf_hourly_rate)
        self.client.bf_hourly_rate = 100.0
        self.assertEqual(b.invoice_hourly_rate, 100.0)

    def test_creer_une_banque_sans_taux_ne_vide_pas_la_fiche(self):
        self._banque()
        with Form(self.env['hour.bank.client']) as f:
            f.partner_id = self.client
            self.assertEqual(f.invoice_hourly_rate, 85.0)
        self.assertEqual(self.client.bf_hourly_rate, 85.0)

    def test_facture_directe(self):
        self.assertEqual(self._ligne().price_unit, 85.0)
        self.assertEqual(self._ligne(partner=self.contact).price_unit, 85.0)
        self.assertEqual(self._ligne(price_unit=60.0).price_unit, 60.0)
        self.assertEqual(self._ligne(self.unite).price_unit, 300.0)
        autre = self.env['res.partner'].create({'name': 'Sans taux'})
        self.assertEqual(self._ligne(partner=autre).price_unit, 95.0)

    def test_facture_fournisseur_et_produit_non_vendu(self):
        self.heures.standard_price = 40.0
        self.assertEqual(self._ligne(move_type='in_invoice').price_unit, 40.0)
        self.heures.sale_ok = False
        self.assertEqual(self._ligne().price_unit, 95.0)

    def test_produit_de_la_banque_vendu_a_l_unite(self):
        banque = self._banque(invoice_product_id=self.unite.id)
        self.assertEqual(self._ligne(self.unite).price_unit, 85.0)
        banque.active = False
        self.assertEqual(self._ligne(self.unite).price_unit, 300.0)

    def test_journee_et_devise(self):
        jour = self.env.ref('uom.product_uom_day')
        self.assertAlmostEqual(self._ligne(product_uom_id=jour.id).price_unit,
                               self.heure._compute_price(85.0, jour), 2)
        societe = self.env.company
        devise = self.env['res.currency'].create({
            'name': 'ZZT', 'symbol': 'Z', 'rounding': 0.01,
            'rate_ids': [Command.create({'name': '2020-01-01', 'rate': 2.0, 'company_id': societe.id})]})
        prix = self.client._bf_hourly_price(self.heures, self.heure, societe, devise, '2026-01-01')
        attendu = societe.currency_id._convert(85.0, devise, societe, '2026-01-01')
        self.assertNotEqual(attendu, 85.0)
        self.assertAlmostEqual(prix, attendu, 2)

    def test_lignes_existantes_intactes(self):
        ligne = self._ligne()
        self.client.bf_hourly_rate = 120.0
        self.env.flush_all()
        self.env.invalidate_all()
        self.assertEqual(ligne.price_unit, 85.0)

    def test_droits(self):
        simple = new_test_user(self.env, 'simple_essai', groups='base.group_user')
        with self.assertRaises(AccessError):
            self.client.with_user(simple).read(['bf_hourly_rate'])
        # Gère les banques sans pouvoir modifier un contact.
        gere = new_test_user(self.env, 'gere_essai', groups='project.group_project_manager')
        banque = self._banque()
        banque.with_user(gere).invoice_hourly_rate = 77.0
        self.assertEqual(self.client.bf_hourly_rate, 77.0)
        compta = new_test_user(self.env, 'compta_essai', groups='account.group_account_invoice')
        with Form(self.env['account.move'].with_user(compta).with_context(
                default_move_type='out_invoice')) as f:
            f.partner_id = self.client
            with f.invoice_line_ids.new() as ligne:
                ligne.product_id = self.heures
                self.assertEqual(ligne.price_unit, 77.0)

    def test_migration(self):
        cr = self.env.cr
        cr.execute("ALTER TABLE hour_bank_client ADD COLUMN IF NOT EXISTS invoice_hourly_rate numeric")
        neuf = self.env['res.partner'].create({'name': 'Migré', 'is_company': True})
        enfant = self.env['res.partner'].create({'name': 'Contact migré', 'parent_id': neuf.id})
        archivee = self._banque(partner_id=neuf.id, name='Vieille', active=False)
        active = self._banque(partner_id=enfant.id, name='Active')
        rempli = self._banque()
        self.env.flush_all()
        for banque, taux in ((archivee, 60), (active, 95), (rempli, 50)):
            cr.execute("UPDATE hour_bank_client SET invoice_hourly_rate = %s WHERE id = %s",
                       (taux, banque.id))
        chemin = Path(__file__).parents[1] / 'migrations/18.0.1.20.0/post-migrate.py'
        spec = importlib.util.spec_from_file_location('mig_essai', chemin)
        mig = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mig)
        with self.assertLogs(mig._logger, 'WARNING'):
            mig.migrate(cr, '18.0.1.19.0')
        self.env.invalidate_all()
        self.assertEqual(neuf.bf_hourly_rate, 95.0)
        self.assertEqual(self.client.bf_hourly_rate, 85.0)
