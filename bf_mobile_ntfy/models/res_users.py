# -*- coding: utf-8 -*-
"""Un usager archivé perd tout de suite les comptes ntfy de ses appareils
 : on n'attend pas la réconciliation de la nuit."""
from odoo import models


class ResUsers(models.Model):
    _inherit = "res.users"

    def write(self, vals):
        res = super().write(vals)
        if "active" in vals and not vals["active"]:
            self.env["sms.archive.mobile.device"].sudo().with_context(
                active_test=False).search([
                    ("user_id", "in", self.ids), ("ntfy_username", "!=", False),
                ])._bf_ntfy_release()
        return res
