from odoo import fields, models


class HelpdeskTicketStage(models.Model):
    _inherit = "helpdesk.ticket.stage"

    # Le nom de l'étape sert au classement interne (« Triage », « Dev ») et
    # n'a pas à sortir chez le client. Vide = le nom de l'étape, comme avant.
    portal_label = fields.Char(
        string="Customer-facing label",
        translate=True,
        help="What the customer sees on the portal for this stage. Empty "
             "= the stage name.",
    )
