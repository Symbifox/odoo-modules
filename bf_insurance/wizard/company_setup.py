from odoo import api, fields, models
from odoo.exceptions import AccessError


class BfInsuranceCompanySetup(models.TransientModel):
    """The company's insurance settings, for the insurance administrator.
    Settings and the company form are open to system administrators only, and
    choosing the lines of business is not a system decision."""

    _name = "bf.insurance.company.setup"
    _description = "Insurance settings of the company"

    company_id = fields.Many2one(
        "res.company", required=True, readonly=True, default=lambda self: self.env.company
    )
    sector_ids = fields.Many2many(
        "bf.insurance.sector",
        string="Lines of business",
        default=lambda self: self.env.company.bf_insurance_sector_ids,
        help="The coverage overview compares the policies in force with the "
        "coverages these lines of business usually need.",
    )
    renewal_lead_days = fields.Integer(
        string="Renewal reminder (days before expiry)",
        default=lambda self: self.env.company.bf_insurance_renewal_lead_days,
        help="Days before expiry when the person in charge gets a reminder. "
        "Brokers advise 60 to 90. New policies start with this lead time.",
    )

    certificate_lead_days = fields.Integer(
        string="Certificate reminder (days before expiry)",
        default=lambda self: self.env.company.bf_insurance_certificate_lead_days,
    )

    @api.model_create_multi
    def create(self, vals_list):
        for vals in vals_list:
            # The company is the one the user works in, never one sent by RPC.
            vals["company_id"] = self.env.company.id
        return super().create(vals_list)

    def action_apply(self):
        self.ensure_one()
        if not self.env.user.has_group("bf_insurance.group_bf_insurance_manager"):
            raise AccessError(self.env._("Only the insurance administrator changes these settings."))
        if self.company_id not in self.env.user.company_ids:
            raise AccessError(self.env._("This company is not one of yours."))
        self.company_id.sudo().write(
            {
                "bf_insurance_sector_ids": [(6, 0, self.sector_ids.ids)],
                "bf_insurance_renewal_lead_days": self.renewal_lead_days,
                "bf_insurance_certificate_lead_days": self.certificate_lead_days,
            }
        )
        return {"type": "ir.actions.act_window_close"}
