from odoo import api, fields, models

from .pdf_tools import new_password


class BfDocumentPassword(models.Model):
    """A mandate's password for one document type, in place of the mandate's."""

    _name = "bf.document.password"
    _description = "Mandate password for a document type"
    _order = "project_id, type_id"

    project_id = fields.Many2one(
        "project.project",
        string="Mandate",
        required=True,
        ondelete="cascade",
        index=True,
    )
    type_id = fields.Many2one(
        "bf.document.protection.type", string="Document type", required=True, ondelete="cascade"
    )
    password = fields.Char(
        required=True, copy=False, default=lambda self: new_password()
    )

    _sql_constraints = [
        (
            "project_type_unique",
            "unique(project_id, type_id)",
            "A mandate has only one password per document type.",
        ),
    ]

    @api.constrains("password")
    def _check_password(self):
        for line in self:
            self.env["project.project"]._bf_check_doc_password(line.password)

    def action_renew(self):
        for line in self:
            line.password = new_password()
