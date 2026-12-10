from odoo import _, api, fields, models
from odoo.exceptions import ValidationError


class BfAgreement(models.Model):
    _inherit = "bf.agreement"

    # Not a locked term: which processes a mandate touches can be learned
    # during the mandate, the clauses do not depend on it.
    process_ids = fields.Many2many(
        "bf.process",
        "bf_agreement_process_rel",
        "agreement_id",
        "process_id",
        string="Processes covered",
        groups="bf_process.group_bf_process_user",
        # A copy, made by a user who may not see process maps, starts without.
        copy=False,
        help="The client's process maps this mandate works on.",
    )


class BfAgreementRisk(models.Model):
    _inherit = "bf.agreement.risk"

    process_id = fields.Many2one(
        "bf.process",
        string="Process at risk",
        ondelete="set null",
        groups="bf_process.group_bf_process_user",
        copy=False,
        help="Chosen among the processes the agreement covers.",
    )

    @api.constrains("process_id", "agreement_id")
    def _check_process_covered(self):
        for risk in self:
            if risk.process_id and risk.process_id not in risk.agreement_id.process_ids:
                raise ValidationError(
                    _(
                        "« %(process)s » is not among the processes covered by "
                        "%(agreement)s. Add it to the agreement first.",
                        process=risk.process_id.display_name,
                        agreement=risk.agreement_id.name,
                    )
                )


class BfProcess(models.Model):
    _inherit = "bf.process"

    agreement_ids = fields.Many2many(
        "bf.agreement",
        "bf_agreement_process_rel",
        "process_id",
        "agreement_id",
        string="Agreements",
        groups="bf_agreement.group_bf_agreement_user",
    )
    agreement_count = fields.Integer(
        compute="_compute_agreement_count",
        groups="bf_agreement.group_bf_agreement_user",
    )

    def _compute_agreement_count(self):
        for process in self:
            process.agreement_count = len(process.agreement_ids)

    def action_view_agreements(self):
        self.ensure_one()
        return {
            "type": "ir.actions.act_window",
            "name": _("Agreements"),
            "res_model": "bf.agreement",
            "view_mode": "list,form",
            "domain": [("process_ids", "in", self.id)],
            "context": {
                "default_partner_id": self.partner_id.id,
                "default_process_ids": [self.id],
            },
        }
