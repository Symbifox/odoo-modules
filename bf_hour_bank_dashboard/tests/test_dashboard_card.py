from datetime import timedelta
from unittest.mock import patch

from odoo import fields
from odoo.exceptions import AccessError
from odoo.tests import TransactionCase, tagged


@tagged('post_install', '-at_install', 'bf_hour_bank_dashboard')
class TestHourBankDashboardCard(TransactionCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.company = cls.env.company
        cls.Dashboard = cls.env['bf.dashboard']

    def _bank(self, name, mode='balance_floor', line_value=5.2, line_active=True,
              company=None):
        partner = self.env['res.partner'].create({'name': name})
        bank = self.env['hour.bank.client'].create({
            'partner_id': partner.id,
            'company_id': (company or self.company).id,
            'threshold_mode': mode,
        })
        if line_value is not None and mode != 'disabled':
            self.env['hour.bank.threshold.line'].create({
                'bank_id': bank.id,
                'value': line_value,
                'active': line_active,
            })
        return bank

    def _event(self, bank, days_ago=0):
        return self.env['hour.bank.threshold.event'].create({
            'bank_id': bank.id,
            'mode_snapshot': 'balance_floor',
            'value_snapshot': 5.2,
            'measured_value': -6.78,
            'fired_date': fields.Datetime.now() - timedelta(days=days_ago),
        })

    def test_summary_shape(self):
        summary = self.Dashboard._get_hour_bank_summary()
        self.assertEqual(
            set(summary),
            {'alerts_30', 'last_alert', 'banks_total', 'banks_monitored', 'banks_unset'},
        )

    def test_watched_and_unwatched_are_counted_apart(self):
        self._bank('Watched Co')
        self._bank('Unwatched Co', mode='disabled', line_value=None)
        summary = self.Dashboard._get_hour_bank_summary()
        self.assertEqual(summary['banks_total'], 2)
        self.assertEqual(summary['banks_monitored'], 1)
        self.assertEqual(summary['banks_unset'], 1)

    def test_mode_without_active_line_counts_as_unwatched(self):
        """A mode with no active line never fires, so it is not watched."""
        self._bank('Half Set Co', line_active=False)
        summary = self.Dashboard._get_hour_bank_summary()
        self.assertEqual(summary['banks_monitored'], 0)
        self.assertEqual(summary['banks_unset'], 1)

    def test_alerts_window_is_thirty_days(self):
        bank = self._bank('Alerted Co')
        self._event(bank, days_ago=2)
        self._event(bank, days_ago=40)
        summary = self.Dashboard._get_hour_bank_summary()
        self.assertEqual(summary['alerts_30'], 1)

    def test_last_alert_ignores_the_window(self):
        """The 30-day counter can read 0 while a last alert still exists."""
        bank = self._bank('Alerted Co')
        self._event(bank, days_ago=40)
        summary = self.Dashboard._get_hour_bank_summary()
        self.assertEqual(summary['alerts_30'], 0)
        self.assertTrue(summary['last_alert'])

    def test_no_alert_ever_reads_false(self):
        self._bank('Watched Co')
        self.assertFalse(self.Dashboard._get_hour_bank_summary()['last_alert'])

    def test_other_company_is_excluded(self):
        other = self.env['res.company'].create({'name': 'Other Co Inc.'})
        bank = self._bank('Foreign Co', mode='disabled', line_value=None, company=other)
        self._event(bank)
        summary = self.Dashboard._get_hour_bank_summary()
        self.assertEqual(summary['banks_total'], 0)
        self.assertEqual(summary['alerts_30'], 0)

    def test_dashboard_payload_carries_the_key(self):
        data = self.Dashboard.get_dashboard_data()
        self.assertIn('hour_bank', data)
        self.assertIsNotNone(data['hour_bank'])
        self.assertNotIn('hour_bank', data['failed'],
                         "une section qui a répondu ne doit pas être dite en panne")

    def test_broken_collector_is_named_in_failed_not_silent(self):
        """Absent et cassé ne se ressemblent pas — c'est le contrat du socle.

        Et le point de reprise doit tenir : une exception levée dans une requête
        laisse la transaction avortée, donc sans savepoint la requête suivante
        échouerait aussi. On en fait la preuve en lisant la base APRÈS.
        """
        def boom(self):
            self.env.cr.execute("SELECT 1 FROM table_qui_nexiste_pas")

        with patch.object(type(self.Dashboard), '_get_hour_bank_summary', boom):
            data = self.Dashboard.get_dashboard_data()
        self.assertIsNone(data['hour_bank'])
        self.assertTrue(data['failed'].get('hour_bank'))
        # La transaction est utilisable : le savepoint a bien rattrapé le coup.
        self.assertTrue(self.env['res.partner'].search_count([]) >= 0)

    def test_unset_action_targets_the_unwatched_banks(self):
        watched = self._bank('Watched Co')
        unwatched = self._bank('Unwatched Co', mode='disabled', line_value=None)
        action = self.Dashboard.action_open_hour_banks_unset()
        self.assertEqual(action['res_model'], 'hour.bank.client')
        ids = action['domain'][0][2]
        self.assertIn(unwatched.id, ids)
        self.assertNotIn(watched.id, ids)

    def test_alerts_action_targets_the_events(self):
        action = self.Dashboard.action_open_hour_bank_alerts()
        self.assertEqual(action['res_model'], 'hour.bank.threshold.event')


@tagged('post_install', '-at_install', 'bf_hour_bank_dashboard')
class TestHourBankCardAccess(TransactionCase):
    """The card reads with the reader's rights (18.0.1.1.0).

    Up to 18.0.1.0.5 it read in sudo with no guard: any internal user saw how
    many banks exist, how many are unwatched and when the last alert fired.
    Every refusal below is tested on a database that HAS a bank and an alert,
    so that "no card" cannot pass for "nothing to show".
    """

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        partner = cls.env['res.partner'].create({'name': 'Essai Co'})
        cls.bank = cls.env['hour.bank.client'].create({
            'partner_id': partner.id,
            'company_id': cls.env.company.id,
            'threshold_mode': 'disabled',
        })
        cls.env['hour.bank.threshold.event'].create({
            'bank_id': cls.bank.id,
            'mode_snapshot': 'balance_floor',
            'value_snapshot': 5.2,
            'measured_value': -6.78,
            'fired_date': fields.Datetime.now(),
        })

    def _user(self, login, *groups):
        return self.env['res.users'].create({
            'name': login,
            'login': login,
            'company_id': self.env.company.id,
            'company_ids': [(6, 0, [self.env.company.id])],
            'groups_id': [(6, 0, [self.env.ref(g).id for g in ('base.group_user',) + groups])],
        })

    def test_plain_employee_gets_no_card(self):
        user = self._user('essai.employe')
        data = self.env['bf.dashboard'].with_user(user).get_dashboard_data()
        self.assertNotIn('hour_bank', data)
        self.assertNotIn('hour_bank', data.get('failed', {}),
                         "not for this reader is not a breakdown")

    def test_plain_employee_cannot_open_the_lists(self):
        user = self._user('essai.employe.listes')
        Dashboard = self.env['bf.dashboard'].with_user(user)
        with self.assertRaises(AccessError):
            Dashboard.action_open_hour_banks_unset()
        with self.assertRaises(AccessError):
            Dashboard.action_open_hour_bank_alerts()

    def test_billing_without_project_gets_no_card(self):
        """Billing reads the banks but not the alerts: the card needs both."""
        user = self._user('essai.facturation', 'account.group_account_invoice')
        data = self.env['bf.dashboard'].with_user(user).get_dashboard_data()
        self.assertNotIn('hour_bank', data)

    def test_project_user_gets_the_counts(self):
        user = self._user('essai.projet', 'project.group_project_user')
        Dashboard = self.env['bf.dashboard'].with_user(user)
        data = Dashboard.get_dashboard_data()
        self.assertTrue(data.get('hour_bank'))
        self.assertGreaterEqual(data['hour_bank']['banks_unset'], 1)
        self.assertGreaterEqual(data['hour_bank']['alerts_30'], 1)
        ids = Dashboard.action_open_hour_banks_unset()['domain'][0][2]
        self.assertIn(self.bank.id, ids)

    def test_portal_user_gets_no_card(self):
        """Portal reads the banks (rule: its own partner) but neither the
        threshold lines nor the alerts: the card needs all three."""
        user = self.env['res.users'].create({
            'name': 'essai.portail', 'login': 'essai.portail',
            'groups_id': [(6, 0, [self.env.ref('base.group_portal').id])],
        })
        Dashboard = self.env['bf.dashboard'].with_user(user)
        self.assertNotIn('hour_bank', Dashboard.get_dashboard_data())
        with self.assertRaises(AccessError):
            Dashboard.action_open_hour_banks_unset()

    def test_every_model_read_is_guarded(self):
        """Dropping a model from the guard must not go unnoticed: a reader
        who may read the banks and the alerts but not the threshold lines
        still gets no card."""
        user = self._user('essai.sans.lignes', 'project.group_project_user')
        Dashboard = self.env['bf.dashboard'].with_user(user)
        real = type(self.env['hour.bank.threshold.line']).has_access

        def has_access(model, operation):
            if model._name == 'hour.bank.threshold.line':
                return False
            return real(model, operation)

        with patch.object(type(self.env['hour.bank.threshold.line']), 'has_access', has_access):
            self.assertFalse(Dashboard._hour_bank_readable())
