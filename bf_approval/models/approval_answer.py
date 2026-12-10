"""La petite fenêtre « Demander une correction » : le motif, puis la réponse."""
from odoo import fields, models


class BfApprovalAnswer(models.TransientModel):
    _name = "bf.approval.answer"
    _description = "Request changes"

    line_id = fields.Many2one("bf.approval.line", required=True,
                              ondelete="cascade")
    request_name = fields.Char(related="line_id.request_id.display_name",
                               string="Request")
    comment = fields.Text(string="What must change?", required=True)

    def action_confirm(self):
        self.ensure_one()
        # Les contrôles (personne nommée, demande en cours, réponse pas encore
        # donnée, motif non vide) sont ceux de la ligne : rien n'est refait ici.
        self.line_id._repondre("changes", self.comment)
        return {"type": "ir.actions.act_window_close"}
