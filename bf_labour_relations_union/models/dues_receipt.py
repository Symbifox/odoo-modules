from odoo import _, api, fields, models


class DuesReceipt(models.Model):
    """Ce que le syndicat a REÇU, contre ce que l'employeur déclare avoir REMIS.

    🔴 L'écart est le seul chiffre qui compte, et c'est la raison d'exister du
    modèle. Enregistrer le reçu sans le rapprocher du déclaré donnerait un
    registre comptable de plus ; c'est le rapprochement qui fait le travail.

    Un écart n'est pas une accusation. Il naît aussi d'un décalage de période,
    d'une personne rattachée en retard ou d'un taux qui a changé en cours de
    période. Le modèle le montre, il ne le juge pas.
    """

    _name = "bf.labour.dues.receipt"
    _description = "Dues receipts"
    _inherit = ["mail.thread"]
    _order = "period_end desc, id desc"

    name = fields.Char(
        string="Reference", compute="_compute_name", store=True, readonly=False,
    )
    unit_id = fields.Many2one(
        "bf.labour.unit", string="Bargaining unit", required=True,
        ondelete="restrict", index=True, tracking=True,
    )
    company_id = fields.Many2one(
        "res.company", string="Company", related="unit_id.company_id",
        store=True, readonly=True, index=True,
    )
    union_id = fields.Many2one(
        "bf.labour.union", string="Union", related="unit_id.union_id",
        store=True, readonly=True,
    )
    currency_id = fields.Many2one(
        "res.currency", related="company_id.currency_id", readonly=True,
    )
    period_start = fields.Date(string="Period start", required=True)
    period_end = fields.Date(string="Period end", required=True)
    amount_received = fields.Monetary(
        string="Amount received", currency_field="currency_id", tracking=True,
    )
    headcount_received = fields.Integer(
        string="People on the statement",
        help="The number of people the employer listed on the statement, "
             "to compare with the number covered.",
    )
    date_received = fields.Date(string="Received on", default=fields.Date.context_today)
    remittance_id = fields.Many2one(
        "bf.labour.dues.remittance", string="Employer remittance",
        domain="[('unit_id', '=', unit_id)]", ondelete="set null", tracking=True,
    )
    note = fields.Text(string="Note")

    # ⚠️ NON stockés : ils dépendent de la remise liée, qui bouge de son côté.
    amount_declared = fields.Monetary(
        string="Amount declared as remitted", currency_field="currency_id",
        compute="_compute_reconciliation",
    )
    gap_amount = fields.Monetary(
        string="Difference", currency_field="currency_id", compute="_compute_reconciliation",
    )
    headcount_declared = fields.Integer(
        string="People declared", compute="_compute_reconciliation",
    )
    headcount_gap = fields.Integer(
        string="Headcount difference", compute="_compute_reconciliation",
    )
    covered_count = fields.Integer(
        string="Covered in the unit", compute="_compute_reconciliation",
        help="What the base module knows of the unit at the end of the "
             "period. A statement that counts fewer people than the unit "
             "covers deserves a question.",
    )
    is_reconciled = fields.Boolean(
        string="Reconciled", compute="_compute_reconciliation",
    )

    @api.depends("unit_id.name", "period_end")
    def _compute_name(self):
        for receipt in self:
            if receipt.name:
                continue
            bits = [_("Dues received")]
            if receipt.unit_id:
                bits.append(receipt.unit_id.name)
            if receipt.period_end:
                bits.append(receipt.period_end.strftime("%Y-%m"))
            receipt.name = " ".join(bits)

    @api.depends("remittance_id.amount_total", "remittance_id.headcount",
                 "amount_received", "headcount_received", "unit_id",
                 "period_end")
    def _compute_reconciliation(self):
        for receipt in self:
            remittance = receipt.remittance_id
            receipt.amount_declared = remittance.amount_total if remittance else 0.0
            receipt.headcount_declared = remittance.headcount if remittance else 0
            receipt.gap_amount = (receipt.amount_received or 0.0) - receipt.amount_declared
            receipt.headcount_gap = (receipt.headcount_received or 0) - receipt.headcount_declared
            reference = receipt.period_end or fields.Date.context_today(receipt)
            receipt.covered_count = len(receipt.unit_id.membership_ids.filtered(
                lambda m: m.covered
                and m.date_start <= reference
                and (not m.date_end or m.date_end >= reference)
            ))
            receipt.is_reconciled = bool(
                remittance and abs(receipt.gap_amount) < 0.005
            )
