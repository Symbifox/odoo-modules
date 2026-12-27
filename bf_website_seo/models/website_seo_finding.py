from urllib.parse import quote, urlsplit

from odoo import api, fields, models

from .seo_crawler import CHECKS, RE_BLOG_POST

SEVERITIES = [
    ("blocking", "Blocking"),
    ("important", "Important"),
    ("advice", "Advice"),
]

CHECK_LABELS = {
    "robots_missing": "robots.txt missing",
    "robots_no_sitemap": "robots.txt without sitemap",
    "robots_disallow_all": "robots.txt blocks everything",
    "http_no_https": "http does not redirect to https",
    "www_duplicate": "www duplicates the website",
    "sitemap_empty": "Sitemap empty",
    "sitemap_foreign_host": "Other host in the sitemap",
    "sitemap_redirect": "Redirected URL in the sitemap",
    "page_unreachable": "Page unreachable",
    "page_not_200": "Page in error",
    "noindex_in_sitemap": "Noindex page in the sitemap",
    "title_missing": "Missing title",
    "title_length": "Title length",
    "title_duplicate": "Duplicate title",
    "description_missing": "Missing description",
    "description_length": "Description length",
    "description_duplicate": "Duplicate description",
    "canonical_missing": "Missing canonical link",
    "canonical_other_host": "Canonical on another host",
    "canonical_other_page": "Canonical to another page",
    "lang_missing": "Missing page language",
    "lang_mismatch": "Wrong page language",
    "hreflang_missing": "Missing language alternates",
    "hreflang_not_reciprocal": "Language alternate not reciprocal",
    "h1_count": "H1 heading count",
    "img_missing_alt": "Images without alt text",
    "og_incomplete": "Incomplete social sharing tags",
    "mixed_content": "Mixed content (http)",
    "jsonld_invalid": "Unreadable structured data",
    "jsonld_home_missing": "No company structured data",
    "jsonld_blog_missing": "No blog post structured data",
    "blog_short": "Short blog post",
    "blog_no_internal_link": "Blog post without internal link",
    "slug_mismatch": "URL unrelated to the title",
    "dead_link_internal": "Dead internal link",
    "dead_link_external": "Dead external link",
}
assert set(CHECK_LABELS) == set(CHECKS)


class WebsiteSeoFinding(models.Model):
    _name = "website.seo.finding"
    _description = "SEO Finding"
    _order = "severity_rank, check, url"
    _rec_name = "url"

    website_id = fields.Many2one("website", string="Website", required=True, ondelete="cascade",
                                 index=True)
    company_id = fields.Many2one(related="website_id.company_id", store=True)
    run_id = fields.Many2one("website.seo.check.run", string="Last Seen In", ondelete="set null")
    key = fields.Char(required=True, index=True, readonly=True)
    url = fields.Char(string="URL", required=True, readonly=True)
    page_url = fields.Char(string="Page", readonly=True,
                           help="Page where the problem is. For a dead link, the first page "
                                "that links to it.")
    res_model = fields.Char(string="Record Model", readonly=True)
    res_id = fields.Many2oneReference(string="Record ID", model_field="res_model", readonly=True)
    record_name = fields.Char(compute="_compute_record_name", string="Record")
    check = fields.Selection(list(CHECK_LABELS.items()), required=True, readonly=True)
    severity = fields.Selection(SEVERITIES, required=True, readonly=True, group_expand=True)
    severity_rank = fields.Integer(compute="_compute_severity_rank", store=True)
    detail = fields.Char(readonly=True)
    state = fields.Selection([
        ("open", "Open"),
        ("accepted", "Accepted"),
        ("resolved", "Resolved"),
    ], default="open", required=True, readonly=True, index=True)
    accept_reason = fields.Text(string="Reason", readonly=True)
    accepted_by_id = fields.Many2one("res.users", string="Accepted By", readonly=True)
    accepted_date = fields.Datetime(string="Accepted On", readonly=True)
    first_seen = fields.Datetime(readonly=True)
    last_seen = fields.Datetime(readonly=True)

    _sql_constraints = [
        ("website_key_uniq", "unique(website_id, key)", "A finding is unique per website."),
    ]

    @api.depends("severity")
    def _compute_severity_rank(self):
        rank = {"blocking": 0, "important": 1, "advice": 2}
        for finding in self:
            finding.severity_rank = rank.get(finding.severity, 3)

    @api.depends("res_model", "res_id")
    def _compute_record_name(self):
        for finding in self:
            name = False
            if finding.res_model in self.env and finding.res_id:
                record = self.env[finding.res_model].browse(finding.res_id).exists()
                if record and record.has_access("read"):
                    name = record.display_name
            finding.record_name = name

    # ------------------------------------------------------------ linking
    @api.model
    def _seo_find_record(self, website, url):
        """(model, id) of the page or blog post behind a URL of the website."""
        path = urlsplit(url or "").path or "/"
        codes = [lang.url_code for lang in website.language_ids if lang.url_code]
        segments = path.split("/")
        if len(segments) > 1 and segments[1] in codes:
            path = "/" + "/".join(segments[2:])
        path = path.rstrip("/") or "/"
        match = RE_BLOG_POST.search(path)
        if match and "blog.post" in self.env:
            post = self.env["blog.post"].sudo().browse(int(match.group(1))).exists()
            if post:
                return "blog.post", post.id
        page = self.env["website.page"].sudo().search(
            [("url", "=", path), "|", ("website_id", "=", website.id), ("website_id", "=", False)],
            order="website_id", limit=1)
        if page:
            return "website.page", page.id
        return False, False

    # ------------------------------------------------------------ actions
    def action_open_page(self):
        """The page in the website preview (backend), where the editor and the
        Promote panel are one click away."""
        self.ensure_one()
        target = self.page_url or self.url
        parts = urlsplit(target)
        if parts.netloc and parts.netloc.removeprefix("www.") != urlsplit(
                self.website_id.domain or "").netloc.removeprefix("www."):
            return {"type": "ir.actions.act_url", "url": target, "target": "new"}
        path = parts.path or "/"
        if parts.query:
            path += "?" + parts.query
        return {
            "type": "ir.actions.act_url",
            "url": "/odoo/action-website.website_preview?website_id=%d&path=%s" % (
                self.website_id.id, quote(path, safe="")),
            "target": "self",
        }

    def action_open_record(self):
        self.ensure_one()
        if not (self.res_model and self.res_id):
            return False
        return {
            "type": "ir.actions.act_window",
            "res_model": self.res_model,
            "res_id": self.res_id,
            "view_mode": "form",
            "views": [(False, "form")],
            "target": "current",
        }

    def action_accept(self):
        return {
            "type": "ir.actions.act_window",
            "res_model": "website.seo.finding.accept",
            "view_mode": "form",
            "target": "new",
            "name": self.env._("Accept Findings"),
            "context": {"default_finding_ids": [fields.Command.set(self.ids)]},
        }

    def action_reopen(self):
        self.filtered(lambda f: f.state == "accepted").write({"state": "open"})
