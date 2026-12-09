from odoo import fields, models


class MeetingRecord(models.Model):
    _inherit = "meeting.record"

    helpdesk_ticket_id = fields.Many2one(
        comodel_name="helpdesk.ticket",
        string="Originating ticket",
        index=True,
        ondelete="set null",
        help="Helpdesk ticket that led to this meeting.",
    )
