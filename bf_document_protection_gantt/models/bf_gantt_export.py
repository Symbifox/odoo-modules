from odoo import api, models
from odoo.exceptions import UserError

# The records a timeline is drawn from (the « source » of its payload).
SOURCES = ("project.project", "bf.gantt.plan")


class BfGanttExport(models.AbstractModel):
    _inherit = "bf.gantt.export"

    @api.model
    def _bf_doc_source(self, payload):
        """The record ``payload`` was read from, as superuser, or ``None``."""
        source = (payload or {}).get("source") or {}
        model, res_id = source.get("model"), source.get("id")
        if (
            model not in SOURCES
            or not isinstance(res_id, int)
            or isinstance(res_id, bool)
        ):
            return None
        return self.env[model].sudo().browse(res_id).exists() or None

    @api.model
    def _bf_doc_timeline_plan(self, payload):
        """How the PDF of ``payload`` is protected, or ``None``. Raises when
        its mandate is protected and no document type is left, or when the
        payload does not say where it comes from while a mandate of this
        database is protected (it cannot be told whose it is)."""
        record = self._bf_doc_source(payload)
        if record is None:
            protected = (
                self.env["project.project"]
                .sudo()
                .with_context(active_test=False)
                .search_count([("bf_doc_protected", "=", True)], limit=1)
            )
            if protected:
                raise UserError(
                    self.env._(
                        "This timeline does not say which project or plan it comes "
                        "from, and some mandates are protected: its PDF was not "
                        "produced."
                    )
                )
            return None
        doc_type = self.env["bf.document.protection.type"].sudo()._for_timelines()
        return self.env["bf.document.protection"]._plan(record, doc_type, required=True)

    def _rendre(self, payload, format_, echelle="week", zoom=1.0):
        """Every timeline output goes through here (download, attachment,
        portal): the PDF of a protected mandate leaves locked by the
        « Timeline » type. The other formats are not PDFs: unchanged."""
        if format_ != "pdf":
            return super()._rendre(payload, format_, echelle=echelle, zoom=zoom)
        plan = self._bf_doc_timeline_plan(payload)
        contenu, mime, nom = super()._rendre(
            payload, format_, echelle=echelle, zoom=zoom
        )
        if plan:
            contenu = self.env["bf.document.protection"]._protect(contenu, plan)
        return contenu, mime, nom
