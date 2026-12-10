from odoo import _, fields, models


class ResPartner(models.Model):
    _inherit = "res.partner"

    agreement_ids = fields.One2many(
        "bf.agreement",
        "partner_id",
        string="Agreements",
        groups="bf_agreement.group_bf_agreement_user",
    )
    agreement_count = fields.Integer(
        compute="_compute_agreement_count",
        groups="bf_agreement.group_bf_agreement_user",
    )

    def _compute_agreement_count(self):
        data = self.env["bf.agreement"]._read_group(
            [("partner_id", "in", self.ids)], ["partner_id"], ["__count"]
        )
        counts = {p.id: n for p, n in data}
        for partner in self:
            partner.agreement_count = counts.get(partner.id, 0)

    def action_view_agreements(self):
        self.ensure_one()
        return {
            "type": "ir.actions.act_window",
            "name": _("Agreements"),
            "res_model": "bf.agreement",
            "view_mode": "list,form",
            "domain": [("partner_id", "=", self.id)],
            "context": {"default_partner_id": self.id},
        }
