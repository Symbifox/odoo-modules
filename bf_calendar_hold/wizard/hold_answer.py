# License LGPL-3.0 or later (https://www.gnu.org/licenses/lgpl).
"""La réponse à une heure proposée par un invité.

Une boîte, deux boutons, une note. La note part avec la réponse : dans l'avis
de changement si on accepte (la boîte d'avis s'ouvre préremplie), dans le
courriel de refus sinon.
"""

from markupsafe import Markup

from odoo import api, fields, models


class BfCalendarHoldAnswer(models.TransientModel):
    _name = "bf.calendar.hold.answer"
    _description = "Answer a time proposed by a guest"

    hold_id = fields.Many2one(
        "calendar.event", string="Proposed time", required=True, ondelete="cascade",
        domain=[("bf_hold_proposed_by_id", "!=", False), ("bf_hold_proposal_out", "=", False)],
    )
    meeting_id = fields.Many2one(related="hold_id.bf_hold_for_id", string="Meeting")
    proposed_by_id = fields.Many2one(related="hold_id.bf_hold_proposed_by_id")
    proposal_note = fields.Text(related="hold_id.bf_hold_proposal_note")
    summary = fields.Html(compute="_compute_summary")
    note = fields.Text(
        string="Note",
        help="Optional. Sent with your answer: in the change notice if you "
             "accept, in the email to the guest if you decline.",
    )

    @api.depends("hold_id")
    def _compute_summary(self):
        for wizard in self:
            plage = wizard.hold_id
            meeting = plage.bf_hold_for_id
            if not plage or not meeting:
                wizard.summary = False
                continue
            avant = meeting._bf_proposal_when()
            wizard.summary = Markup(
                "<table class='table table-sm mb-0'><tr><td class='text-muted pe-3'>%s</td>"
                "<td>%s</td></tr><tr><td class='text-muted pe-3'>%s</td>"
                "<td class='fw-bold'>%s</td></tr></table>"
            ) % (
                self.env._("Planned"), avant,
                self.env._("Proposed"), plage._bf_proposal_when(),
            )

    def action_accept(self):
        self.ensure_one()
        return self.hold_id._bf_proposal_accept(self.note)

    def action_decline(self):
        self.ensure_one()
        self.hold_id._bf_proposal_decline(self.note)
        return {"type": "ir.actions.act_window_close"}
