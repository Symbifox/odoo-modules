from odoo import _, api, models


class WorkCollector(models.AbstractModel):
    _inherit = "bf.work.collector"

    @api.model
    def _bf_notice_visibility(self):
        return super()._bf_notice_visibility() + [
            _("If you also choose to receive your working time in your daily digest (My choices), these figures "
              "leave Odoo: they are sent to your email address, through the mail server, and anyone who reads "
              "that mailbox reads them. Off until you turn it on, apart from these features."),
        ]
