from odoo import api, models


class BfDocumentProtection(models.AbstractModel):
    _inherit = "bf.document.protection"

    @api.model
    def _bf_distribution_records(self, distribution):
        """The records whose mandate a distribution's document follows: the
        distribution (its project) and its document (its project), those that
        have one. ``_plan`` refuses when they name two mandates, one of them
        protected."""
        distribution = distribution.sudo()
        records = [distribution, distribution.document_id]
        return [record for record in records if record and self._mandate_of(record)]
