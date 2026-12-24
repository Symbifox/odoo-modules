from odoo import _, api, fields, models
from odoo.exceptions import ValidationError


class Grievance(models.Model):
    """Le grief du socle, vu du côté plaignant.

    🔴 Des CHAMPS sur le grief du socle, jamais un second grief. Le jour où les
    deux côtés cessent de lire le même dossier, l'outil arrête de servir à ce
    pour quoi il existe.
    """

    _inherit = "bf.labour.grievance"

    union_representative_id = fields.Many2one(
        "res.partner", string="Union contact person",
        help="Who carries the case: steward, adviser, counsel.",
    )
    union_file_number = fields.Char(string="Union file number")
    mandate_state = fields.Selection(
        [
            ("none", "Not yet reviewed"),
            ("supported", "Supported"),
            ("declined", "Not supported"),
        ],
        string="Union mandate", default="none", required=True, tracking=True,
        help="The union decides whether it carries the grievance. A "
             "grievance not supported stays on file: it is a refusal, not "
             "a disappearance.",
    )
    mandate_reason = fields.Text(
        string="Reason for the mandate decision",
        help="Required when the union does not support the grievance. The "
             "duty of representation is judged on this text.",
    )
    arbitration_mandate_date = fields.Date(
        string="Arbitration mandate given on", tracking=True,
    )
    arbitrator_id = fields.Many2one("res.partner", string="Arbitrator")
    estimated_cost = fields.Float(
        string="Estimated arbitration cost",
        help="What the decision to take the case to arbitration costs the "
             "union.",
    )

    @api.constrains("mandate_state", "mandate_reason")
    def _check_mandate_reason(self):
        for grievance in self:
            if grievance.mandate_state == "declined" and not (grievance.mandate_reason or "").strip():
                raise ValidationError(_(
                    "The union does not support this grievance: write the "
                    "reason. The duty of representation is judged on this "
                    "text, and the absence of a reason is what turns "
                    "against the union."
                ))

    def action_support(self):
        self.write({"mandate_state": "supported"})
        return True

    def action_send_to_arbitration(self):
        """Le socle change l'état ; le greffon date le mandat.

        Un renvoi à l'arbitrage sans mandat daté laisse le dossier sans la
        seule pièce qui prouve que la décision a été prise, et quand.
        """
        result = super().action_send_to_arbitration()
        for grievance in self:
            if not grievance.arbitration_mandate_date:
                grievance.arbitration_mandate_date = fields.Date.context_today(grievance)
            if grievance.mandate_state == "none":
                grievance.mandate_state = "supported"
        return result
