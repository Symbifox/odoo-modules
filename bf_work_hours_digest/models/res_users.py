from odoo import models


class ResUsers(models.Model):
    _inherit = "res.users"

    def _bf_work_forget(self, scopes):
        """Turning the hours off turns the digest section off with them."""
        res = super()._bf_work_forget(scopes)
        if "hours" in scopes:
            self.env["bf.work.digest"].sudo().search([("user_id", "=", self.id)]).unlink()
        return res
