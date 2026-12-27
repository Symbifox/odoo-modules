"""Sales tax return (GST/QST): one record per period, lines of the RQ return.

The amounts come from the tax entries (`tax_line_id`) of the posted moves of
the period, never from the balance of the tax accounts: the payment of the
previous return is reconciled in the period and debits those accounts
(on one real quarter, the balance gave about a third of the GST actually owed).

The amounts are a snapshot: written by "Compute", then frozen once the
return is filed. A late invoice posted in a filed period does not move them:
the next return recomputes every filed period and flags the gap (to carry to
lines 104/107/204/207).

Only the recoverable part of a tax counts (`use_in_tax_closing`), and a cash
basis tax counts once it is exigible, as in Odoo's own tax report.
"""
from datetime import date, timedelta

from dateutil.relativedelta import relativedelta

from odoo import Command, _, api, fields, models
from odoo.exceptions import UserError, ValidationError

SALE_TYPES = ("out_invoice", "out_refund", "out_receipt")
PURCHASE_TYPES = ("in_invoice", "in_refund", "in_receipt")

# Above this gap (in percentage points) between the effective rate and the
# tax rate, the ratio is flagged. The ratio only DETECTS a gap: it comes back
# to the exact rate as soon as the untaxed base is taxed, whatever the reason
# the tax was missing. The checks, line by line, say where to look.
RATIO_TOLERANCE = 0.1

# Snapshot fields: written by "Compute", frozen once the return is filed.
COMPUTED_FIELDS = (
    "supplies_taxable", "supplies_exempt", "gst_collected", "itc",
    "qst_collected", "itr", "purchases_untaxed",
    "gst_ratio", "qst_ratio", "gst_rate", "qst_rate", "computed_at",
    "gst_number", "qst_number",
)
FROZEN_FIELDS = set(COMPUTED_FIELDS) | {
    "company_id", "date_from", "date_to",
    "gst_adjust", "itc_adjust", "qst_adjust", "itr_adjust", "check_ids",
}

CHECK_KINDS = [
    ("draft", "Draft in the period"),
    ("sale_no_tax", "Sale without GST/HST or QST"),
    ("sale_no_gst", "Sale without GST/HST"),
    ("sale_no_qst", "Sale without QST"),
    ("purchase_no_gst", "Purchase without GST/HST (ITC)"),
    ("purchase_no_qst", "Purchase without QST (ITR)"),
    ("filed_changed", "Filed period changed since"),
]

# Lines compared when a filed period is recomputed.
FILED_LINES = (("gst_collected", "103"), ("itc", "106"), ("qst_collected", "203"), ("itr", "206"))


