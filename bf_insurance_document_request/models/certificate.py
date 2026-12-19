from odoo import api, models


class BfInsuranceCertificate(models.Model):
    _inherit = "bf.insurance.certificate"

    @api.model_create_multi
    def create(self, vals_list):
        certs = super().create(vals_list)
        requests = self.env["bf.document.request"].sudo().search(
            [
                ("bf_insurance_certificate_request", "=", True),
                ("bf_insurance_activity_id", "!=", False),
                ("partner_id.commercial_partner_id", "in", certs.commercial_partner_id.ids),
                ("company_id", "in", certs.company_id.ids + [False]),
            ]
        )
        requests._bf_insurance_close_record()
        return certs

    def action_bf_insurance_ask_certificate(self):
        self.ensure_one()
        return self.env["bf.document.request"]._bf_insurance_prepare(self.partner_id)


class ResPartner(models.Model):
    _inherit = "res.partner"

    def action_bf_insurance_ask_certificate(self):
        self.ensure_one()
        return self.env["bf.document.request"]._bf_insurance_prepare(self)
