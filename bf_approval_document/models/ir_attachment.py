"""Le contenu des fichiers d'une version publiée et approuvée ne change plus."""
from odoo import models

CHAMPS_CONTENU = {"raw", "datas", "db_datas", "store_fname", "res_model",
                  "res_id", "type", "url"}


class IrAttachment(models.Model):
    _inherit = "ir.attachment"

    def _bf_versions_tenues(self):
        if not self:
            return self.env["project.document.version"]
        Version = self.env["project.document.version"].sudo()
        return Version.search(["|", ("attachment_id", "in", self.ids),
                               ("attachment_ids", "in", self.ids)])

    def write(self, vals):
        if not self.env.su and CHAMPS_CONTENU & set(vals):
            self._bf_versions_tenues()._bf_refuser_si_figee()
        return super().write(vals)

    def unlink(self):
        if not self.env.su:
            self._bf_versions_tenues()._bf_refuser_si_figee()
        return super().unlink()
