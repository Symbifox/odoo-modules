from odoo import api, fields, models

from .website import normalize_path

DESCRIPTION_MIN, DESCRIPTION_MAX = 70, 165


class WebsiteSeoRouteDescription(models.Model):
    _name = "website.seo.route.description"
    _description = "Route Meta Description"
    _order = "website_id, path"
    _rec_name = "path"

    website_id = fields.Many2one("website", string="Website", required=True, ondelete="cascade",
                                 default=lambda self: self.env["website"].get_current_website())
    company_id = fields.Many2one(related="website_id.company_id", store=True)
    path = fields.Char(required=True,
                       help="Path of a page that has no SEO fields of its own, e.g. /terms or "
                            "/appointment. Pages built with the website editor and blog posts "
                            "keep their own description (Promote panel).")
    title = fields.Char(translate=True,
                        help="Page title shown in the browser tab, in search results and when the "
                             "page is shared, before the website name. Leave empty to keep the "
                             "title the page gives itself.")
    description = fields.Text(required=True, translate=True,
                              help="Meta description shown by search engines under the page "
                                   "title. Aim for 70 to 165 characters.")
    description_length = fields.Integer(compute="_compute_description_length", string="Length")
    length_warning = fields.Char(compute="_compute_description_length")

    _sql_constraints = [
        ("website_path_uniq", "unique(website_id, path)",
         "This path already has a description on this website."),
    ]

    @api.depends("description")
    def _compute_description_length(self):
        for line in self:
            n = len((line.description or "").strip())
            line.description_length = n
            if n and n < DESCRIPTION_MIN:
                line.length_warning = self.env._(
                    "Short: search engines may replace it (aim for %(min)s–%(max)s characters).",
                    min=DESCRIPTION_MIN, max=DESCRIPTION_MAX)
            elif n > DESCRIPTION_MAX:
                line.length_warning = self.env._(
                    "Long: search engines will cut it (aim for %(min)s–%(max)s characters).",
                    min=DESCRIPTION_MIN, max=DESCRIPTION_MAX)
            else:
                line.length_warning = False

    @api.model_create_multi
    def create(self, vals_list):
        for vals in vals_list:
            if "path" in vals:
                vals["path"] = normalize_path(vals["path"])
        return super().create(vals_list)

    def write(self, vals):
        if "path" in vals:
            vals["path"] = normalize_path(vals["path"])
        return super().write(vals)
