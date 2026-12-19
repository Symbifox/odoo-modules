from odoo import models


class MailActivity(models.Model):
    _inherit = "mail.activity"

    def _bf_insurance_activity_links(self):
        return super()._bf_insurance_activity_links() + [("fleet.vehicle", "bf_insurance_activity_id")]
