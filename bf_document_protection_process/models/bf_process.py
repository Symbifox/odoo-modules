import base64

from odoo import SUPERUSER_ID, models
from odoo.exceptions import UserError
from odoo.http import request


class BfProcess(models.Model):
    _inherit = "bf.process"

    def _bf_doc_records(self):
        """What a PDF of this map carries: the map, and for a target process
        the current state it is drawn from (the delta view draws it, the
        deliverable's plan describes it). One protected mandate per PDF:
        ``_plan`` refuses a mix."""
        self.ensure_one()
        records = [self]
        if self.origine_id:
            records.append(self.origine_id)
        return records

    def _bf_doc_lock_pdf(self, content):
        """``content`` (a PDF of this map) protected by the « Process map »
        type when its mandate is protected; as it is otherwise."""
        self.ensure_one()
        plan = self.env["bf.document.protection"]._bf_process_plan(
            self._bf_doc_records()
        )
        if not plan:
            return content
        # The watermark speaks the deliverable's language, like the page, and
        # names who asked: the client portal reads the map as OdooBot
        # (``_document_check_access``), the request knows the visitor.
        env = self._livrable().env
        visitor = request and getattr(request, "env", None)
        if (
            env.uid == SUPERUSER_ID
            and visitor
            and visitor.uid not in (None, SUPERUSER_ID)
        ):
            env = env(user=visitor.uid, su=True)
        return env["bf.document.protection"]._protect(content, plan)

    def _telecharger(self, contenu, extension, mimetype, suffixe=""):
        """Every download button (map, level, workshop print, delta view,
        deliverable) goes through here: the PDF is locked before the
        attachment that serves it is written."""
        if mimetype == "application/pdf" or extension == "pdf":
            contenu = self._bf_doc_lock_pdf(contenu)
        return super()._telecharger(contenu, extension, mimetype, suffixe=suffixe)

    def exporter_pdf(self, diagrammes=None):
        """The map over RPC and on the client portal (bf_process_portal).

        ``diagrammes`` is the caller's: another map's levels would leave
        under this map's mandate (in clear, or under another client's
        password). Refused as soon as a mandate of the database is protected, archived mandates included."""
        projects = self.env["project.project"].sudo().with_context(active_test=False)
        if diagrammes is not None and projects.search_count(
            [("bf_doc_protected", "=", True)], limit=1
        ):
            raise UserError(
                self.env._(
                    "Some mandates are protected: a process map PDF is drawn from "
                    "its own levels only."
                )
            )
        contenu = super().exporter_pdf(diagrammes)
        locked = self._bf_doc_lock_pdf(base64.b64decode(contenu))
        return base64.b64encode(locked).decode("ascii")

    def exporter_document_pdf(self):
        """The deliverable over RPC."""
        contenu = super().exporter_document_pdf()
        locked = self._bf_doc_lock_pdf(base64.b64decode(contenu))
        return base64.b64encode(locked).decode("ascii")
