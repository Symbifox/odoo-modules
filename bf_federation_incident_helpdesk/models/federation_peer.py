from odoo import fields, models


class FederationPeer(models.Model):
    _inherit = "federation.peer"

    incident_team_id = fields.Many2one(
        "helpdesk.ticket.team", string="Helpdesk team for their instant tickets",
        help="The team that receives this client's instant tickets. With automatic "
             "triage on that team, each ticket is queued for it on arrival. Empty: "
             "the ticket has no team.")
