from odoo import fields, models
from odoo.exceptions import UserError


class WebsiteSeoFindingAccept(models.TransientModel):
    _name = "website.seo.finding.accept"
    _description = "Accept SEO Findings"

    finding_ids = fields.Many2many("website.seo.finding", string="Findings", required=True)
    reason = fields.Text(required=True,
                         help="Why this is fine as it is. The reason stays with the finding as "
                              "long as the health check keeps seeing it.")

    def action_confirm(self):
        self.ensure_one()
        if not (self.reason or "").strip():
            raise UserError(self.env._("A reason is required to accept a finding."))
        self.finding_ids.filtered(lambda f: f.state != "resolved").write({
            "state": "accepted",
            "accept_reason": self.reason.strip(),
            "accepted_by_id": self.env.user.id,
            "accepted_date": fields.Datetime.now(),
        })
        return {"type": "ir.actions.act_window_close"}
