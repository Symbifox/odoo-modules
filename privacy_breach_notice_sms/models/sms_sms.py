from odoo import _, api, models
from odoo.exceptions import UserError

WATCHED = "privacy.breach.notice"


class SmsSms(models.Model):
    _inherit = "sms.sms"

    def _breach_refuse(self):
        if self.sudo().mail_message_id.filtered(lambda m: m.model == WATCHED and m.res_id) \
                and not self.env["mail.message"]._breach_register_actor_is_system():
            raise UserError(_("A breach notice is never sent by SMS: the "
                              "email to the designated address is the "
                              "record."))

    @api.model_create_multi
    def create(self, vals_list):
        sms = super().create(vals_list)
        sms._breach_refuse()
        return sms

    def write(self, vals):
        res = super().write(vals)
        if "mail_message_id" in vals:
            self._breach_refuse()
        return res