def _previous_quarter(today):
    """(first day, last day) of the last quarter ended before `today`."""
    this_start = date(today.year, 3 * ((today.month - 1) // 3) + 1, 1)
    end = this_start - timedelta(days=1)
    return date(end.year, 3 * ((end.month - 1) // 3) + 1, 1), end


def _leaf_taxes(taxes):
    """The taxes themselves, a group replaced by its children."""
    return taxes.filtered(lambda t: t.amount_type != "group") | taxes.children_tax_ids


def _single_rate(taxes):
    """The rate shared by every tax, or 0.0 when they differ (no ratio check)."""
    rates = set(taxes.mapped("amount"))
    return rates.pop() if len(rates) == 1 else 0.0


class TaxReturn(models.Model):
    _name = "bf.tax.return"
    _description = "Sales tax return (GST/QST)"
    _inherit = ["mail.thread", "mail.activity.mixin"]
    _order = "date_from desc, id desc"
    _check_company_auto = True

    name = fields.Char(compute="_compute_name", store=True)
    company_id = fields.Many2one(
        "res.company", required=True, index=True,
        default=lambda self: self.env.company)
    currency_id = fields.Many2one(related="company_id.currency_id")
    date_from = fields.Date(
        "From", required=True, default=lambda self: self._default_period()[0])
    date_to = fields.Date(
        "To", required=True, default=lambda self: self._default_period()[1])
    date_due = fields.Date(
        "Due date", compute="_compute_date_due", store=True,
        help="Filing and payment: the last day of the month that follows the period.")
    state = fields.Selection([
        ("draft", "Draft"),
        ("computed", "Computed"),
        ("reviewed", "Reviewed"),
        ("filed", "Filed"),
    ], default="draft", required=True, tracking=True, copy=False)
    computed_at = fields.Datetime("Computed on", readonly=True, copy=False)
    filed_date = fields.Date("Filed on", tracking=True, copy=False)
    # Copied from the company at each computation, frozen with the return.
    gst_number = fields.Char("GST/HST registration number", readonly=True, copy=False)
    qst_number = fields.Char("QST registration number", readonly=True, copy=False)
    folder = fields.Char(related="company_id.tax_return_folder")

    # Supplies
    supplies_taxable = fields.Monetary("Taxable supplies (90)", readonly=True, copy=False)
    supplies_exempt = fields.Monetary(
        "Exempt and zero-rated supplies (91)", readonly=True, copy=False)
    supplies_total = fields.Monetary(
        "Supplies (101)", compute="_compute_totals", store=True)

    # GST/HST
    gst_collected = fields.Monetary("GST/HST collected (103)", readonly=True, copy=False)
    gst_adjust = fields.Monetary("GST/HST adjustments (104)", copy=False)
    gst_total = fields.Monetary(
        "Total GST/HST and adjustments (105)", compute="_compute_totals", store=True)
    itc = fields.Monetary("ITCs (106)", readonly=True, copy=False)
    itc_adjust = fields.Monetary("ITC adjustments (107)", copy=False)
    itc_total = fields.Monetary(
        "Total ITCs and adjustments (108)", compute="_compute_totals", store=True)
    gst_net = fields.Monetary("GST/HST to remit", compute="_compute_totals", store=True)

    # QST
    qst_collected = fields.Monetary("QST collected (203)", readonly=True, copy=False)
    qst_adjust = fields.Monetary("QST adjustments (204)", copy=False)
    qst_total = fields.Monetary(
        "Total QST and adjustments (205)", compute="_compute_totals", store=True)
    itr = fields.Monetary("ITRs (206)", readonly=True, copy=False)
    itr_adjust = fields.Monetary("ITR adjustments (207)", copy=False)
    itr_total = fields.Monetary(
        "Total ITRs and adjustments (208)", compute="_compute_totals", store=True)
    qst_net = fields.Monetary("QST to remit", compute="_compute_totals", store=True)

    amount_due = fields.Monetary(
        "Amount to remit", compute="_compute_totals", store=True, tracking=True)

    # Validation
    purchases_untaxed = fields.Monetary(
        "Purchases, untaxed", readonly=True, copy=False,
        help="Vendor bills net of refunds, before taxes. For reading only.")
    gst_ratio = fields.Float("GST / taxable supplies (%)", digits=(5, 3), readonly=True, copy=False)
    qst_ratio = fields.Float("QST / taxable supplies (%)", digits=(5, 3), readonly=True, copy=False)
    gst_rate = fields.Float("GST rate (%)", digits=(5, 3), readonly=True, copy=False)
    qst_rate = fields.Float("QST rate (%)", digits=(5, 3), readonly=True, copy=False)
    ratio_alert = fields.Boolean(
        "Ratio gap", compute="_compute_ratio_alert", store=True,
        help="An effective rate differs from the tax rate by more than 0.1 point. "
             "The ratio detects a gap, it does not explain it: read the checks.")

    check_ids = fields.One2many("bf.tax.return.check", "return_id", "Checks", copy=False)
    check_count = fields.Integer(compute="_compute_check_count")
    review_notes = fields.Html("Review notes", copy=False)

    _sql_constraints = [
        ("period_unique", "unique(company_id, date_from, date_to)",
         "A return already exists for this company and period."),
    ]

    # ------------------------------------------------------------------
    # Defaults and computes
    # ------------------------------------------------------------------
    @api.model
    def _default_period(self):
        return _previous_quarter(fields.Date.context_today(self))

    @api.depends("date_from", "date_to")
    def _compute_name(self):
        for rec in self:
            rec.name = (
                f"{rec.date_from} – {rec.date_to}" if rec.date_from and rec.date_to else False)

    @api.depends("date_to")
    def _compute_date_due(self):
        for rec in self:
            rec.date_due = rec.date_to and rec.date_to + relativedelta(months=1, day=31)

    @api.depends(
        "supplies_taxable", "supplies_exempt", "gst_collected", "gst_adjust", "itc",
        "itc_adjust", "qst_collected", "qst_adjust", "itr", "itr_adjust")
    def _compute_totals(self):
        for rec in self:
            rec.supplies_total = rec.supplies_taxable + rec.supplies_exempt
            rec.gst_total = rec.gst_collected + rec.gst_adjust
            rec.itc_total = rec.itc + rec.itc_adjust
            rec.gst_net = rec.gst_total - rec.itc_total
            rec.qst_total = rec.qst_collected + rec.qst_adjust
            rec.itr_total = rec.itr + rec.itr_adjust
            rec.qst_net = rec.qst_total - rec.itr_total
            rec.amount_due = rec.gst_net + rec.qst_net

    @api.depends("gst_ratio", "qst_ratio", "gst_rate", "qst_rate", "supplies_taxable")
    def _compute_ratio_alert(self):
        for rec in self:
            rec.ratio_alert = bool(rec.supplies_taxable) and any(
                rate and abs(ratio - rate) > RATIO_TOLERANCE
                for ratio, rate in ((rec.gst_ratio, rec.gst_rate), (rec.qst_ratio, rec.qst_rate)))

    def _compute_check_count(self):
        for rec in self:
            rec.check_count = len(rec.check_ids)

    @api.constrains("date_from", "date_to")
    def _check_dates(self):
        for rec in self:
            if rec.date_from > rec.date_to:
                raise ValidationError(_("The period ends before it starts."))

    # ------------------------------------------------------------------
    # Guards
    # ------------------------------------------------------------------
    def write(self, vals):
        if FROZEN_FIELDS & set(vals) and any(rec.state == "filed" for rec in self):
            raise UserError(_(
                "A filed return does not change. Set it back to draft first."))
        return super().write(vals)

    @api.ondelete(at_uninstall=False)
    def _unlink_except_filed(self):
        if any(rec.state == "filed" for rec in self):
            raise UserError(_("A filed return cannot be deleted."))

    # ------------------------------------------------------------------
    # Computation
    # ------------------------------------------------------------------
    def _base_domain(self):
        self.ensure_one()
        return [
            ("company_id", "=", self.company_id.id),
            ("parent_state", "=", "posted"),
            ("date", ">=", self.date_from),
            ("date", "<=", self.date_to),
        ]

    def _lines(self):
        return self.env["account.move.line"].with_company(self.company_id)

    def _sum_balance(self, domain):
        (total,), = self._lines()._read_group(domain, aggregates=["balance:sum"])
        return total or 0.0

    def _tax_domain(self, taxes):
        """The tax entries of these taxes in the period, as lines 103 to 206 read them."""
        return (
            self._base_domain()
            + [("tax_line_id", "in", taxes.ids),
               # The non-recoverable part of a tax (a repartition line without
               # a tax account) keeps its tax_line_id: leave it out.
               ("tax_repartition_line_id.use_in_tax_closing", "=", True)]
            + self.env["account.move.line"]._get_tax_exigible_domain())

    def _tax_sum(self, taxes, sign):
        """Sum of the tax entries of these taxes, signed so that a tax owed is positive."""
        if not taxes:
            return 0.0
        return sign * self._sum_balance(self._tax_domain(taxes))

    def _rate(self, taxes):
        """Expected rate of a role, read on the taxes that have entries in the period.

        The Canadian chart creates HST taxes in every company: in the GST role
        without a single entry, they must not switch the GST ratio check off.
        """
        if not taxes:
            return 0.0
        used = self.env["account.tax"].union(*(
            tax for (tax,) in self._lines()._read_group(self._tax_domain(taxes), ["tax_line_id"])))
        return _single_rate(used or taxes)

    def _product_lines_domain(self, move_types):
        return self._base_domain() + [
            ("move_id.move_type", "in", move_types),
            ("display_type", "=", "product"),
        ]

    def _amounts(self, taxes):
        """The snapshot values, from the posted moves of the period."""
        self.ensure_one()
        company = self.company_id
        currency = company.currency_id
        exempt = company.tax_return_exempt_tax_ids

        sales_domain = self._product_lines_domain(SALE_TYPES)
        sales = -self._sum_balance(sales_domain)
        sales_exempt = (
            -self._sum_balance(sales_domain + [("tax_ids", "in", exempt.ids)]) if exempt else 0.0)
        supplies_taxable = currency.round(sales - sales_exempt)

        gst = currency.round(self._tax_sum(taxes["tax_return_gst_sale_tax_ids"], -1))
        qst = currency.round(self._tax_sum(taxes["tax_return_qst_sale_tax_ids"], -1))
        gst_sale, qst_sale = taxes["tax_return_gst_sale_tax_ids"], taxes["tax_return_qst_sale_tax_ids"]
        return {
            "supplies_taxable": supplies_taxable,
            "supplies_exempt": currency.round(sales_exempt),
            "gst_collected": gst,
            "qst_collected": qst,
            "itc": currency.round(self._tax_sum(taxes["tax_return_gst_purchase_tax_ids"], 1)),
            "itr": currency.round(self._tax_sum(taxes["tax_return_qst_purchase_tax_ids"], 1)),
            "purchases_untaxed": currency.round(
                self._sum_balance(self._product_lines_domain(PURCHASE_TYPES))),
            "gst_ratio": 100.0 * gst / supplies_taxable if supplies_taxable else 0.0,
            "qst_ratio": 100.0 * qst / supplies_taxable if supplies_taxable else 0.0,
            "gst_rate": self._rate(gst_sale),
            "qst_rate": self._rate(qst_sale),
            "gst_number": company.tax_return_gst_number,
            "qst_number": company.tax_return_qst_number,
        }

    def _filed_changes(self, taxes):
        """Checks for the filed periods before this one whose lines moved since.

        A document posted late, dated in a filed period, is declared by no
        return: it shows here, to be carried to the adjustment lines.
        """
        self.ensure_one()
        currency = self.company_id.currency_id
        previous = self.search([
            ("company_id", "=", self.company_id.id),
            ("state", "=", "filed"),
            ("date_to", "<", self.date_from),
        ])
        Check = self.env["bf.tax.return.check"]
        out = []
        for prev in previous:
            now = prev._amounts(taxes)
            # A gap already shown by a FILED return was carried there to the
            # adjustment lines: it does not come back (it would be claimed twice).
            carried = Check.search([
                ("kind", "=", "filed_changed"),
                ("source_return_id", "=", prev.id),
                ("return_id.state", "=", "filed"),
                ("return_id", "!=", self.id),
            ])
            gaps = {
                field: currency.round(now[field] - prev[field] - sum(carried.mapped("gap_" + field)))
                for field, _line in FILED_LINES
            }
            if all(currency.is_zero(gap) for gap in gaps.values()):
                continue
            out.append({
                "kind": "filed_changed",
                "source_return_id": prev.id,
                "date": prev.date_to,
                "amount": currency.round(
                    gaps["gst_collected"] - gaps["itc"] + gaps["qst_collected"] - gaps["itr"]),
                "note": "  ".join(
                    "%s %+.2f" % (line, gaps[field])
                    for field, line in FILED_LINES if not currency.is_zero(gaps[field])),
                **{"gap_" + field: gap for field, gap in gaps.items()},
            })
        return out

    def _checks(self, taxes):
        """Check lines, one per move and kind, from the lines of the period."""
        self.ensure_one()
        company = self.company_id
        currency = company.currency_id
        exempt = company.tax_return_exempt_tax_ids
        found = {}  # (move, kind) -> [amount, line count]

        def note(move, kind, amount):
            entry = found.setdefault((move, kind), [0.0, 0])
            entry[0] += amount
            entry[1] += 1

        for kind_side, move_types, gst_taxes, qst_taxes, sign in (
            ("sale", SALE_TYPES, taxes["tax_return_gst_sale_tax_ids"],
             taxes["tax_return_qst_sale_tax_ids"], -1),
            ("purchase", PURCHASE_TYPES, taxes["tax_return_gst_purchase_tax_ids"],
             taxes["tax_return_qst_purchase_tax_ids"], 1),
        ):
            for line in self._lines().search(self._product_lines_domain(move_types)):
                if currency.is_zero(line.balance):
                    continue  # descriptive line at $0.00: no effect on the return
                if kind_side == "sale" and line.tax_ids & exempt:
                    continue
                leaves = _leaf_taxes(line.tax_ids)
                has_gst = bool(leaves & gst_taxes) or not gst_taxes
                has_qst = bool(leaves & qst_taxes) or not qst_taxes
                if has_gst and has_qst:
                    continue
                if kind_side == "sale":
                    kind = ("sale_no_tax" if not (has_gst or has_qst)
                            else "sale_no_gst" if not has_gst else "sale_no_qst")
                    note(line.move_id, kind, sign * line.balance)
                else:
                    # A bill without QST also lacks GST most of the time
                    # (foreign supplier): one line, under the GST.
                    note(line.move_id, "purchase_no_gst" if not has_gst else "purchase_no_qst",
                         sign * line.balance)

        # A draft without an invoice date still has an accounting date: a
        # real supplier draft of 2026-09-30 had only that one.
        drafts = self.env["account.move"].with_company(company).search([
            ("company_id", "=", company.id),
            ("state", "=", "draft"),
            ("move_type", "in", SALE_TYPES + PURCHASE_TYPES),
            "|",
            "&", ("invoice_date", ">=", self.date_from), ("invoice_date", "<=", self.date_to),
            "&", "&", ("invoice_date", "=", False),
            ("date", ">=", self.date_from), ("date", "<=", self.date_to),
        ])
        for move in drafts:
            # Same sign as the other checks: a sale or a bill counts positive,
            # a refund negative.
            amount = move.amount_untaxed_signed
            if move.is_purchase_document(include_receipts=True):
                amount = -amount
            found[(move, "draft")] = [amount, len(move.invoice_line_ids)]

        return self._filed_changes(taxes) + [
            {"kind": kind, "move_id": move.id, "move_name": move.display_name,
             "date": move.date, "amount": currency.round(amount), "line_count": count}
            for (move, kind), (amount, count) in sorted(
                found.items(), key=lambda item: (item[0][1], item[0][0].date or date.min,
                                                 item[0][0].id))
        ]

    def action_compute(self):
        for rec in self:
            if rec.state == "filed":
                raise UserError(_(
                    "The return %s is filed: set it back to draft to compute it again.",
                    rec.name))
            taxes = rec.company_id._tax_return_taxes()
            vals = rec._amounts(taxes)
            vals["check_ids"] = [Command.clear()] + [
                Command.create(check) for check in rec._checks(taxes)]
            vals["computed_at"] = fields.Datetime.now()
            vals["state"] = "computed"
            rec.write(vals)
        return True

    # ------------------------------------------------------------------
    # States
    # ------------------------------------------------------------------
    def action_mark_reviewed(self):
        if any(rec.state != "computed" for rec in self):
            raise UserError(_("Only a computed return can be marked as reviewed."))
        self.write({"state": "reviewed"})

    def action_mark_filed(self):
        if any(rec.state not in ("computed", "reviewed") for rec in self):
            raise UserError(_("Compute the return before marking it as filed."))
        for rec in self:
            rec.write({
                "state": "filed",
                "filed_date": rec.filed_date or fields.Date.context_today(rec),
            })

    def action_reset_draft(self):
        self.write({"state": "draft"})

    # ------------------------------------------------------------------
    # Navigation
    # ------------------------------------------------------------------
    def action_open_tax_entries(self):
        self.ensure_one()
        taxes = self.env["account.tax"]
        for role_taxes in self.company_id._tax_return_taxes().values():
            taxes |= role_taxes
        return {
            "type": "ir.actions.act_window",
            "name": _("Tax entries"),
            "res_model": "account.move.line",
            "view_mode": "list,form",
            "domain": self._tax_domain(taxes),
            "context": {"group_by": ["tax_line_id"], "create": False},
        }

    def action_open_moves(self):
        self.ensure_one()
        return {
            "type": "ir.actions.act_window",
            "name": _("Invoices and bills"),
            "res_model": "account.move",
            "view_mode": "list,form",
            "domain": [
                ("company_id", "=", self.company_id.id),
                ("state", "=", "posted"),
                ("move_type", "in", SALE_TYPES + PURCHASE_TYPES),
                ("date", ">=", self.date_from),
                ("date", "<=", self.date_to),
            ],
            "context": {"create": False},
        }


class TaxReturnCheck(models.Model):
    _name = "bf.tax.return.check"
    _description = "Sales tax return check"
    _order = "return_id, kind, date, id"

    return_id = fields.Many2one(
        "bf.tax.return", required=True, ondelete="cascade", index=True)
    company_id = fields.Many2one(related="return_id.company_id", store=True)
    currency_id = fields.Many2one(related="return_id.currency_id")
    kind = fields.Selection(CHECK_KINDS, required=True)
    # A deleted draft leaves its check in place: a filed return keeps what it showed.
    move_id = fields.Many2one("account.move", "Document", ondelete="set null")
    move_name = fields.Char("Document name")
    source_return_id = fields.Many2one(
        "bf.tax.return", "Filed return", ondelete="set null",
        help="For a filed period changed since: the return that declared it.")
    partner_id = fields.Many2one(related="move_id.partner_id", string="Partner")
    date = fields.Date()
    amount = fields.Monetary(
        "Amount",
        help="Untaxed amount of the document; for a filed period changed since, "
             "the change in the amount to remit.")
    line_count = fields.Integer("Lines")
    note = fields.Char()
    # For a filed period changed since: the gap of each line, so that a gap
    # carried by a filed return is not shown again by the next one.
    gap_gst_collected = fields.Monetary("Gap 103")
    gap_itc = fields.Monetary("Gap 106")
    gap_qst_collected = fields.Monetary("Gap 203")
    gap_itr = fields.Monetary("Gap 206")

    # A filed return is frozen, its checks with it.
    @api.model_create_multi
    def create(self, vals_list):
        returns = self.env["bf.tax.return"].browse(
            {vals.get("return_id") for vals in vals_list if vals.get("return_id")})
        if any(ret.state == "filed" for ret in returns):
            raise UserError(_("The checks of a filed return do not change."))
        return super().create(vals_list)

    def write(self, vals):
        if any(check.return_id.state == "filed" for check in self):
            raise UserError(_("The checks of a filed return do not change."))
        return super().write(vals)

    @api.ondelete(at_uninstall=False)
    def _unlink_except_filed(self):
        if any(check.return_id.state == "filed" for check in self):
            raise UserError(_("The checks of a filed return do not change."))

    def action_open_move(self):
        self.ensure_one()
        if self.source_return_id:
            model, res_id = "bf.tax.return", self.source_return_id.id
        elif self.move_id:
            model, res_id = "account.move", self.move_id.id
        else:
            return False
        return {"type": "ir.actions.act_window", "res_model": model, "res_id": res_id,
                "view_mode": "form"}
