from odoo import fields, models


class ResConfigSettings(models.TransientModel):
    _inherit = "res.config.settings"

    seo_jsonld_organization = fields.Boolean(related="website_id.seo_jsonld_organization", readonly=False)
    seo_jsonld_blog = fields.Boolean(related="website_id.seo_jsonld_blog", readonly=False)
    seo_recaptcha_deferred = fields.Boolean(related="website_id.seo_recaptcha_deferred", readonly=False)
    seo_check_external_links = fields.Boolean(related="website_id.seo_check_external_links", readonly=False)
    seo_health_enabled = fields.Boolean(related="website_id.seo_health_enabled", readonly=False)
    seo_responsible_id = fields.Many2one(related="website_id.seo_responsible_id", readonly=False)

    def action_seo_open_settings(self):
        return self.website_id.action_seo_open_settings()

    def action_seo_open_findings(self):
        return self.website_id.action_seo_open_findings()
