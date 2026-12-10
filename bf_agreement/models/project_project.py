from odoo import _, fields, models


class ProjectProject(models.Model):
    _inherit = "project.project"

    agreement_ids = fields.One2many(
        "bf.agreement",
        "project_id",
        string="Agreements",
        groups="bf_agreement.group_bf_agreement_user",
    )
    agreement_count = fields.Integer(
        compute="_compute_agreement_count",
        groups="bf_agreement.group_bf_agreement_user",
    )

    def _compute_agreement_count(self):
        data = self.env["bf.agreement"]._read_group(
            [("project_id", "in", self.ids)], ["project_id"], ["__count"]
        )
        counts = {p.id: n for p, n in data}
        for project in self:
            project.agreement_count = counts.get(project.id, 0)

    def action_view_agreements(self):
        self.ensure_one()
        return {
            "type": "ir.actions.act_window",
            "name": _("Agreements"),
            "res_model": "bf.agreement",
            "view_mode": "list,form",
            "domain": [("project_id", "=", self.id)],
            "context": {
                "default_project_id": self.id,
                "default_partner_id": self.partner_id.id,
            },
        }
