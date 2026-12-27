import json
import logging
import re

from markupsafe import Markup

from odoo import api, fields, models
from odoo.exceptions import AccessError
from odoo.http import request

_logger = logging.getLogger(__name__)

# Legacy system parameters (18.0.1.x), converted into per-website lines by the
# 18.0.2.0.0 migration, then removed.
LEGACY_PARAM_EXCLUSIONS = "bf_website_seo.sitemap_exclusions"
LEGACY_PARAM_DESCRIPTIONS = "bf_website_seo.descriptions_routes"

SOCIAL_FIELDS = ("social_linkedin", "social_facebook", "social_instagram", "social_youtube",
                 "social_twitter", "social_github", "social_tiktok")


def normalize_path(path):
    """'/shop/ ' -> '/shop'; 'shop' -> '/shop'; '' -> '/'."""
    path = (path or "").strip().split("?", 1)[0].split("#", 1)[0]
    if not path.startswith("/"):
        path = "/" + path
    return path.rstrip("/") or "/"


class Website(models.Model):
    _inherit = "website"

    seo_sitemap_exclusion_ids = fields.One2many(
        "website.seo.sitemap.exclusion", "website_id", string="Sitemap Exclusions")
    seo_route_description_ids = fields.One2many(
        "website.seo.route.description", "website_id", string="Route Descriptions")
    seo_jsonld_organization = fields.Boolean(
        string="Company Structured Data", default=True,
        help="Publish the company (name, logo, address, phone, social networks) and the "
             "website as JSON-LD structured data on the homepage.")
    seo_jsonld_blog = fields.Boolean(
        string="Blog Post Structured Data", default=True,
        help="Publish a BlogPosting JSON-LD block on every blog post.")
    seo_recaptcha_deferred = fields.Boolean(
        string="Deferred reCAPTCHA", default=False,
        help="Load reCAPTCHA only at the first interaction with a form (or when the form "
             "is sent) instead of on every page. Pages get lighter, but reCAPTCHA v3 "
             "observes the visitor for a shorter time before scoring: if legitimate "
             "submissions get rejected, lower the minimum score or turn this off.")
    seo_check_external_links = fields.Boolean(
        string="Check External Links", default=True,
        help="During the SEO health check, also check the links pointing to other "
             "websites. Sites that block robots are reported as not verifiable, "
             "not as dead.")
    seo_health_enabled = fields.Boolean(
        string="Monthly SEO Health Check", default=True,
        help="Include this website in the monthly SEO health check.")
    seo_responsible_id = fields.Many2one(
        "res.users", string="SEO Manager",
        domain=[("share", "=", False)],
        help="Receives a to-do activity summarizing the open findings after each "
             "SEO health check. No activity is created when this is empty.")
    seo_open_finding_count = fields.Integer(
        string="Open Findings", compute="_compute_seo_open_finding_count")

    def _compute_seo_open_finding_count(self):
        counts = {}
        if self.ids and self.env["website.seo.finding"].has_access("read"):
            groups = self.env["website.seo.finding"]._read_group(
                [("website_id", "in", self.ids), ("state", "=", "open")],
                ["website_id"], ["__count"])
            counts = {website.id: count for website, count in groups}
        for website in self:
            website.seo_open_finding_count = counts.get(website.id, 0)

    # ----------------------------------------------------------------- sitemap
    def _seo_sitemap_rules(self):
        """(prefixes, exact paths) excluded from this website's sitemap."""
        self.ensure_one()
        lines = self.env["website.seo.sitemap.exclusion"].sudo().search(
            [("website_id", "=", self.id)])
        prefixes = tuple(normalize_path(x.path) for x in lines if x.scope == "prefix")
        exacts = tuple(normalize_path(x.path) for x in lines if x.scope == "exact")
        return prefixes, exacts

    def _enumerate_pages(self, query_string=None, force=False):
        """Filter the sitemap ONLY.

        The /sitemap.xml controller calls this without `query_string`; the link
        editor passes one. A link to an excluded page must stay available in the
        link editor, so only the first case is filtered.
        """
        pages = super()._enumerate_pages(query_string=query_string, force=force)
        website = self[:1] or self.get_current_website()
        prefixes, exacts = website._seo_sitemap_rules() if query_string is None and website else ((), ())
        if not prefixes and not exacts:
            yield from pages
            return
        for page in pages:
            path = normalize_path(page.get("loc") or "")
            if path in exacts or any(
                    p == "/" or path == p or path.startswith(p + "/") for p in prefixes):
                continue
            yield page

    def _seo_clear_sitemap_cache(self):
        """Drop the cached sitemap attachments of these websites (12 h cache),
        so that a changed exclusion shows at the next /sitemap.xml."""
        attachments = self.env["ir.attachment"].sudo()
        for website in self:
            attachments |= attachments.search([
                ("type", "=", "binary"), "|",
                ("url", "=", "/sitemap-%d.xml" % website.id),
                ("url", "=like", "/sitemap-%d-%%.xml" % website.id)])
        attachments.unlink()

    # -------------------------------------------------------- route descriptions
    def _seo_route_line(self):
        """Route line of the current request's path on this website, or an
        empty recordset (sudo: public visitors cannot read the model)."""
        lines = self.env["website.seo.route.description"].sudo()
        if not request:
            return lines
        path = request.httprequest.path
        code = request.lang.url_code if request.lang else ""
        if code and (path == f"/{code}" or path.startswith(f"/{code}/")):
            path = path[len(code) + 1:] or "/"
        return lines.search(
            [("website_id", "=", self.id), ("path", "=", normalize_path(path))], limit=1)

    def _seo_route_description(self, lang):
        """Meta description of controller routes (/terms, /appointment...),
        which have no website_meta_description field. "" when none is set."""
        line = self._seo_route_line()
        return line and line.with_context(lang=lang or self.env.lang).description or ""

    def _seo_route_title(self, lang):
        """Title of a controller route, before " | website name". "" when none is set."""
        line = self._seo_route_line()
        return line and line.with_context(lang=lang or self.env.lang).title or ""

    def _seo_social_meta(self, website_meta, seo_object, title, meta_description):
        """Open Graph and Twitter cards that say what the page itself says.

        Odoo builds them from the record's own SEO fields only: a controller
        route (/terms, /appointment) gets the technical name of its template
        as og:title and no og:description at all. Without a title of its own
        on the record, the cards take the page's <title>; without a
        description, its meta description.
        """
        opengraph = website_meta.get("opengraph_meta")
        twitter = website_meta.get("twitter_meta")
        if not opengraph:
            return website_meta
        own_title = (seo_object and "website_meta_title" in seo_object
                     and seo_object.website_meta_title)
        if title and not own_title:
            opengraph["og:title"] = title
            if twitter is not None:
                twitter["twitter:title"] = title
        if meta_description and not opengraph.get("og:description"):
            opengraph["og:description"] = meta_description
            if twitter is not None:
                twitter.setdefault("twitter:description", meta_description)
        return website_meta

    # ------------------------------------------------------------------ JSON-LD
    def _seo_organization_ld(self, base):
        """The company publishing the website, read on the company record."""
        company = self.sudo().company_id.partner_id
        org = {"@type": "ProfessionalService", "@id": base + "/#org", "name": company.name,
               "url": base + "/", "logo": f"{base}/web/image/website/{self.id}/logo",
               "image": f"{base}/web/image/website/{self.id}/logo"}
        if company.phone:
            org["telephone"] = company.phone
        if company.email:
            org["email"] = company.email
        if company.city:
            address = {"@type": "PostalAddress", "streetAddress": company.street or None,
                       "addressLocality": company.city, "addressRegion": company.state_id.code or None,
                       "postalCode": company.zip or None, "addressCountry": company.country_id.code or None}
            org["address"] = {k: v for k, v in address.items() if v}
        links = [self.sudo()[f] for f in SOCIAL_FIELDS if f in self._fields and self.sudo()[f]]
        if links:
            org["sameAs"] = links
        return org

    def _seo_jsonld(self, main_object, url, lang):
        """JSON-LD block of the page, or "": homepage (company and website) and
        blog post (BlogPosting), each one behind its own website setting."""
        self.ensure_one()
        if not main_object:
            return ""
        base = self.get_base_url().rstrip("/")
        language = (lang or "").replace("_", "-") or None
        graph = []
        if (self.seo_jsonld_organization and main_object._name == "website.page"
                and main_object.url in ("/", self.homepage_url or "/")):
            graph = [self._seo_organization_ld(base),
                     {"@type": "WebSite", "@id": base + "/#site", "name": self.name, "url": url,
                      "inLanguage": language, "publisher": {"@id": base + "/#org"}}]
        elif self.seo_jsonld_blog and main_object._name == "blog.post":
            post = main_object.sudo()
            article = {"@type": "BlogPosting", "headline": (post.name or "")[:110],
                       "url": url, "mainEntityOfPage": url, "inLanguage": language,
                       "description": post.website_meta_description or post.subtitle or None,
                       "datePublished": post.post_date and post.post_date.isoformat() + "Z",
                       "author": post.author_id and {"@type": "Person", "name": post.author_id.name},
                       "publisher": {"@type": "Organization", "@id": base + "/#org",
                                     "name": self.sudo().company_id.name,
                                     "logo": f"{base}/web/image/website/{self.id}/logo"},
                       "isPartOf": post.blog_id and {"@type": "Blog", "name": post.blog_id.name}}
            background = (json.loads(post.cover_properties or "{}").get("background-image") or "")
            match = re.search(r"url\(['\"]?([^'\")]+)", background)
            if match:
                image = match.group(1)
                article["image"] = image if image.startswith("http") else base + image
            graph = [{k: v for k, v in article.items() if v}]
        if not graph:
            return ""
        text = json.dumps({"@context": "https://schema.org", "@graph": graph}, ensure_ascii=False)
        # Nothing in the block may close the <script> tag.
        text = text.replace("<", "\\u003c").replace(">", "\\u003e").replace("&", "\\u0026")
        return Markup(text)

    # --------------------------------------------------------------- health UI
    def _seo_check_designer(self):
        if not self.env.user.has_group("website.group_website_designer"):
            raise AccessError(self.env._("Only website designers can run the SEO health check."))

    def action_seo_run_now(self):
        """Queue a health check for these websites and wake the scheduled
        action up. The crawl never runs inside the HTTP request."""
        self._seo_check_designer()
        Run = self.env["website.seo.check.run"]
        for website in self:
            if not Run.search_count([("website_id", "=", website.id),
                                     ("state", "in", ("queued", "running"))]):
                Run.create({"website_id": website.id, "state": "queued", "trigger": "manual"})
        self.env.ref("bf_website_seo.ir_cron_seo_health").sudo()._trigger()
        return {
            "type": "ir.actions.client",
            "tag": "display_notification",
            "params": {
                "type": "info",
                "message": self.env._("The SEO health check is queued. Findings will appear "
                                      "in a few minutes."),
                "next": {"type": "ir.actions.act_window_close"},
            },
        }

    def action_seo_open_findings(self):
        self.ensure_one()
        action = self.env["ir.actions.act_window"]._for_xml_id(
            "bf_website_seo.action_website_seo_finding")
        action["domain"] = [("website_id", "=", self.id)]
        action["context"] = {"search_default_filter_open": 1, "search_default_group_severity": 1}
        return action

    def action_seo_open_settings(self):
        self.ensure_one()
        return {
            "type": "ir.actions.act_window",
            "res_model": "website",
            "res_id": self.id,
            "view_mode": "form",
            "views": [(self.env.ref("bf_website_seo.website_seo_settings_form").id, "form")],
            "target": "current",
            "name": self.env._("SEO Settings"),
        }

    # --------------------------------------------------------------- migration
    @api.model
    def _seo_migrate_legacy_params(self):
        """Turn the 18.0.1.x system parameters into per-website lines, then
        delete the parameters. Idempotent: existing lines are kept, and without
        parameters nothing happens.

        * bf_website_seo.sitemap_exclusions: comma separated prefixes, "=/x"
          for an exact path;
        * bf_website_seo.descriptions_routes: JSON {"/path": {"fr": ..., "en": ...}}.
        """
        params = self.env["ir.config_parameter"].sudo()
        websites = self.sudo().search([])
        raw = params.get_param(LEGACY_PARAM_EXCLUSIONS)
        Exclusion = self.env["website.seo.sitemap.exclusion"].sudo()
        if raw:
            for entry in (e.strip() for e in raw.split(",")):
                if not entry:
                    continue
                scope = "exact" if entry.startswith("=") else "prefix"
                path = normalize_path(entry.lstrip("="))
                for website in websites:
                    if not Exclusion.search_count([("website_id", "=", website.id), ("path", "=", path)]):
                        Exclusion.create({"website_id": website.id, "path": path, "scope": scope})
        raw = params.get_param(LEGACY_PARAM_DESCRIPTIONS)
        table = None
        if raw:
            try:
                table = json.loads(raw or "{}")
            except ValueError:
                _logger.warning("bf_website_seo: %s is not valid JSON, descriptions not migrated",
                                LEGACY_PARAM_DESCRIPTIONS)
        if isinstance(table, dict):
            Description = self.env["website.seo.route.description"].sudo()
            installed = {code for code, _name in self.env["res.lang"].get_installed()}
            for path, texts in table.items():
                if not isinstance(texts, dict):
                    continue
                path = normalize_path(path)
                for website in websites:
                    if Description.search_count([("website_id", "=", website.id), ("path", "=", path)]):
                        continue
                    default_code = website.default_lang_id.code or "en_US"
                    per_lang = {}
                    for code in installed:
                        text = texts.get(code) or texts.get(code[:2])
                        if text:
                            per_lang[code] = text
                    # en_US holds the source value: the text of the website's
                    # default language, which is what any untranslated
                    # language falls back to.
                    source = texts.get(default_code) or texts.get(default_code[:2]) \
                        or per_lang.get("en_US") or next(iter(texts.values()), "")
                    line = Description.with_context(lang="en_US").create(
                        {"website_id": website.id, "path": path, "description": source})
                    translations = {c: t for c, t in per_lang.items() if c != "en_US"}
                    if translations:
                        line.update_field_translations("description", translations)
        # Unlink through the ORM: it also drops the orphan ir.model.data of the
        # former data file (noupdate records are never cleaned by -u).
        legacy = params.search([("key", "in", (LEGACY_PARAM_EXCLUSIONS, LEGACY_PARAM_DESCRIPTIONS))])
        if legacy:
            legacy.unlink()
        websites._seo_clear_sitemap_cache()
