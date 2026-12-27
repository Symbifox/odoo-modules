import logging
import time

import odoo.modules.module
from collections import Counter
from datetime import timedelta

from odoo import api, fields, models
from odoo.exceptions import AccessError
from odoo.tools.translate import LazyGettext, LazyTranslate

from .seo_crawler import SeoCrawler

_logger = logging.getLogger(__name__)
_lt = LazyTranslate(__name__)

# A scheduled check is skipped when the website had one this recently: the
# cron may be woken up by "Run now" at any time.
MIN_DAYS_BETWEEN_SCHEDULED = 20
# Stay well under the worker's real-time limit.
TIME_BUDGET_SECONDS = 15 * 60
STALE_RUN_HOURS = 2

# One-line summary phrases, most useful first.
SUMMARY_PHRASES = [
    ("page_not_200", _lt("%s pages in error")),
    ("page_unreachable", _lt("%s unreachable pages")),
    ("title_missing", _lt("%s pages without title")),
    ("description_missing", _lt("%s pages without description")),
    ("dead_link_internal", _lt("%s dead internal links")),
    ("dead_link_external", _lt("%s dead external links")),
    ("canonical_missing", _lt("%s pages without canonical link")),
    ("hreflang_missing", _lt("%s pages without language alternates")),
    ("title_length", _lt("%s titles too short or too long")),
    ("description_length", _lt("%s descriptions too short or too long")),
    ("img_missing_alt", _lt("%s pages with images without alt text")),
    ("h1_count", _lt("%s pages without a single H1")),
]


