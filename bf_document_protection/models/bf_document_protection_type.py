from odoo import api, fields, models
from odoo.exceptions import ValidationError

# The mandate's own records: the default type covers their reports. Any other
# report is protected only once a document type lists it: quotes, purchase
# orders and products also carry a project_id, and protecting them by
# surprise would break signatures and reach suppliers.
MANDATE_MODELS = ("project.project", "project.task")


class BfDocumentProtectionType(models.Model):
    _name = "bf.document.protection.type"
    _description = "Document type (protection profile)"
    _order = "sequence, id"

    name = fields.Char(required=True, translate=True)
    sequence = fields.Integer(default=10)
    active = fields.Boolean(default=True)
    is_default = fields.Boolean(
        string="Default type",
        copy=False,
        help="Covers the PDF reports of projects and tasks that no other type "
        "lists. Reports of other records are protected only when a type lists "
        "them.",
    )
    report_ids = fields.Many2many(
        "ir.actions.report",
        "bf_document_protection_type_report_rel",
        "type_id",
        "report_id",
        string="PDF reports",
        copy=False,
        domain=[("report_type", "=", "qweb-pdf")],
        help="Reports that produce documents of this type.",
    )
    mail_attachments = fields.Boolean(
        string="E-mail attachments",
        copy=False,
        help="Protects the PDFs attached to an e-mail sent from a project or a "
        "task of a protected mandate. Without such a type, the default type "
        "protects them.",
    )
    encrypt = fields.Boolean(
        string="Password",
        default=True,
        help="The PDF opens only with the mandate's password for this type.",
    )
    watermark = fields.Boolean(
        default=True,
        help="Every page carries the mandate, who printed it and when.",
    )
    allow_print = fields.Boolean(string="Printing allowed", default=True)
    allow_copy = fields.Boolean(
        string="Copying allowed",
        default=True,
        help="Selecting and copying text. Unticked, compliant PDF readers "
        "refuse it; others ignore the restriction.",
    )
    allow_modify = fields.Boolean(
        string="Modifying allowed",
        help="Editing, annotating, inserting or removing pages. Filling in "
        "form fields stays allowed.",
    )

    @api.constrains("is_default", "active")
    def _check_one_default(self):
        # active_test forced: the context of whoever writes must not decide.
        types = self.with_context(active_test=True)
        if types.search_count([("is_default", "=", True)]) > 1:
            raise ValidationError(
                self.env._("Only one document type can be the default.")
            )

    @api.constrains("mail_attachments", "active")
    def _check_one_mail_attachments_type(self):
        types = self.with_context(active_test=True)
        if types.search_count([("mail_attachments", "=", True)]) > 1:
            raise ValidationError(
                self.env._("Only one document type can protect e-mail attachments.")
            )

    @api.constrains("report_ids", "active")
    def _check_report_in_one_type(self):
        types = self.with_context(active_test=True)
        for doc_type in self:
            for report in doc_type.report_ids:
                if types.search_count([("report_ids", "in", report.id)]) > 1:
                    raise ValidationError(
                        self.env._(
                            "The report “%(report)s” already belongs to "
                            "another document type.",
                            report=report.name,
                        )
                    )

    @api.model
    def _for_report(self, report):
        """The active type of the documents ``report`` produces: the one that
        lists it, else the default type for a report on projects or tasks.
        Empty when none applies.

        🔴 active_test is forced: /report/pdf/... applies the context the
        browser sends, and an archived type must never be picked."""
        types = self.with_context(active_test=True)
        doc_type = types.search([("report_ids", "in", report.id)], limit=1)
        if doc_type or report.model not in MANDATE_MODELS:
            return doc_type
        return types.search([("is_default", "=", True)], limit=1)

    @api.model
    def _for_mail_attachments(self):
        """The active type of the PDFs attached to an e-mail of a mandate: the
        one marked for them, else the default type. Empty when none is left
        (the caller refuses rather than send in clear)."""
        types = self.with_context(active_test=True)
        return types.search([("mail_attachments", "=", True)], limit=1) or types.search(
            [("is_default", "=", True)], limit=1
        )

    def _needs_protection(self):
        self.ensure_one()
        return (
            self.encrypt
            or self.watermark
            or not (self.allow_print and self.allow_copy and self.allow_modify)
        )
