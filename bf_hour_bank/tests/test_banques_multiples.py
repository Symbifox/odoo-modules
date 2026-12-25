"""Plusieurs banques par client, lien facture → banque, conditions de
paiement, notes de crédit, palier « non facturées » sur le reste non couvert,
totaux sans « −0,00 »."""
import math
import re
from datetime import date, timedelta

from odoo.tests import Form, TransactionCase, tagged


@tagged('post_install', '-at_install', 'bf_hour_bank')
class TestBanquesMultiples(TransactionCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.client = cls.env['res.partner'].create({'name': 'Client Multi Co', 'is_company': True})
        cls.contact = cls.env['res.partner'].create({'name': 'Comptes payables', 'parent_id': cls.client.id})
        cls.autre_client = cls.env['res.partner'].create({'name': 'Autre Client Multi', 'is_company': True})
        cls.projet_a = cls.env['project.project'].create({
            'name': 'Projet Multi A', 'allow_timesheets': True, 'partner_id': cls.client.id})
        cls.projet_b = cls.env['project.project'].create({
            'name': 'Projet Multi B', 'allow_timesheets': True, 'partner_id': cls.client.id})
        cls.heures = cls.env['product.product'].create({
            'name': 'Heures multi', 'type': 'service', 'list_price': 95.0})
        cls.journal = cls.env['account.journal'].search(
            [('type', '=', 'sale'), ('company_id', '=', cls.env.company.id)], limit=1)
        cls.employe = cls.env.ref('hr.employee_admin', raise_if_not_found=False) \
            or cls.env['hr.employee'].create({'name': 'Test Emp'})
        Term = cls.env['account.payment.term']
        cls.terme_45 = Term.create({'name': '45 jours (essai)', 'line_ids': [(0, 0, {
            'value': 'percent', 'value_amount': 100.0, 'nb_days': 45})]})
        cls.terme_30 = Term.create({'name': '30 jours (essai)', 'line_ids': [(0, 0, {
            'value': 'percent', 'value_amount': 100.0, 'nb_days': 30})]})
        cls.today = date.today()

    # ------------------------------------------------------------------ aides

    def _banque(self, projets, partner=None, **vals):
        return self.env['hour.bank.client'].create({
            'partner_id': (partner or self.client).id,
            'project_ids': [(6, 0, projets.ids)],
            'product_filter_mode': 'include',
            'filter_product_ids': [(6, 0, [self.heures.id])],
            **vals,
        })

    def _fdt(self, projet, heures, jours):
        return self.env['account.analytic.line'].create({
            'name': 'FDT %sh' % heures, 'date': self.today - timedelta(days=jours),
            'unit_amount': heures, 'project_id': projet.id, 'employee_id': self.employe.id,
        })

    def _facture(self, qty, jours, partner=None, poster=True, **vals):
        move = self.env['account.move'].create({
            'move_type': 'out_invoice',
            'partner_id': (partner or self.contact).id,
            'invoice_date': self.today - timedelta(days=jours),
            'journal_id': self.journal.id,
            'invoice_line_ids': [(0, 0, {
                'product_id': self.heures.id, 'quantity': qty, 'price_unit': 75.0})],
            **vals,
        })
        if poster:
            move.action_post()
        return move

    def _solde(self, bank):
        bank.invalidate_recordset(['current_balance'])
        return bank._get_report_data()['balance']

    def _extourner(self, move):
        refund = move._reverse_moves(
            default_values_list=[{'invoice_date': move.invoice_date}], cancel=True)
        return refund

    # ------------------------------------------------------------------ nom

    def test_nom_suit_le_client_sauf_s_il_est_choisi(self):
        bank = self._banque(self.projet_a)
        self.assertEqual(bank.name, 'Client Multi Co')
        bank.partner_id = self.autre_client
        self.assertEqual(bank.name, 'Autre Client Multi')
        bank.name = 'Banque soutien'
        bank.partner_id = self.client
        self.assertEqual(bank.name, 'Banque soutien')
        # Au formulaire aussi : un nom resté celui du client suit le nouveau.
        autre = self._banque(self.projet_b)
        with Form(autre) as f:
            f.partner_id = self.autre_client
            self.assertEqual(f.name, 'Autre Client Multi')

    def test_nom_donne_a_la_creation_reste(self):
        bank = self._banque(self.projet_a, name='Banque projet A')
        self.assertEqual(bank.name, 'Banque projet A')

    # ------------------------------------------------------------------ lien

    def test_une_seule_banque_lien_pose_seul(self):
        bank = self._banque(self.projet_a)
        move = self._facture(5.0, 3)
        self.assertEqual(move.hour_bank_id, bank)
        self._fdt(self.projet_a, 2.0, 2)
        self.assertAlmostEqual(self._solde(bank), 3.0, places=2)

    def test_deux_banques_facture_liee_ne_credite_que_la_sienne(self):
        bank_a = self._banque(self.projet_a, name='A')
        bank_b = self._banque(self.projet_b, name='B')
        move = self._facture(5.0, 3)
        # Deux banques : rien n'est deviné, et la facture ne crédite personne.
        self.assertFalse(move.hour_bank_id)
        self.assertAlmostEqual(self._solde(bank_a), 0.0, places=2)
        self.assertAlmostEqual(self._solde(bank_b), 0.0, places=2)
        move.hour_bank_id = bank_a
        self.assertAlmostEqual(self._solde(bank_a), 5.0, places=2)
        self.assertAlmostEqual(self._solde(bank_b), 0.0, places=2)
        self.assertEqual(bank_a.credited_invoice_count, 1)
        self.assertEqual(bank_b.credited_invoice_count, 0)

    def test_seconde_banque_ne_reprend_pas_l_historique(self):
        bank_a = self._banque(self.projet_a, name='A')
        move = self._facture(5.0, 3)
        self.assertEqual(move.hour_bank_id, bank_a)
        bank_b = self._banque(self.projet_b, name='B')
        self.assertAlmostEqual(self._solde(bank_a), 5.0, places=2)
        self.assertAlmostEqual(self._solde(bank_b), 0.0, places=2)

    def test_sans_lien_banque_seule_comme_avant(self):
        # Facture d'avant la banque (sans lien) : la règle du client s'applique.
        move = self._facture(4.0, 3)
        bank = self._banque(self.projet_a)
        self.assertFalse(move.hour_bank_id)
        self.assertAlmostEqual(self._solde(bank), 4.0, places=2)
        # Une seconde banque active : la banque jusque-là seule garde ce qu'elle
        # comptait (la facture lui est liée), la nouvelle n'en reprend rien.
        autre = self._banque(self.projet_b, name='B')
        self.assertEqual(move.hour_bank_id, bank)
        self.assertAlmostEqual(self._solde(bank), 4.0, places=2)
        self.assertAlmostEqual(self._solde(autre), 0.0, places=2)
        # Facture sans lien quand les deux la compteraient : personne ne la crédite…
        move2 = self._facture(1.0, 2)
        self.assertFalse(move2.hour_bank_id)
        self.assertTrue(move2.hour_bank_choice_needed)
        self.assertAlmostEqual(self._solde(bank), 4.0, places=2)
        # … jusqu'à ce que l'autre soit archivée : la règle de la banque seule revient.
        autre.active = False
        self.assertAlmostEqual(self._solde(bank), 5.0, places=2)
        # Quel que soit le contexte : une sonde en active_test=False mesure la même règle.
        self.assertAlmostEqual(
            bank.with_context(active_test=False)._get_report_data()['balance'], 5.0, places=2)
        # Désarchivée : la banque seule garde ce qu'elle comptait entre-temps.
        autre.active = True
        self.assertEqual(move2.hour_bank_id, bank)
        self.assertAlmostEqual(self._solde(bank), 5.0, places=2)
        self.assertAlmostEqual(self._solde(autre), 0.0, places=2)

    def test_partenaire_de_facturation_respecte_par_le_lien(self):
        bank = self._banque(self.projet_a, invoice_partner_ids=[(6, 0, [self.contact.id])])
        hors_filtre = self._facture(2.0, 3, partner=self.client)
        self.assertFalse(hors_filtre.hour_bank_id)
        dans_filtre = self._facture(3.0, 3)
        self.assertEqual(dans_filtre.hour_bank_id, bank)
        self.assertAlmostEqual(self._solde(bank), 3.0, places=2)

    def test_facture_supplementaire_liee_a_sa_banque(self):
        move = self._facture(2.0, 3, partner=self.autre_client)
        bank = self._banque(self.projet_a, extra_invoice_ids=[(6, 0, [move.id])])
        self.assertEqual(move.hour_bank_id, bank)
        self.assertAlmostEqual(self._solde(bank), 2.0, places=2)
        # Le recalcul (montée, changement de ligne) la garde à la banque qui la compte.
        move.hour_bank_id = False
        move._compute_hour_bank_id()
        self.assertEqual(move.hour_bank_id, bank)

    # ------------------------------------------------------------------ notes de crédit

    def test_note_de_credit_retire_les_heures(self):
        bank = self._banque(self.projet_a)
        move = self._facture(5.0, 3)
        self.assertAlmostEqual(self._solde(bank), 5.0, places=2)
        refund = self._extourner(move)
        self.assertEqual(refund.move_type, 'out_refund')
        self.assertEqual(refund.state, 'posted')
        self.assertEqual(refund.hour_bank_id, bank)
        self.assertAlmostEqual(self._solde(bank), 0.0, places=2)
        self.assertEqual(bank.credited_invoice_count, 2)
        libelles = {e['project'] for e in bank._get_report_data()['entries']}
        self.assertIn('Credit note', libelles)

    def test_note_de_credit_d_une_facture_supplementaire(self):
        move = self._facture(2.0, 3, partner=self.autre_client)
        bank = self._banque(self.projet_a, extra_invoice_ids=[(6, 0, [move.id])])
        # La facture supplémentaire est liée à la banque qui la liste ; sa note
        # de crédit en hérite.
        self.assertEqual(move.hour_bank_id, bank)
        refund = self._extourner(move)
        self.assertEqual(refund.hour_bank_id, bank)
        self.assertAlmostEqual(self._solde(bank), 0.0, places=2)
        # Lien retiré à la main : la note de crédit d'une facture supplémentaire
        # reste comptée, comme la facture elle-même.
        refund.hour_bank_id = False
        self.assertAlmostEqual(self._solde(bank), 0.0, places=2)
        self.assertEqual(bank.credited_invoice_count, 2)

    def test_note_de_credit_anterieure_a_l_ajout_aux_supplementaires(self):
        # Facture et note de crédit d'un client sans banque, puis la facture est
        # ajoutée aux supplémentaires : sa note de crédit retire ses heures.
        move = self._facture(2.0, 3, partner=self.autre_client)
        refund = self._extourner(move)
        self.assertFalse(refund.hour_bank_id)
        bank = self._banque(self.projet_a)
        bank.extra_invoice_ids = [(4, move.id)]
        self.assertEqual(move.hour_bank_id, bank)
        self.assertAlmostEqual(self._solde(bank), 0.0, places=2)

    def test_note_de_credit_suit_sa_facture_ajoutee_apres_coup(self):
        # Le client de la facture a sa propre banque, qui comptait la facture ET
        # sa note de crédit. Ajoutée aux supplémentaires d'une autre banque, la
        # facture y emmène sa note de crédit ; retirée, elle la ramène.
        bank_autre = self._banque(self.projet_b, partner=self.autre_client, name='Autre')
        move = self._facture(2.0, 3, partner=self.autre_client)
        refund = self._extourner(move)
        self.assertEqual(refund.hour_bank_id, bank_autre)
        bank = self._banque(self.projet_a)
        bank.extra_invoice_ids = [(4, move.id)]
        self.assertEqual(refund.hour_bank_id, bank)
        self.assertAlmostEqual(self._solde(bank), 0.0, places=2)
        self.assertAlmostEqual(self._solde(bank_autre), 0.0, places=2)
        bank.extra_invoice_ids = [(3, move.id)]
        self.assertEqual(move.hour_bank_id, bank_autre)
        self.assertEqual(refund.hour_bank_id, bank_autre)
        self.assertAlmostEqual(self._solde(bank), 0.0, places=2)
        self.assertAlmostEqual(self._solde(bank_autre), 0.0, places=2)

    def test_note_de_credit_partielle(self):
        bank = self._banque(self.projet_a)
        move = self._facture(5.0, 3)
        refund = self.env['account.move'].create({
            'move_type': 'out_refund', 'partner_id': self.contact.id,
            'invoice_date': self.today, 'journal_id': self.journal.id,
            'reversed_entry_id': move.id,
            'invoice_line_ids': [(0, 0, {
                'product_id': self.heures.id, 'quantity': 1.5, 'price_unit': 75.0})],
        })
        refund.action_post()
        self.assertAlmostEqual(self._solde(bank), 3.5, places=2)

    # ------------------------------------------------------------------ assistant

    def test_assistant_lie_la_facture_et_pose_les_conditions(self):
        bank_a = self._banque(self.projet_a, name='A', invoice_payment_term_id=self.terme_45.id,
                              invoice_product_id=self.heures.id, invoice_hourly_rate=75.0)
        self._banque(self.projet_b, name='B')
        self._fdt(self.projet_a, 3.0, 2)
        wiz = self.env['hour.bank.invoice.wizard'].create({'bank_id': bank_a.id})
        self.assertEqual(wiz.payment_term_id, self.terme_45)
        action = wiz.action_create_invoice()
        move = self.env['account.move'].browse(action['res_id'])
        self.assertEqual(move.hour_bank_id, bank_a)
        self.assertEqual(move.invoice_payment_term_id, self.terme_45)
        move.action_post()
        self.assertAlmostEqual(self._solde(bank_a), 0.0, places=2)

    def test_assistant_conditions_du_client_sans_celles_de_la_banque(self):
        self.client.property_payment_term_id = self.terme_30
        bank = self._banque(self.projet_a, invoice_product_id=self.heures.id, invoice_hourly_rate=75.0)
        self._fdt(self.projet_a, 2.0, 2)
        wiz = self.env['hour.bank.invoice.wizard'].create({
            'bank_id': bank.id, 'partner_id': self.client.id})
        self.assertEqual(wiz.payment_term_id, self.terme_30)
        move = self.env['account.move'].browse(wiz.action_create_invoice()['res_id'])
        self.assertEqual(move.invoice_payment_term_id, self.terme_30)

    # ------------------------------------------------------------------ paliers

    def test_palier_non_facturees_compte_le_reste_non_couvert(self):
        bank = self._banque(self.projet_a)
        self._fdt(self.projet_a, 4.0, 10)
        self._facture(3.0, 5)
        self._fdt(self.projet_a, 2.0, 2)
        m = bank._compute_threshold_measurements()
        # 1 h de la première feuille de temps (non couverte) + 2 h d'après.
        self.assertAlmostEqual(m['current_unbilled'], 3.0, places=2)
        bank.threshold_budget_hours = 10.0
        m = bank._compute_threshold_measurements()
        self.assertAlmostEqual(m['current_pct'], 30.0, places=2)

    def test_cle_de_periode_lit_les_factures_comptees(self):
        bank_a = self._banque(self.projet_a, name='A')
        self._banque(self.projet_b, name='B')
        move = self._facture(1.0, 3)
        self.assertEqual(bank_a._last_posted_invoice_id(), 0)
        move.hour_bank_id = bank_a
        self.assertEqual(bank_a._last_posted_invoice_id(), move.id)

    # ------------------------------------------------------------------ −0,00

    def test_totaux_et_solde_sans_moins_zero(self):
        bank = self._banque(self.projet_a)
        self._fdt(self.projet_a, 0.1, 3)
        self._fdt(self.projet_a, 0.2, 2)
        self.env['hour.bank.adjustment'].create({
            'hour_bank_id': bank.id, 'hours': 0.3, 'description': 'Rajustement'})
        data = bank._get_report_data()
        # La somme brute retombe sous zéro de 5e-17 : c'est le cas visé.
        self.assertLess(data['balance'], 0.0)
        self.assertEqual(math.copysign(1.0, data['summary_total']), 1.0)
        for total in data['month_totals'].values():
            self.assertEqual(math.copysign(1.0, total), 1.0)
        bank.invalidate_recordset(['current_balance'])
        self.assertEqual(math.copysign(1.0, bank.current_balance), 1.0)
        html = self.env['ir.actions.report']._render_qweb_html(
            'bf_hour_bank.action_report_hour_bank', bank.ids)[0].decode()
        self.assertFalse(re.search(r'-\W?0[.,]00\b', html), "« −0,00 » dans le PDF")

    def test_total_par_projet_du_pdf_sans_moins_zero(self):
        # Deux projets (-0,1 et -0,2) et un rajustement de +0,3 : la somme brute
        # des lignes du résumé retombe sous zéro ; le PDF lit le total arrondi.
        bank = self._banque(self.projet_a + self.projet_b)
        self._fdt(self.projet_a, 0.1, 3)
        self._fdt(self.projet_b, 0.2, 2)
        self.env['hour.bank.adjustment'].create({
            'hour_bank_id': bank.id, 'hours': 0.3, 'description': 'Rajustement'})
        html = self.env['ir.actions.report']._render_qweb_html(
            'bf_hour_bank.action_report_hour_bank', bank.ids)[0].decode()
        self.assertFalse(re.search(r'-\W?0[.,]00\b', html), "« −0,00 » dans le PDF")

    # ------------------------------------------------------------------ vues

    def test_vues_et_regroupement_par_mode(self):
        self._banque(self.projet_a, name='A', invoice_mode='prepaid')
        self._banque(self.projet_b, name='B')
        Bank = self.env['hour.bank.client']
        Bank.get_views([(False, 'list'), (False, 'form'), (False, 'search')])
        groupes = Bank.read_group([('partner_id', '=', self.client.id)], ['invoice_mode'], ['invoice_mode'])
        self.assertEqual({g['invoice_mode']: g['invoice_mode_count'] for g in groupes},
                         {'prepaid': 1, 'postpaid': 1})
        self.env['account.move'].get_views([(False, 'form')])

    # ------------------------------------------------------------------ cas limites

    def _produit(self, nom):
        return self.env['product.product'].create({'name': nom, 'type': 'service'})

    def test_banques_separees_par_produit_lien_posees_seules(self):
        projet = self._produit('Heures projet multi')
        bank_a = self._banque(self.projet_a, name='Soutien')
        bank_b = self._banque(self.projet_b, name='Projet',
                              filter_product_ids=[(6, 0, [projet.id])])
        soutien = self._facture(2.0, 3)
        self.assertEqual(soutien.hour_bank_id, bank_a)
        self.assertFalse(soutien.hour_bank_choice_needed)
        facture_projet = self.env['account.move'].create({
            'move_type': 'out_invoice', 'partner_id': self.contact.id,
            'invoice_date': self.today, 'journal_id': self.journal.id,
            'invoice_line_ids': [(0, 0, {'product_id': projet.id, 'quantity': 3.0, 'price_unit': 75.0})],
        })
        facture_projet.action_post()
        self.assertEqual(facture_projet.hour_bank_id, bank_b)
        self.assertAlmostEqual(self._solde(bank_a), 2.0, places=2)
        self.assertAlmostEqual(self._solde(bank_b), 3.0, places=2)

    def test_avertissement_quand_plusieurs_banques_compteraient(self):
        bank_a = self._banque(self.projet_a, name='A')
        self._banque(self.projet_b, name='B')
        move = self._facture(1.0, 3, poster=False)
        self.assertFalse(move.hour_bank_id)
        self.assertTrue(move.hour_bank_choice_needed)
        move.hour_bank_id = bank_a
        self.assertFalse(move.hour_bank_choice_needed)
        # Changer de ligne ne défait pas un choix fait à la main.
        move.invoice_line_ids[0].quantity = 2.0
        move.invoice_line_ids[0].product_id = self.heures
        self.assertEqual(move.hour_bank_id, bank_a)

    def test_facture_supplementaire_ajoutee_apres_coup(self):
        bank_autre = self._banque(self.projet_b, partner=self.autre_client, name='Autre')
        move = self._facture(2.0, 3, partner=self.autre_client)
        self.assertEqual(move.hour_bank_id, bank_autre)
        bank = self._banque(self.projet_a)
        bank.extra_invoice_ids = [(4, move.id)]
        self.assertEqual(move.hour_bank_id, bank)
        self.assertAlmostEqual(self._solde(bank), 2.0, places=2)
        self.assertAlmostEqual(self._solde(bank_autre), 0.0, places=2)
        # Retirée : elle reprend la règle commune, donc sa propre banque.
        bank.extra_invoice_ids = [(3, move.id)]
        self.assertEqual(move.hour_bank_id, bank_autre)
        self.assertAlmostEqual(self._solde(bank), 0.0, places=2)
        self.assertAlmostEqual(self._solde(bank_autre), 2.0, places=2)

    def test_lien_automatique_suit_le_produit(self):
        # Un lien posé par le calcul se défait quand la banque liée ne compte plus
        # aucune ligne de la facture.
        projet = self._produit('Heures projet lien')
        bank_a = self._banque(self.projet_a, name='Soutien')
        bank_b = self._banque(self.projet_b, name='Projet',
                              filter_product_ids=[(6, 0, [projet.id])])
        move = self._facture(2.0, 3, poster=False)
        self.assertEqual(move.hour_bank_id, bank_a)
        move.invoice_line_ids[0].product_id = projet
        self.assertEqual(move.hour_bank_id, bank_b)
        self.assertFalse(move.hour_bank_choice_needed)
        move.action_post()
        self.assertAlmostEqual(self._solde(bank_b), 2.0, places=2)
        self.assertAlmostEqual(self._solde(bank_a), 0.0, places=2)
        # Une facture Soutien dupliquée puis passée au produit Projet suit aussi.
        copie = self._facture(1.0, 2).copy()
        self.assertEqual(copie.hour_bank_id, bank_a)
        copie.invoice_line_ids[0].product_id = projet
        self.assertEqual(copie.hour_bank_id, bank_b)

    def test_dupliquer_une_banque_garde_ses_factures_supplementaires(self):
        # La copie ne prend pas les factures supplémentaires de l'originale.
        move = self._facture(2.0, 3, partner=self.autre_client)
        bank = self._banque(self.projet_a, extra_invoice_ids=[(6, 0, [move.id])])
        copie = bank.copy({'name': 'Copie'})
        self.assertFalse(copie.extra_invoice_ids)
        self.assertEqual(move.hour_bank_id, bank)
        self.assertAlmostEqual(self._solde(bank), 2.0, places=2)
        self.assertAlmostEqual(self._solde(copie), 0.0, places=2)

    def test_nom_suit_le_client_renomme(self):
        # Un nom resté celui du client suit le client renommé ; un nom choisi reste.
        bank = self._banque(self.projet_a)
        self.client.name = 'Client Multi Renomme'
        self.assertEqual(bank.name, 'Client Multi Renomme')
        self.assertFalse(bank.name_is_custom)
        self.assertEqual(bank.display_label, 'Client Multi Renomme')
        choisie = self._banque(self.projet_b, name='Soutien')
        self.client.name = 'Client Multi Encore'
        self.assertEqual(choisie.name, 'Soutien')
        self.assertTrue(choisie.name_is_custom)
        self.assertEqual(choisie.display_label, 'Client Multi Encore — Soutien')

    def test_banque_archivee_jamais_candidate(self):
        # Une banque archivée n'est jamais candidate, même en active_test=False.
        bank_a = self._banque(self.projet_a, name='A')
        bank_b = self._banque(self.projet_b, name='B')
        bank_b.active = False
        move = self.env['account.move'].with_context(active_test=False).create({
            'move_type': 'out_invoice', 'partner_id': self.contact.id,
            'invoice_date': self.today, 'journal_id': self.journal.id,
            'invoice_line_ids': [(0, 0, {
                'product_id': self.heures.id, 'quantity': 1.0, 'price_unit': 75.0})],
        })
        self.assertEqual(move.hour_bank_id, bank_a)

    def test_banque_archivee_ne_garde_pas_ses_factures_supplementaires(self):
        # Recalculée en active_test=False, une facture supplémentaire d'une banque
        # archivée ne lui revient pas.
        move = self._facture(2.0, 3, partner=self.autre_client)
        bank = self._banque(self.projet_a, extra_invoice_ids=[(6, 0, [move.id])])
        self.assertEqual(move.hour_bank_id, bank)
        bank.active = False
        move.hour_bank_id = False
        move.with_context(active_test=False)._compute_hour_bank_id()
        self.assertFalse(move.hour_bank_id)

    def test_lien_a_la_main_defait_si_la_societe_n_est_plus_comptee(self):
        # Un lien posé à la main sur une banque qui ne compte pas la société de
        # la facture se défait au recalcul ; la banque qui la compte le reprend.
        bank_a = self._banque(self.projet_a, name='A', company_filter_mode='exclude',
                              filter_company_ids=[(6, 0, [self.env.company.id])])
        bank_b = self._banque(self.projet_b, name='B')
        move = self._facture(2.0, 3, poster=False)
        self.assertEqual(move.hour_bank_id, bank_b)
        move.hour_bank_id = bank_a
        move._compute_hour_bank_id()
        self.assertEqual(move.hour_bank_id, bank_b)

    def test_fiche_neuve_sans_client_sans_libelle_compose(self):
        # « Nouveau » n'est pas un nom choisi : pas de « — Nouveau » au libellé.
        neuve = self.env['hour.bank.client'].new({})
        self.assertFalse(neuve.name_is_custom)
        self.assertNotIn('—', neuve.display_label or '')

    def test_note_de_credit_saisie_a_la_main_herite_du_lien(self):
        bank_a = self._banque(self.projet_a, name='A')
        move = self._facture(5.0, 3)
        self._banque(self.projet_b, name='B')
        refund = self.env['account.move'].create({
            'move_type': 'out_refund', 'partner_id': self.contact.id,
            'invoice_date': self.today, 'journal_id': self.journal.id,
            'reversed_entry_id': move.id,
            'invoice_line_ids': [(0, 0, {'product_id': self.heures.id, 'quantity': 2.0, 'price_unit': 75.0})],
        })
        self.assertEqual(refund.hour_bank_id, bank_a)
        refund.action_post()
        self.assertAlmostEqual(self._solde(bank_a), 3.0, places=2)

    def test_nom_sur_une_fiche_neuve(self):
        f = Form(self.env['hour.bank.client'])
        f.partner_id = self.client
        self.assertEqual(f.name, 'Client Multi Co')
        f.partner_id = self.autre_client
        self.assertEqual(f.name, 'Autre Client Multi')
        f.name = 'Banque choisie'
        f.partner_id = self.client
        self.assertEqual(f.name, 'Banque choisie')
        bank = f.save()
        self.assertTrue(bank.name_is_custom)
        # Vidé : il reprend le nom du client et le suit de nouveau.
        bank.name = False
        self.assertEqual(bank.name, 'Client Multi Co')
        self.assertFalse(bank.name_is_custom)
        bank.partner_id = self.autre_client
        self.assertEqual(bank.name, 'Autre Client Multi')

    def test_libelle_client_et_nom_au_rapport_et_aux_fichiers(self):
        seule = self._banque(self.projet_a)
        self.assertEqual(seule.display_label, 'Client Multi Co')
        nommee = self._banque(self.projet_b, name='Banque soutien')
        self.assertEqual(nommee.display_label, 'Client Multi Co — Banque soutien')
        self.assertIn('Client_Multi_Co_—_Banque_soutien', nommee._bf_file_stem('2026-12-24'))
        html = self.env['ir.actions.report']._render_qweb_html(
            'bf_hour_bank.action_report_hour_bank', nommee.ids)[0].decode()
        self.assertIn('Client Multi Co — Banque soutien', html)

    def test_comptable_sans_droit_projet(self):
        bank = self._banque(self.projet_a)
        comptable = self.env['res.users'].create({
            'name': 'Comptable seul', 'login': 'comptable.banques@essai.local',
            'groups_id': [(6, 0, [self.env.ref('base.group_user').id,
                                  self.env.ref('account.group_account_invoice').id])],
        })
        self.assertFalse(comptable.has_group('project.group_project_user'))
        Move = self.env['account.move'].with_user(comptable)
        move = Move.create({
            'move_type': 'out_invoice', 'partner_id': self.contact.id,
            'invoice_date': self.today, 'journal_id': self.journal.id,
            'invoice_line_ids': [(0, 0, {'product_id': self.heures.id, 'quantity': 1.0, 'price_unit': 75.0})],
        })
        move.action_post()
        self.assertEqual(move.hour_bank_id, bank)
        self.assertEqual(move.read(['hour_bank_id'])[0]['hour_bank_id'][1], bank.name)
        Move.get_views([(False, 'form')])
