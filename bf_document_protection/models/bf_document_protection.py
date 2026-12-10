from odoo import api, fields, models
from odoo.exceptions import UserError


class BfDocumentProtection(models.AbstractModel):
    """Which protection a document gets, and applying it to a PDF.

    The mandate of a record is the project itself, or the project its
    ``project_id`` field points to (tasks, quotes…). Which reports are
    protected is decided by the document types
    (``bf.document.protection.type._for_report``), not here."""

    _name = "bf.document.protection"
    _description = "Document protection"

    @api.model
    def _mandate_of(self, record):
        """The project ``record`` belongs to (read as superuser: whoever sends
        may see the record without seeing its project)."""
        record = record.sudo()
        if record._name == "project.project":
            return record
        field = record._fields.get("project_id")
        if (
            field is None
            or field.type != "many2one"
            or field.comodel_name != "project.project"
        ):
            return self.env["project.project"].sudo()
        return record.project_id

    @api.model
    def _plan(self, records, doc_type, required=False):
        """``(projects, doc_type, password)`` for producing ``records`` as one
        PDF of ``doc_type``, or ``None`` when no protection applies.

        Refused (fail closed), for a type that protects:
        - records of a protected mandate mixed with records of another
          mandate, protected or not, or with records that have none: one PDF
          carries one mandate's password and name, and nobody should receive
          a document under another client's password or name;
        - ``required`` (a report on projects or tasks) with no document type
          left to say how to protect a protected mandate."""
        mandates = [self._mandate_of(record) for record in records]
        protected = [m for m in mandates if m.bf_doc_protected]
        if not protected:
            return None
        if not doc_type:
            if required:
                raise UserError(
                    self.env._(
                        "This document belongs to a protected mandate, but no "
                        "document type says how to protect it (the default type "
                        "is archived or deleted). Ask a project administrator."
                    )
                )
            return None
        if not doc_type._needs_protection():
            return None
        projects = self.env["project.project"].sudo().union(*protected)
        if len(protected) != len(mandates) or len(projects) > 1:
            raise UserError(
                self.env._(
                    "These documents do not all belong to the same protected "
                    "mandate. Print them one mandate at a time."
                )
            )
        password = projects._bf_doc_password_for(doc_type) if doc_type.encrypt else ""
        return projects, doc_type, password

    @api.model
    def _watermark_lines(self, projects):
        now = fields.Datetime.context_timestamp(self, fields.Datetime.now())
        return [
            self.env._("Confidential"),
            ", ".join(projects.mapped("display_name")),
            self.env._(
                "Printed by %(user)s on %(date)s",
                user=self.env.user.name,
                date=now.strftime("%Y-%m-%d %H:%M"),
            ),
        ]

    @api.model
    def _protect(self, content, plan):
        """``content`` (PDF bytes) protected according to ``plan``."""
        from .pdf_tools import lock_pdf, stamp_pdf

        projects, doc_type, password = plan
        if doc_type.encrypt and not password:
            raise UserError(
                self.env._(
                    "This document must be protected by its mandate's password, "
                    "but the mandate has none. It was not produced."
                )
            )
        if doc_type.watermark:
            content = stamp_pdf(self.env, content, self._watermark_lines(projects))
        restricted = not (
            doc_type.allow_print and doc_type.allow_copy and doc_type.allow_modify
        )
        if doc_type.encrypt or restricted:
            content = lock_pdf(
                self.env,
                content,
                password if doc_type.encrypt else "",
                allow_print=doc_type.allow_print,
                allow_copy=doc_type.allow_copy,
                allow_modify=doc_type.allow_modify,
            )
        return content
