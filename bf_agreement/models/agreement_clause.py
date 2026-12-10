from odoo import _, api, fields, models
from odoo.exceptions import ValidationError

CLAUSE_CATEGORIES = [
    ("general", "General"),
    ("scope", "Scope"),
    ("fees", "Fees and billing"),
    ("risk", "Risk and liability"),
    ("privacy", "Privacy and security"),
    ("term", "Term and termination"),
    ("other", "Other"),
]


class BfAgreementClause(models.Model):
    """One article or paragraph of the firm's contract text, written once.

    The body may carry merge fields such as ``{{client}}`` or
    ``{{notice_days_words}}``; the list is on the agreement
    (``bf.agreement._merge_values``). An agreement copies the body when it
    loads the clause, so editing the catalogue never rewrites an agreement
    already drafted or signed.
    """

    _name = "bf.agreement.clause"
    _description = "Agreement clause"
    _inherit = ["mail.thread"]
    _order = "category, code, id"

    name = fields.Char(required=True, tracking=True)
    code = fields.Char(
        help="Stable reference of the clause, e.g. ART-10-2.", tracking=True
    )
    heading = fields.Char(
        help="Heading printed before the text, e.g. « 10.2 Termination. ». "
        "Leave empty for a paragraph that continues the previous one."
    )
    # The explicit default puts the field in every create, so that the
    # constraint below also runs on a clause created without any text.
    is_section = fields.Boolean(
        string="Section title",
        default=False,
        help="A title that opens a group of clauses, e.g. « Article 10: Term "
        "and termination ». It has no text of its own.",
    )
    body_html = fields.Html(
        string="Text",
        sanitize=True,
        help="Merge fields between double braces are replaced by the values of "
        "each agreement, e.g. {{client}}, {{notice_days_words}}.",
    )
    category = fields.Selection(CLAUSE_CATEGORIES, default="general", required=True)
    lang = fields.Selection(
        selection="_lang_selection",
        string="Language",
        required=True,
        default=lambda self: self.env.lang or "en_US",
    )
    version = fields.Char(default="1", tracking=True)
    active = fields.Boolean(default=True)
    note = fields.Text(
        string="Internal note",
        help="Why the clause reads this way: negotiation history, legal advice.",
    )
    company_id = fields.Many2one("res.company", default=lambda self: self.env.company)
    type_line_ids = fields.One2many("bf.agreement.type.clause", "clause_id")
    type_count = fields.Integer(compute="_compute_type_count")

    _sql_constraints = [
        (
            "code_lang_uniq",
            "unique(code, lang, company_id)",
            "A clause code must be unique per language and company.",
        ),
    ]

    @api.constrains("is_section", "body_html")
    def _check_body(self):
        for clause in self:
            if not clause.is_section and not clause.body_html:
                raise ValidationError(_("The clause « %s » has no text.", clause.name))

    @api.model
    def _lang_selection(self):
        return self.env["res.lang"].get_installed()

    def _compute_type_count(self):
        for clause in self:
            clause.type_count = len(clause.type_line_ids.type_id)

    @api.depends("code", "name")
    def _compute_display_name(self):
        for clause in self:
            clause.display_name = (
                f"[{clause.code}] {clause.name}" if clause.code else clause.name
            )
