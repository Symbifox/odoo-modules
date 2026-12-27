from odoo import api, fields, models


class HelpdeskTicket(models.Model):
    _inherit = "helpdesk.ticket"

    federation_incident_ids = fields.One2many("federation.incident", "ticket_id", string="Instant tickets")
    federation_incident_count = fields.Integer(string="Reports", compute="_compute_federation_incident_count")

    @api.depends("federation_incident_ids")
    def _compute_federation_incident_count(self):
        for ticket in self:
            ticket.federation_incident_count = len(ticket.sudo().federation_incident_ids)

    def write(self, vals):
        res = super().write(vals)
        if "stage_id" in vals:
            self.sudo().federation_incident_ids._incident_push_ticket()
        return res

    def action_view_federation_incidents(self):
        self.ensure_one()
        action = self.env["ir.actions.act_window"]._for_xml_id(
            "bf_federation_incident.action_federation_incident")
        action["domain"] = [("ticket_id", "=", self.id)]
        action["context"] = {}
        return action
