from datetime import date

from odoo import Command
from odoo.exceptions import AccessError, UserError, ValidationError
from odoo.tests import tagged
from odoo.tools import mute_logger

from odoo.addons.account.tests.common import AccountTestInvoicingCommon
from odoo.addons.bf_sales_tax_return.models.tax_return import _previous_quarter


@tagged("post_install", "-at_install")
class TestTaxReturn(AccountTestInvoicingCommon):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.company = cls.env.company
        Tax = cls.env["account.tax"]

        def tax(name, amount, use):
            account = cls.company_data[
                "default_account_tax_sale" if use == "sale" else "default_account_tax_purchase"][:1]
            new = Tax.create({
                "name": name, "amount": amount, "amount_type": "percent",
                "type_tax_use": use, "company_id": cls.company.id,
            })
            (new.invoice_repartition_line_ids | new.refund_repartition_line_ids).filtered(
                lambda r: r.repartition_type == "tax").account_id = account
            return new

        cls.gst_sale = tax("T GST sale", 5.0, "sale")
        cls.qst_sale = tax("T QST sale", 9.975, "sale")
        cls.gst_purchase = tax("T GST purchase", 5.0, "purchase")
        cls.qst_purchase = tax("T QST purchase", 9.975, "purchase")
        cls.exempt = tax("T exempt sale", 0.0, "sale")
        # Like Blue Fox's "14.975% TPS+TVQ": invoices bear the group, the tax
        # entries land on its children.
        cls.group_sale = Tax.create({
            "name": "T GST+QST sale", "amount_type": "group", "type_tax_use": "sale",
            "company_id": cls.company.id,
            "children_tax_ids": [Command.set((cls.gst_sale | cls.qst_sale).ids)],
        })
        cls.group_purchase = Tax.create({
            "name": "T GST+QST purchase", "amount_type": "group", "type_tax_use": "purchase",
            "company_id": cls.company.id,
            "children_tax_ids": [Command.set((cls.gst_purchase | cls.qst_purchase).ids)],
        })
        cls.company.write({
            "tax_return_gst_sale_tax_ids": [Command.set(cls.gst_sale.ids)],
            "tax_return_qst_sale_tax_ids": [Command.set(cls.qst_sale.ids)],
            "tax_return_gst_purchase_tax_ids": [Command.set(cls.gst_purchase.ids)],
            "tax_return_qst_purchase_tax_ids": [Command.set(cls.qst_purchase.ids)],
        })

        no_tax = Tax
        cls.inv_taxed = cls._move("out_invoice", "2026-07-10", [(1000.0, cls.group_sale)])
        cls.inv_untaxed = cls._move("out_invoice", "2026-08-05", [(100.0, no_tax)])
        cls.inv_gst_only = cls._move("out_invoice", "2026-09-10", [(60.0, cls.gst_sale)])
        cls.refund = cls._move("out_refund", "2026-09-01", [(200.0, cls.group_sale)])
        cls.bill_taxed = cls._move("in_invoice", "2026-07-15", [(400.0, cls.group_purchase)])
        cls.bill_untaxed = cls._move("in_invoice", "2026-08-15", [(50.0, no_tax)])
        cls.inv_october = cls._move("out_invoice", "2026-10-02", [(300.0, cls.group_sale)])
        cls.inv_draft = cls._move("out_invoice", "2026-09-20", [(80.0, cls.group_sale)], post=False)
        cls.inv_zero_line = cls._move(
            "out_invoice", "2026-08-20", [(500.0, cls.group_sale), (0.0, no_tax)])

    @classmethod
    def _move(cls, move_type, day, lines, post=True, company=None):
        move = cls.env["account.move"].with_company(company or cls.company).create({
            "move_type": move_type,
            "partner_id": cls.partner_a.id,
            "invoice_date": day,
            "date": day,
            "invoice_line_ids": [
                Command.create({
                    "name": "Line", "quantity": 1, "price_unit": amount,
                    "tax_ids": [Command.set(taxes.ids)],
                })
                for amount, taxes in lines
            ],
        })
        if post:
            move.action_post()
        return move

    def _return(self, **vals):
        return self.env["bf.tax.return"].create({
            "date_from": "2026-07-01", "date_to": "2026-09-30", **vals})

    # ------------------------------------------------------------------
    def test_amounts_from_tax_entries(self):
        ret = self._return()
        ret.action_compute()
        self.assertEqual(ret.state, "computed")
        # 1000 + 100 + 60 + 500 - 200; October and the draft stay out.
        self.assertAlmostEqual(ret.supplies_taxable, 1460.0)
        self.assertAlmostEqual(ret.supplies_exempt, 0.0)
        self.assertAlmostEqual(ret.supplies_total, 1460.0)
        self.assertAlmostEqual(ret.gst_collected, 50.0 + 3.0 + 25.0 - 10.0)
        self.assertAlmostEqual(ret.qst_collected, 99.75 + 49.88 - 19.95)
        self.assertAlmostEqual(ret.itc, 20.0)
        self.assertAlmostEqual(ret.itr, 39.90)
        self.assertAlmostEqual(ret.purchases_untaxed, 450.0)
        self.assertAlmostEqual(ret.gst_net, 68.0 - 20.0)
        self.assertAlmostEqual(ret.qst_net, 129.68 - 39.90)
        self.assertAlmostEqual(ret.amount_due, 48.0 + 89.78)

    def test_tax_account_balance_is_not_read(self):
        """A payment of the previous return, reconciled in the period, debits
        the tax accounts: it must not move the return."""
        ret = self._return()
        ret.action_compute()
        before = ret.gst_collected
        gst_account = self.company_data["default_account_tax_sale"][:1]
        entry = self.env["account.move"].create({
            "move_type": "entry", "date": "2026-07-25",
            "line_ids": [
                Command.create({"account_id": gst_account.id, "debit": 777.0, "credit": 0.0}),
                Command.create({
                    "account_id": self.company_data["default_account_assets"].id,
                    "debit": 0.0, "credit": 777.0}),
            ],
        })
        entry.action_post()
        ret.action_compute()
        self.assertAlmostEqual(ret.gst_collected, before)

    def test_adjustments(self):
        ret = self._return()
        ret.action_compute()
        ret.write({"gst_adjust": 4.10, "itc_adjust": 1.0, "qst_adjust": 8.19, "itr_adjust": 2.0})
        self.assertAlmostEqual(ret.gst_total, 68.0 + 4.10)
        self.assertAlmostEqual(ret.itc_total, 21.0)
        self.assertAlmostEqual(ret.qst_total, 129.68 + 8.19)
        self.assertAlmostEqual(ret.itr_total, 41.90)
        self.assertAlmostEqual(ret.amount_due, (72.10 - 21.0) + (137.87 - 41.90))

    def test_exempt_supplies_go_to_line_91(self):
        self._move("out_invoice", "2026-09-25", [(250.0, self.exempt)])
        self.company.tax_return_exempt_tax_ids = self.exempt
        ret = self._return()
        ret.action_compute()
        self.assertAlmostEqual(ret.supplies_exempt, 250.0)
        self.assertAlmostEqual(ret.supplies_taxable, 1460.0)
        self.assertAlmostEqual(ret.supplies_total, 1710.0)
        self.assertNotIn(
            "sale_no_tax",
            ret.check_ids.filtered(lambda c: c.amount == 250.0).mapped("kind"))

    def test_checks(self):
        ret = self._return()
        ret.action_compute()
        by_move = {(c.move_id, c.kind): c for c in ret.check_ids}
        self.assertIn((self.inv_untaxed, "sale_no_tax"), by_move)
        self.assertIn((self.inv_gst_only, "sale_no_qst"), by_move)
        self.assertIn((self.bill_untaxed, "purchase_no_gst"), by_move)
        self.assertIn((self.inv_draft, "draft"), by_move)
        self.assertAlmostEqual(by_move[(self.inv_untaxed, "sale_no_tax")].amount, 100.0)
        self.assertAlmostEqual(by_move[(self.bill_untaxed, "purchase_no_gst")].amount, 50.0)
        self.assertAlmostEqual(by_move[(self.inv_draft, "draft")].amount, 80.0)
        # The $0.00 line and the taxed invoices raise nothing.
        flagged = ret.check_ids.mapped("move_id")
        self.assertNotIn(self.inv_zero_line, flagged)
        self.assertNotIn(self.inv_taxed, flagged)
        self.assertNotIn(self.inv_october, flagged)
        self.assertEqual(len(ret.check_ids), 4)
        # A draft without an invoice date, only an accounting date in the period.
        undated = self.env["account.move"].create({
            "move_type": "out_invoice", "partner_id": self.partner_a.id, "date": "2026-09-30",
            "invoice_line_ids": [Command.create({"name": "Line", "price_unit": 26.16})],
        })
        self.assertFalse(undated.invoice_date)
        ret.action_compute()
        self.assertIn(undated, ret.check_ids.filtered(lambda c: c.kind == "draft").move_id)
        undated.unlink()
        # Computing again replaces the checks.
        ret.action_compute()
        self.assertEqual(len(ret.check_ids), 4)

    def test_hst_without_entries_keeps_the_ratio(self):
        hst = self.env["account.tax"].create({
            "name": "T HST 13 sale", "amount": 13.0, "amount_type": "percent",
            "type_tax_use": "sale", "company_id": self.company.id})
        self.company.tax_return_gst_sale_tax_ids |= hst
        ret = self._return()
        ret.action_compute()
        self.assertAlmostEqual(ret.gst_rate, 5.0)
        self.assertTrue(ret.ratio_alert)

    def test_archived_tax_still_counts(self):
        ret = self._return()
        ret.action_compute()
        before = ret.gst_collected
        self.gst_sale.active = False
        ret.action_compute()
        self.assertAlmostEqual(ret.gst_collected, before)

    def test_draft_purchase_receipt_is_positive(self):
        receipt = self._move("in_receipt", "2026-09-05", [(30.0, self.group_purchase)], post=False)
        ret = self._return()
        ret.action_compute()
        check = ret.check_ids.filtered(lambda c: c.move_id == receipt)
        self.assertAlmostEqual(check.amount, 30.0)

    def test_reset_and_compute_again(self):
        ret = self._return()
        ret.action_compute()
        ret.action_mark_filed()
        count = len(ret.check_ids)
        ret.action_reset_draft()
        ret.action_compute()
        self.assertEqual(ret.state, "computed")
        self.assertEqual(len(ret.check_ids), count)

    def test_ratios(self):
        ret = self._return()
        ret.action_compute()
        self.assertAlmostEqual(ret.gst_rate, 5.0)
        self.assertAlmostEqual(ret.qst_rate, 9.975)
        self.assertAlmostEqual(ret.gst_ratio, 100.0 * 68.0 / 1460.0, places=3)
        # 160 of untaxed sales out of 1460: the gap shows.
        self.assertTrue(ret.ratio_alert)

        clean = self._return(date_from="2026-07-01", date_to="2026-07-31")
        clean.action_compute()
        self.assertAlmostEqual(clean.gst_ratio, 5.0, places=3)
        self.assertFalse(clean.ratio_alert)

    def test_filed_is_frozen(self):
        ret = self._return()
        ret.action_compute()
        ret.action_mark_filed()
        self.assertEqual(ret.state, "filed")
        self.assertEqual(ret.filed_date, date.today())
        with self.assertRaises(UserError):
            ret.action_compute()
        with self.assertRaises(UserError):
            ret.gst_adjust = 1.0
        with self.assertRaises(UserError):
            ret.date_to = "2026-09-29"
        with self.assertRaises(UserError):
            ret.unlink()
        ret.action_reset_draft()
        ret.gst_adjust = 1.0
        self.assertAlmostEqual(ret.gst_total, 69.0)

    def test_states(self):
        ret = self._return()
        with self.assertRaises(UserError):
            ret.action_mark_filed()
        with self.assertRaises(UserError):
            ret.action_mark_reviewed()
        ret.action_compute()
        ret.action_mark_reviewed()
        self.assertEqual(ret.state, "reviewed")
        ret.action_compute()
        self.assertEqual(ret.state, "computed", "computing again voids the review")

    def test_period_and_due_date(self):
        self.assertEqual(_previous_quarter(date(2026, 10, 21)), (date(2026, 7, 1), date(2026, 9, 30)))
        self.assertEqual(_previous_quarter(date(2026, 1, 5)), (date(2025, 10, 1), date(2025, 12, 31)))
        self.assertEqual(_previous_quarter(date(2026, 4, 1)), (date(2026, 1, 1), date(2026, 3, 31)))
        ret = self._return()
        self.assertEqual(ret.date_due, date(2026, 10, 31))
        self.assertEqual(ret.name, "2026-07-01 – 2026-09-30")
        q4 = self._return(date_from="2026-10-01", date_to="2026-12-31")
        self.assertEqual(q4.date_due, date(2027, 1, 31))
        q1 = self._return(date_from="2027-01-01", date_to="2027-03-31")
        self.assertEqual(q1.date_due, date(2027, 4, 30))

    def test_constraints(self):
        self._return()
        with self.assertRaises(Exception), mute_logger("odoo.sql_db"), self.cr.savepoint():
            self._return()
        with self.assertRaises(ValidationError):
            self._return(date_from="2026-12-01", date_to="2026-11-01")
        with self.assertRaises(ValidationError):
            self.company.tax_return_gst_sale_tax_ids = self.group_sale

    def test_no_taxes_set(self):
        self.company.write({
            "tax_return_gst_sale_tax_ids": [Command.clear()],
            "tax_return_qst_sale_tax_ids": [Command.clear()],
        })
        with self.assertRaises(UserError):
            self._return().action_compute()

    def test_suggestions(self):
        found = self.company._tax_return_suggestions()
        self.assertIn(self.gst_sale, found["tax_return_gst_sale_tax_ids"])
        self.assertIn(self.qst_sale, found["tax_return_qst_sale_tax_ids"])
        self.assertIn(self.gst_purchase, found["tax_return_gst_purchase_tax_ids"])
        self.assertIn(self.qst_purchase, found["tax_return_qst_purchase_tax_ids"])
        self.assertNotIn(self.group_sale, found["tax_return_gst_sale_tax_ids"])
        hst = self.env["account.tax"].create({
            "name": "T HST 13", "amount": 13.0, "amount_type": "percent",
            "type_tax_use": "purchase", "company_id": self.company.id})
        self.assertIn(hst, self.company._tax_return_suggestions()["tax_return_gst_purchase_tax_ids"])

    def _user(self, login, *groups):
        return self.env["res.users"].create({
            "name": login, "login": login,
            "company_id": self.company.id, "company_ids": [Command.set(self.company.ids)],
            "groups_id": [Command.set([self.env.ref(g).id for g in ("base.group_user",) + groups])],
        })

    def test_readonly_user_cannot_write(self):
        ret = self._return()
        ret.action_compute()
        user = self._user("bf_tax_return_ro", "account.group_account_readonly")
        self.env.invalidate_all()
        self.assertEqual(ret.with_user(user).read(["amount_due"])[0]["amount_due"], ret.amount_due)
        with self.assertRaises(AccessError):
            ret.with_user(user).action_compute()
        with self.assertRaises(AccessError):
            ret.with_user(user).write({"gst_adjust": 1.0})

    def test_plain_user_cannot_read(self):
        ret = self._return()
        user = self._user("bf_tax_return_plain")
        self.env.invalidate_all()
        with self.assertRaises(AccessError):
            ret.with_user(user).read(["amount_due"])
        with self.assertRaises(AccessError):
            ret.with_user(user).action_compute()

    def test_other_company_stays_out(self):
        other = self.setup_other_company()["company"]
        self._move("out_invoice", "2026-08-01", [(999.0, self.env["account.tax"])], company=other)
        # The user works with both companies open, as in the company switcher.
        self.env.user.company_ids |= other
        ret = self._return().with_context(allowed_company_ids=[self.company.id, other.id])
        ret.action_compute()
        self.assertAlmostEqual(ret.supplies_taxable, 1460.0)
        self.assertFalse(ret.check_ids.filtered(lambda c: c.move_id.company_id == other))

    def test_receipts_and_vendor_refunds(self):
        self._move("out_receipt", "2026-08-02", [(40.0, self.group_sale)])
        self._move("in_refund", "2026-08-03", [(100.0, self.group_purchase)])
        ret = self._return()
        ret.action_compute()
        self.assertAlmostEqual(ret.supplies_taxable, 1500.0)
        self.assertAlmostEqual(ret.gst_collected, 68.0 + 2.0)
        self.assertAlmostEqual(ret.qst_collected, 129.68 + 3.99)
        self.assertAlmostEqual(ret.itc, 20.0 - 5.0)
        self.assertAlmostEqual(ret.itr, 39.90 - 9.98)
        self.assertAlmostEqual(ret.purchases_untaxed, 350.0)

    def test_non_recoverable_part_is_left_out(self):
        """A "meals 50%" GST: half to the tax account, half without one."""
        account = self.company_data["default_account_tax_purchase"][:1]

        def lines():
            return [
                Command.create({"repartition_type": "base"}),
                Command.create({"repartition_type": "tax", "factor_percent": 50.0,
                                "account_id": account.id}),
                Command.create({"repartition_type": "tax", "factor_percent": 50.0}),
            ]
        meals = self.env["account.tax"].create({
            "name": "T GST meals", "amount": 5.0, "amount_type": "percent",
            "type_tax_use": "purchase", "company_id": self.company.id,
            "invoice_repartition_line_ids": lines(), "refund_repartition_line_ids": lines(),
        })
        self.company.tax_return_gst_purchase_tax_ids |= meals
        self._move("in_invoice", "2026-08-04", [(200.0, meals)])
        ret = self._return()
        ret.action_compute()
        self.assertAlmostEqual(ret.itc, 20.0 + 5.0)

    def test_filed_period_changed_since(self):
        q3 = self._return()
        q3.action_compute()
        q3.action_mark_filed()
        # A bill forgotten in Q3, posted after Q3 was filed.
        self._move("in_invoice", "2026-09-20", [(100.0, self.group_purchase)])
        q4 = self._return(date_from="2026-10-01", date_to="2026-12-31")
        q4.action_compute()
        changed = q4.check_ids.filtered(lambda c: c.kind == "filed_changed")
        self.assertEqual(len(changed), 1)
        self.assertEqual(changed.source_return_id, q3)
        self.assertAlmostEqual(changed.amount, -(5.0 + 9.98))
        self.assertIn("106 +5.00", changed.note)
        self.assertIn("206 +9.98", changed.note)
        # Q3 itself did not move.
        self.assertAlmostEqual(q3.itc, 20.0)
        self.assertAlmostEqual(changed.gap_itc, 5.0)
        self.assertAlmostEqual(changed.gap_itr, 9.98)

        # Q4 carries the gap to line 107/207 and is filed: Q1 2027 does not
        # show it again (it would be claimed twice).
        q4.write({"itc_adjust": 5.0, "itr_adjust": 9.98})
        q4.action_mark_filed()
        q1 = self._return(date_from="2027-01-01", date_to="2027-03-31")
        q1.action_compute()
        self.assertFalse(q1.check_ids.filtered(lambda c: c.kind == "filed_changed"))

        # A second late bill in Q3 shows, alone.
        self._move("in_invoice", "2026-09-21", [(40.0, self.group_purchase)])
        q1.action_compute()
        again = q1.check_ids.filtered(lambda c: c.kind == "filed_changed")
        self.assertEqual(len(again), 1)
        self.assertAlmostEqual(again.gap_itc, 2.0)

        # While Q4 is not filed, its check does not count as carried.
        q4.action_reset_draft()
        q1.action_compute()
        self.assertAlmostEqual(
            q1.check_ids.filtered(lambda c: c.kind == "filed_changed").gap_itc, 7.0)

    def test_filed_checks_are_frozen(self):
        ret = self._return()
        ret.action_compute()
        ret.action_mark_filed()
        check = ret.check_ids[:1]
        with self.assertRaises(UserError):
            check.amount = 0.0
        with self.assertRaises(UserError):
            check.unlink()
        with self.assertRaises(UserError):
            self.env["bf.tax.return.check"].create({"return_id": ret.id, "kind": "draft"})
        # Deleting a draft keeps its check on the filed return, by name.
        draft_check = ret.check_ids.filtered(lambda c: c.kind == "draft")
        name = draft_check.move_name
        self.inv_draft.unlink()
        self.env.invalidate_all()
        self.assertEqual(draft_check.move_name, name)
        self.assertFalse(draft_check.move_id)

    def test_numbers_are_copied(self):
        self.company.write({"tax_return_gst_number": "123 RT0001", "tax_return_qst_number": "456 TQ0001"})
        ret = self._return()
        ret.action_compute()
        ret.action_mark_filed()
        self.company.tax_return_gst_number = "999 RT0001"
        self.assertEqual(ret.gst_number, "123 RT0001")
        self.assertEqual(ret.qst_number, "456 TQ0001")
