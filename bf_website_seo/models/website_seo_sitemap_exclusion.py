from odoo import api, fields, models

from .website import normalize_path


class WebsiteSeoSitemapExclusion(models.Model):
    _name = "website.seo.sitemap.exclusion"
    _description = "Sitemap Exclusion"
    _order = "website_id, path"
    _rec_name = "path"

    website_id = fields.Many2one("website", string="Website", required=True, ondelete="cascade",
                                 default=lambda self: self.env["website"].get_current_website())
    company_id = fields.Many2one(related="website_id.company_id", store=True)
    path = fields.Char(required=True,
                       help="Path of the page as it appears in the address bar, e.g. /shop.")
    scope = fields.Selection([
        ("prefix", "This path and its sub-pages"),
        ("exact", "This path only"),
    ], required=True, default="prefix",
        help="“This path and its sub-pages” excludes /shop and /shop/product-1, but not "
             "/shopping. “This path only” excludes /blog but keeps every blog post.")

    _sql_constraints = [
        ("website_path_uniq", "unique(website_id, path)",
         "This path is already excluded from the sitemap of this website."),
    ]

    @api.model_create_multi
    def create(self, vals_list):
        for vals in vals_list:
            if "path" in vals:
                vals["path"] = normalize_path(vals["path"])
        records = super().create(vals_list)
        records.website_id._seo_clear_sitemap_cache()
        return records

    def write(self, vals):
        if "path" in vals:
            vals["path"] = normalize_path(vals["path"])
        websites = self.website_id
        res = super().write(vals)
        (websites | self.website_id)._seo_clear_sitemap_cache()
        return res

    def unlink(self):
        websites = self.website_id
        res = super().unlink()
        websites._seo_clear_sitemap_cache()
        return res