class WebsiteSeoCheckRun(models.Model):
    _name = "website.seo.check.run"
    _description = "SEO Health Check"
    _inherit = ["mail.thread", "mail.activity.mixin"]
    _order = "create_date desc, id desc"

    name = fields.Char(compute="_compute_name")
    website_id = fields.Many2one("website", string="Website", required=True, ondelete="cascade",
                                 index=True)
    company_id = fields.Many2one(related="website_id.company_id", store=True)
    date = fields.Datetime(string="Date", readonly=True)
    duration = fields.Integer(string="Duration (s)", readonly=True)
    trigger = fields.Selection([("scheduled", "Scheduled"), ("manual", "Manual")],
                               default="scheduled", readonly=True)
    state = fields.Selection([
        ("queued", "Queued"),
        ("running", "Running"),
        ("done", "Done"),
        ("partial", "Partial"),
        ("failed", "Failed"),
    ], default="queued", required=True, readonly=True, tracking=True)
    error = fields.Text(readonly=True)
    pages_read = fields.Integer(readonly=True)
    links_checked = fields.Integer(string="Links Checked", readonly=True)
    external_unverifiable = fields.Integer(
        string="External Links Not Verifiable", readonly=True,
        help="Links to websites that refuse robots (401, 403, 429...) or answer too slowly. "
             "They are not reported as dead.")
    blocking_count = fields.Integer(string="Blocking", readonly=True)
    important_count = fields.Integer(string="Important", readonly=True)
    advice_count = fields.Integer(string="Advice", readonly=True)
    accepted_count = fields.Integer(string="Accepted", readonly=True)
    new_count = fields.Integer(string="New", readonly=True)
    resolved_count = fields.Integer(string="Resolved", readonly=True)
    summary = fields.Char(readonly=True)
    finding_ids = fields.One2many("website.seo.finding", "run_id", string="Findings")

    @api.depends("website_id", "date", "create_date")
    def _compute_name(self):
        for run in self:
            when = run.date or run.create_date
            run.name = "%s — %s" % (run.website_id.name or "",
                                    fields.Date.to_string(when) if when else "")

    # ------------------------------------------------------------ actions
    def action_run_now(self):
        if not self.env.user.has_group("website.group_website_designer"):
            raise AccessError(self.env._("Only website designers can run the SEO health check."))
        websites = self.website_id or self.env["website"].get_current_website()
        return websites.action_seo_run_now()

    def action_open_findings(self):
        self.ensure_one()
        return self.website_id.action_seo_open_findings()

    # ------------------------------------------------------------ cron
    @api.model
    def _cron_seo_health(self):
        """Monthly, and whenever "Run now" queued a check."""
        stale = fields.Datetime.now() - timedelta(hours=STALE_RUN_HOURS)
        self.search([("state", "=", "running"), ("write_date", "<", stale)]).write(
            {"state": "failed", "error": "Interrupted (worker time limit or restart)."})
        runs = self.search([("state", "=", "queued")], order="id")
        recent = fields.Datetime.now() - timedelta(days=MIN_DAYS_BETWEEN_SCHEDULED)
        for website in self.env["website"].search([("seo_health_enabled", "=", True)]):
            if website in runs.website_id:
                continue
            if self.search_count([("website_id", "=", website.id),
                                  ("state", "in", ("done", "partial", "running")),
                                  ("create_date", ">=", recent)]):
                continue
            runs |= self.create({"website_id": website.id, "state": "queued", "trigger": "scheduled"})
        for run in runs:
            run._seo_execute()
            self._seo_commit()

    def _seo_commit(self):
        if not odoo.modules.module.current_test:
            self.env.cr.commit()

    def _seo_crawler(self, deadline):
        """The crawler for this run's website (a hook for tests and overrides)."""
        website = self.website_id
        default = website.default_lang_id
        langs = [(default.url_code, default.code)] + [
            (lang.url_code, lang.code) for lang in website.language_ids if lang != default]
        return SeoCrawler(
            (website.domain or website.get_base_url() or "").rstrip("/"),
            langs,
            check_external=website.seo_check_external_links,
            check_organization=website.seo_jsonld_organization,
            check_blog_jsonld=website.seo_jsonld_blog,
            deadline=deadline,
        )

    def _seo_execute(self):
        self.ensure_one()
        started = time.monotonic()
        self.write({"state": "running", "date": fields.Datetime.now(), "error": False})
        self._seo_commit()
        crawler = self._seo_crawler(started + TIME_BUDGET_SECONDS)
        try:
            results = crawler.run()
        except Exception as exc:  # noqa: BLE001 - one broken website must not stop the others
            _logger.exception("SEO health check failed for website %s", self.website_id.id)
            self.write({"state": "failed", "error": str(exc)[:1000],
                        "duration": int(time.monotonic() - started)})
            return
        complete = not crawler.partial and crawler.stats.get("pages_read", 0) > 0
        new, resolved = self._seo_record_findings(results, resolve_missing=complete)
        self._seo_update_counters(new, resolved)
        self.write({
            "state": "done" if complete else "partial",
            "duration": int(time.monotonic() - started),
            "pages_read": crawler.stats.get("pages_read", 0),
            "links_checked": crawler.stats.get("internal_links_checked", 0)
            + crawler.stats.get("external_links_checked", 0),
            "external_unverifiable": crawler.stats.get("external_links_unverifiable", 0),
        })
        self._seo_notify()

    def _seo_record_findings(self, results, resolve_missing=True):
        """Lifecycle of the website's findings after a check.

        * seen again: stays open, or stays accepted (the reason is kept);
        * seen again after being resolved: open again;
        * not seen by a complete check: resolved.
        """
        Finding = self.env["website.seo.finding"].sudo()
        website = self.website_id
        now = fields.Datetime.now()
        existing = {f.key: f for f in Finding.search([("website_id", "=", website.id)])}
        seen, new = set(), 0
        for item in results:
            key = "%s|%s" % (item["check"], item["url"])
            if key in seen:
                continue
            seen.add(key)
            res_model, res_id = Finding._seo_find_record(website, item["page_url"])
            detail = item["detail"] or ""
            if isinstance(detail, LazyGettext):
                # Findings are shared: written in the website's default language.
                detail = detail._translate(website.default_lang_id.code or "en_US")
            vals = {"run_id": self.id, "last_seen": now, "detail": str(detail)[:500],
                    "severity": item["severity"], "page_url": item["page_url"],
                    "res_model": res_model, "res_id": res_id}
            finding = existing.get(key)
            if finding:
                if finding.state == "resolved":
                    vals["state"] = "open"
                finding.write(vals)
            else:
                vals.update({"website_id": website.id, "key": key, "check": item["check"],
                             "url": item["url"], "first_seen": now, "state": "open"})
                Finding.create(vals)
                new += 1
        resolved = 0
        if resolve_missing:
            gone = Finding.browse([f.id for k, f in existing.items()
                                   if k not in seen and f.state in ("open", "accepted")])
            gone.write({"state": "resolved"})
            resolved = len(gone)
        return new, resolved

    def _seo_update_counters(self, new, resolved):
        Finding = self.env["website.seo.finding"].sudo()
        groups = dict(((sev, state), count) for sev, state, count in Finding._read_group(
            [("website_id", "=", self.website_id.id), ("state", "in", ("open", "accepted"))],
            ["severity", "state"], ["__count"]))
        self.write({
            "blocking_count": groups.get(("blocking", "open"), 0),
            "important_count": groups.get(("important", "open"), 0),
            "advice_count": groups.get(("advice", "open"), 0),
            "accepted_count": sum(c for (_s, st), c in groups.items() if st == "accepted"),
            "new_count": new,
            "resolved_count": resolved,
        })

    def _seo_summary(self, lang):
        """'12 pages without description, 3 dead internal links' in `lang`."""
        env = self.with_context(lang=lang).env
        Finding = env["website.seo.finding"].sudo()
        counts = Counter(Finding.search([("website_id", "=", self.website_id.id),
                                         ("state", "=", "open")]).mapped("check"))
        parts = []
        for check, phrase in SUMMARY_PHRASES:
            if counts.get(check):
                parts.append(env._(phrase) % counts.pop(check))
        others = sum(counts.values())
        if others:
            parts.append(env._("%s other findings", others))
        return ", ".join(parts)

    def _seo_notify(self):
        """One to-do activity for the website SEO manager, never a pile of them."""
        activity_type = self.env.ref("mail.mail_activity_data_todo")
        website = self.website_id
        responsible = website.seo_responsible_id
        previous = self.env["mail.activity"].sudo().search([
            ("res_model", "=", self._name),
            ("res_id", "in", self.search([("website_id", "=", website.id)]).ids),
            ("activity_type_id", "=", activity_type.id),
            ("automated", "=", True),
        ])
        open_count = self.blocking_count + self.important_count + self.advice_count
        summary = self._seo_summary(responsible.lang or self.env.lang) if open_count else ""
        self.summary = summary
        if not open_count or not responsible:
            previous.unlink()
            return
        mine = previous.filtered(lambda a: a.res_id == self.id and a.user_id == responsible)[:1]
        (previous - mine).unlink()
        env = self.with_context(lang=responsible.lang).env
        note = env._("SEO health check of %(website)s: %(count)s open findings "
                     "(%(blocking)s blocking, %(important)s important, %(advice)s advice).",
                     website=website.name, count=open_count, blocking=self.blocking_count,
                     important=self.important_count, advice=self.advice_count)
        if mine:
            mine.write({"summary": summary[:250], "note": note})
        else:
            self.sudo().activity_schedule(
                activity_type_id=activity_type.id, user_id=responsible.id,
                summary=summary[:250], note=note, date_deadline=fields.Date.today())
