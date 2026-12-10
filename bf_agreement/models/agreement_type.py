from odoo import api, fields, models


class BfAgreementType(models.Model):
    """A kind of mandate and the ordered clauses its agreements start from."""

    _name = "bf.agreement.type"
    _description = "Agreement type"
    _order = "sequence, name"

    name = fields.Char(required=True, translate=True)
    code = fields.Char()
    sequence = fields.Integer(default=10)
    lang = fields.Selection(
        selection="_lang_selection",
        string="Language",
        required=True,
        default=lambda self: self.env.lang or "en_US",
    )
    line_ids = fields.One2many(
        "bf.agreement.type.clause", "type_id", string="Clauses", copy=True
    )
    active = fields.Boolean(default=True)
    note = fields.Text()
    company_id = fields.Many2one("res.company", default=lambda self: self.env.company)
    agreement_count = fields.Integer(compute="_compute_agreement_count")

    @api.model
    def _lang_selection(self):
        return self.env["res.lang"].get_installed()

    def _compute_agreement_count(self):
        data = self.env["bf.agreement"]._read_group(
            [("type_id", "in", self.ids)], ["type_id"], ["__count"]
        )
        counts = {t.id: n for t, n in data}
        for agreement_type in self:
            agreement_type.agreement_count = counts.get(agreement_type.id, 0)


class BfAgreementTypeClause(models.Model):
    _name = "bf.agreement.type.clause"
    _description = "Clause of an agreement type"
    _order = "sequence, id"

    type_id = fields.Many2one(
        "bf.agreement.type", required=True, ondelete="cascade", index=True
    )
    sequence = fields.Integer(default=10)
    clause_id = fields.Many2one(
        "bf.agreement.clause", required=True, ondelete="restrict"
    )
    required = fields.Boolean(
        help="A required clause cannot be removed from an agreement of this type."
    )
    heading = fields.Char(related="clause_id.heading")
    is_section = fields.Boolean(related="clause_id.is_section")
    category = fields.Selection(related="clause_id.category")
