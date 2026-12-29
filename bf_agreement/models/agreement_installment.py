from odoo import _, api, fields, models
from odoo.tools.misc import format_date, formatLang


class BfAgreementInstallment(models.Model):
    """A dated payment of the agreement. The last one is often the balance:
    what the hours actually worked leave once the earlier installments are
    paid. Each installment arms an invoicing activity on activation."""

    _name = "bf.agreement.installment"
    _description = "Agreement installment"
    _order = "sequence, date, id"

    agreement_id = fields.Many2one(
        "bf.agreement", required=True, ondelete="cascade", index=True
    )
    currency_id = fields.Many2one(related="agreement_id.currency_id")
    sequence = fields.Integer(default=10)
    date = fields.Date(required=True)
    name = fields.Char(
        string="Label", help="Printed beside the date, e.g. « at go-live »."
    )
    amount = fields.Monetary(help="Before taxes. Empty on the balance.")
    is_balance = fields.Boolean(
        string="Balance",
        help="Settles the hours actually worked, within the cap, after the "
        "earlier installments.",
    )

    _sql_constraints = [
        ("amount_positive", "CHECK(amount >= 0)", "An installment cannot be negative."),
    ]

    def _label_number(self):
        self.ensure_one()
        siblings = self.agreement_id.installment_ids.sorted(
            lambda i: (i.sequence, i.date, i.id)
        )
        return str(list(siblings).index(self) + 1) if self in siblings else "?"

    def _amount_label(self):
        self.ensure_one()
        env = self.with_context(lang=self.agreement_id.lang).env
        if self.is_balance:
            return env._("Balance")
        return formatLang(env, self.amount, currency_obj=self.currency_id)

    def _date_label(self):
        self.ensure_one()
        env = self.with_context(lang=self.agreement_id.lang).env
        return format_date(
            env, self.date, lang_code=self.agreement_id.lang, date_format="long"
        )

    def _obligation_note(self):
        self.ensure_one()
        if self.is_balance:
            return _(
                "The agreement sets the balance on this date: invoice the hours "
                "actually worked, within the cap, less the earlier installments."
            )
        # The activity is read by the user: their language, not the client's.
        amount = formatLang(self.env, self.amount, currency_obj=self.currency_id)
        return _("The agreement sets an installment of %s on this date.", amount)

    @api.model
    def _balance_vals(self, vals, records=None):
        """A balance has no amount of its own: one left over would still be
        summed by the list."""
        balance = vals.get("is_balance")
        if balance is None and records is not None:
            balance = all(records.mapped("is_balance"))
        if balance:
            vals = dict(vals, amount=0.0)
        return vals

    @api.model_create_multi
    def create(self, vals_list):
        vals_list = [self._balance_vals(vals) for vals in vals_list]
        agreements = self.env["bf.agreement"].browse(
            {vals.get("agreement_id") for vals in vals_list if vals.get("agreement_id")}
        )
        agreements._check_editable(_("payment schedule"))
        return super().create(vals_list)

    def write(self, vals):
        self.agreement_id._check_editable(_("payment schedule"))
        if "is_balance" in vals or "amount" in vals:
            vals = self._balance_vals(vals, records=self)
        return super().write(vals)

    def unlink(self):
        self.agreement_id._check_editable(_("payment schedule"))
        return super().unlink()
