import re

from markupsafe import Markup

from odoo import _, api, fields, models
from odoo.exceptions import UserError

from .internal import is_internal

_TAGS = re.compile(r"<[^>]+>")

# Where a clause comes from: set by loading the agreement type, never by hand,
# or a changed text could be made to look like the catalogue text.
PROVENANCE = {"source_body", "source_version", "required"}


def _normalize(html):
    """Text of a clause body, blanks collapsed: a change of markup or spacing
    alone is not a deviation, a change of wording is."""
    text = _TAGS.sub(" ", str(html or ""))
    text = text.replace("&nbsp;", " ").replace("\xa0", " ")
    return " ".join(text.split())


class BfAgreementClauseLine(models.Model):
    """A clause as it stands in one agreement: a copy of the catalogue text,
    editable while the agreement is a draft, compared to its source."""

    _name = "bf.agreement.clause.line"
    _description = "Clause of an agreement"
    _order = "sequence, id"

    agreement_id = fields.Many2one(
        "bf.agreement", required=True, ondelete="cascade", index=True
    )
    sequence = fields.Integer(default=10)
    clause_id = fields.Many2one(
        "bf.agreement.clause",
        string="Catalogue clause",
        ondelete="set null",
        help="Empty for a clause written for this agreement only.",
    )
    heading = fields.Char()
    is_section = fields.Boolean(string="Section title")
    body_html = fields.Html(string="Text", sanitize=True)
    source_body = fields.Html(
        string="Catalogue text",
        sanitize=True,
        readonly=True,
        help="The catalogue text when the clause was loaded.",
    )
    source_version = fields.Char(readonly=True)
    required = fields.Boolean(readonly=True)
    is_overridden = fields.Boolean(
        string="Deviation",
        compute="_compute_is_overridden",
        store=True,
        help="The text differs from the catalogue text it was loaded from, or "
        "the clause was written for this agreement only.",
    )
    rendered_html = fields.Html(
        string="As printed", compute="_compute_rendered_html", sanitize=False
    )

    @api.depends("body_html", "source_body", "clause_id", "is_section")
    def _compute_is_overridden(self):
        for line in self:
            line.is_overridden = not line.is_section and (
                not line.clause_id
                or _normalize(line.body_html) != _normalize(line.source_body)
            )

    @api.depends("body_html", "agreement_id")
    def _compute_rendered_html(self):
        for line in self:
            line.rendered_html = (
                line.agreement_id._render_text(line.body_html)
                if line.agreement_id
                else Markup("")
            )

    @api.model_create_multi
    def create(self, vals_list):
        agreements = self.env["bf.agreement"].browse(
            {vals.get("agreement_id") for vals in vals_list if vals.get("agreement_id")}
        )
        agreements._check_editable(_("clauses"))
        if any(PROVENANCE.intersection(vals) for vals in vals_list):
            self._check_provenance()
        return super().create(vals_list)

    def write(self, vals):
        self.agreement_id._check_editable(_("clauses"))
        if PROVENANCE.intersection(vals):
            self._check_provenance()
        return super().write(vals)

    def unlink(self):
        self.agreement_id._check_editable(_("clauses"))
        required = self.filtered("required")
        # Loading the type again replaces every line, required ones included.
        if required and not is_internal(self):
            raise UserError(
                _(
                    "« %s » is required by the agreement type and cannot be "
                    "removed. Edit its text instead: the change will show as a "
                    "deviation.",
                    required[0].heading or required[0].clause_id.name,
                )
            )
        return super().unlink()

    def _check_provenance(self):
        if not is_internal(self):
            raise UserError(
                _(
                    "The catalogue text, its version and whether a clause is "
                    "required come from the agreement type: load the type again "
                    "to change them."
                )
            )

    def action_restore_catalogue_text(self):
        """Undo a deviation: put back the catalogue text the line was loaded from."""
        for line in self:
            if line.source_body:
                line.body_html = line.source_body
        return True
