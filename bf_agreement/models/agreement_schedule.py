from odoo import _, api, fields, models
from odoo.exceptions import ValidationError

CONTENTS = [
    ("scope", "Scope lines"),
    ("text", "Text"),
    ("separate", "Separate document"),
    ("pending", "To come by amendment"),
]


class BfAgreementSchedule(models.Model):
    """A schedule of the agreement: one per project of a framework agreement,
    a text, a document kept apart (initialled by the parties), or a schedule
    announced for a later amendment. Which one prevails stays in the clauses:
    the order of precedence is contract text, not data."""

    _name = "bf.agreement.schedule"
    _description = "Agreement schedule"
    _order = "sequence, letter, id"
    _rec_name = "title"
    _rec_names_search = ["letter", "title"]

    agreement_id = fields.Many2one(
        "bf.agreement", required=True, ondelete="cascade", index=True
    )
    sequence = fields.Integer(default=10)
    letter = fields.Char(required=True, help="A, B, C… as the clauses cite it.")
    title = fields.Char(required=True)
    content = fields.Selection(CONTENTS, default="scope", required=True)
    body_html = fields.Html(
        string="Text",
        help="Printed under the title. For scope lines, before the table.",
    )
    volet_ids = fields.One2many(
        "bf.agreement.volet", "schedule_id", string="Scope lines"
    )

    _sql_constraints = [
        (
            "letter_unique",
            "UNIQUE(agreement_id, letter)",
            "Two schedules of an agreement cannot share a letter.",
        ),
    ]

    @api.depends("letter", "title")
    def _compute_display_name(self):
        for schedule in self:
            schedule.display_name = _(
                "%(letter)s: %(title)s",
                letter=schedule.letter or "",
                title=schedule.title or "",
            )

    @api.constrains("content")
    def _check_content(self):
        for schedule in self:
            if schedule.content != "scope" and schedule.volet_ids:
                raise ValidationError(
                    _(
                        "Schedule %s prints scope lines: detach them before "
                        "changing what it contains.",
                        schedule.letter,
                    )
                )

    def _report_heading(self):
        self.ensure_one()
        env = self.with_context(lang=self.agreement_id.lang).env
        return env._(
            "Schedule %(letter)s: %(title)s", letter=self.letter, title=self.title
        )

    def _report_volets(self):
        """The scope lines this schedule prints: its own, plus, for the first
        scope schedule, the lines attached to none."""
        self.ensure_one()
        if self.content != "scope":
            return self.env["bf.agreement.volet"]
        agreement = self.agreement_id
        lines = agreement.volet_ids.filtered(lambda v: v.schedule_id == self)
        first = agreement.schedule_ids.filtered(lambda s: s.content == "scope")[:1]
        if first == self:
            lines |= agreement.volet_ids.filtered(lambda v: not v.schedule_id)
        return lines.sorted(lambda v: (v.sequence, v.id))

    @api.model_create_multi
    def create(self, vals_list):
        agreements = self.env["bf.agreement"].browse(
            {vals.get("agreement_id") for vals in vals_list if vals.get("agreement_id")}
        )
        agreements._check_editable(_("schedules"))
        return super().create(vals_list)

    def write(self, vals):
        self.agreement_id._check_editable(_("schedules"))
        return super().write(vals)

    def unlink(self):
        self.agreement_id._check_editable(_("schedules"))
        return super().unlink()
