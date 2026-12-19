from odoo import api, fields, models
from odoo.exceptions import ValidationError


class ResCompany(models.Model):
    _inherit = "res.company"

    bf_insurance_sector_ids = fields.Many2many(
        "bf.insurance.sector",
        "bf_insurance_company_sector_rel",
        "company_id",
        "sector_id",
        string="Lines of business",
        help="The company's lines of business. Each one proposes the coverages "
        "it usually needs; the coverage overview compares them with the "
        "policies in force.",
    )
    bf_insurance_renewal_lead_days = fields.Integer(
        string="Renewal reminder (days before expiry)",
        default=90,
        help="Brokers advise starting a renewal 60 to 90 days before the end of "
        "the period. New policies start with this lead time.",
    )

    bf_insurance_certificate_lead_days = fields.Integer(
        string="Certificate reminder (days before expiry)",
        default=30,
        help="Days before a partner's certificate expires when the person in "
        "charge is asked to get an up-to-date one.",
    )

    @api.constrains("bf_insurance_renewal_lead_days", "bf_insurance_certificate_lead_days")
    def _check_bf_insurance_lead_days(self):
        for company in self:
            if company.bf_insurance_renewal_lead_days < 1 or company.bf_insurance_certificate_lead_days < 1:
                raise ValidationError(
                    self.env._("The reminder comes at least one day before the expiry.")
                )

    def _bf_insurance_reminder_user(self, *candidates):
        """The first usable candidate, else an insurance administrator of the
        company. Never an archived user, the system account or a portal user,
        who would see nothing."""
        self.ensure_one()

        def usable(user):
            return user and user.active and not user._is_superuser() and not user.share

        for user in candidates:
            if usable(user):
                return user
        admins = self.env.ref("bf_insurance.group_bf_insurance_manager").sudo().users
        return admins.filtered(lambda u: usable(u) and self in u.company_ids)[:1]
