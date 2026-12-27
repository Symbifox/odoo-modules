from unittest.mock import patch

from odoo.tests import TransactionCase, new_test_user, tagged

from .common import BASE, FakeWeb, basic_site, page, sitemap


class StubCrawler:
    def __init__(self, findings, partial=False, pages=10):
        self.findings = findings
        self.partial = partial
        self.stats = {"pages_read": pages, "internal_links_checked": 3,
                      "external_links_checked": 2, "external_links_unverifiable": 1}

    def run(self):
        return self.findings


def item(check, url, severity="advice", page_url=None):
    return {"check": check, "severity": severity, "url": url,
            "page_url": page_url or url, "detail": "detail of %s" % check}


@tagged("post_install", "-at_install")
class TestHealthCheck(TransactionCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.website = cls.env["website"].create({"name": "Health site", "domain": BASE})
        cls.manager = new_test_user(cls.env, "seo_manager", groups="base.group_user,website.group_website_designer")
        cls.website.seo_responsible_id = cls.manager
        cls.Run = cls.env["website.seo.check.run"]
        cls.Finding = cls.env["website.seo.finding"]
        cls.page = cls.env["website.page"].create({
            "name": "Health page", "url": "/health-page", "type": "qweb",
            "arch": "<t t-call='website.layout'/>", "website_id": cls.website.id})

    def run_with(self, findings, partial=False):
        run = self.Run.create({"website_id": self.website.id})
        with patch.object(type(self.Run), "_seo_crawler",
                          lambda s, deadline: StubCrawler(findings, partial)):
            run._seo_execute()
        return run

    def findings(self):
        return self.Finding.search([("website_id", "=", self.website.id)])

    def activities(self):
        return self.env["mail.activity"].search([
            ("res_model", "=", "website.seo.check.run"),
            ("res_id", "in", self.Run.search([("website_id", "=", self.website.id)]).ids)])

    # ------------------------------------------------------------ lifecycle
    def test_lifecycle(self):
        a = item("description_missing", BASE + "/a", "important")
        b = item("title_length", BASE + "/b")
        c = item("h1_count", BASE + "/c")
        run1 = self.run_with([a, b, c])
        self.assertEqual(run1.state, "done")
        self.assertEqual(len(self.findings()), 3)
        self.assertEqual(set(self.findings().mapped("state")), {"open"})
        fb = self.findings().filtered(lambda f: f.url == BASE + "/b")
        wizard = self.env["website.seo.finding.accept"].create(
            {"finding_ids": [(6, 0, fb.ids)], "reason": "Brand name on purpose"})
        wizard.action_confirm()
        self.assertEqual(fb.state, "accepted")

        # Second check: a seen again, b seen again (accepted), c gone.
        run2 = self.run_with([a, b])
        by_url = {f.url: f for f in self.findings()}
        self.assertEqual(by_url[BASE + "/a"].state, "open")
        self.assertEqual(by_url[BASE + "/a"].run_id, run2)
        self.assertEqual(by_url[BASE + "/b"].state, "accepted")
        self.assertEqual(by_url[BASE + "/b"].accept_reason, "Brand name on purpose")
        self.assertEqual(by_url[BASE + "/c"].state, "resolved")
        self.assertEqual((run2.resolved_count, run2.new_count, run2.accepted_count), (1, 0, 1))

        # Third check: c comes back, b disappears.
        self.run_with([a, c])
        by_url = {f.url: f for f in self.findings()}
        self.assertEqual(by_url[BASE + "/c"].state, "open", "a resolved finding that returns is visible again")
        self.assertEqual(by_url[BASE + "/b"].state, "resolved")
        self.assertEqual(len(self.findings()), 3, "one finding per key, never duplicated")

    def test_partial_check_resolves_nothing(self):
        self.run_with([item("h1_count", BASE + "/c")])
        run = self.run_with([], partial=True)
        self.assertEqual(run.state, "partial")
        self.assertEqual(self.findings().state, "open")

    def test_counters_and_record_link(self):
        run = self.run_with([
            item("title_missing", BASE + "/health-page", "blocking"),
            item("description_missing", BASE + "/en/health-page", "important"),
            item("dead_link_internal", BASE + "/nowhere", "important", page_url=BASE + "/health-page"),
            item("h1_count", BASE + "/unknown"),
        ])
        self.assertEqual((run.blocking_count, run.important_count, run.advice_count), (1, 2, 1))
        self.assertEqual((run.pages_read, run.links_checked, run.external_unverifiable), (10, 5, 1))
        linked = self.findings().filtered(lambda f: f.res_model == "website.page")
        self.assertEqual(len(linked), 3, "language prefix and dead-link source are resolved")
        self.assertEqual(set(linked.mapped("res_id")), {self.page.id})
        dead = self.findings().filtered(lambda f: f.check == "dead_link_internal")
        action = dead.action_open_record()
        self.assertEqual((action["res_model"], action["res_id"]), ("website.page", self.page.id))
        url = dead.action_open_page()["url"]
        self.assertIn("website_preview", url)
        self.assertIn("health-page", url)
        self.assertFalse(self.findings().filtered(lambda f: f.url.endswith("/unknown")).action_open_record())

    # ------------------------------------------------------------ activity
    def test_activity_created_once_then_updated(self):
        self.run_with([item("description_missing", BASE + "/a", "important"),
                       item("description_missing", BASE + "/b", "important"),
                       item("dead_link_internal", BASE + "/x", "important")])
        (activity,) = self.activities()
        self.assertEqual(activity.user_id, self.manager)
        self.assertIn("2", activity.summary)
        self.assertIn("1", activity.summary)
        self.run_with([item("description_missing", BASE + "/a", "important")])
        self.assertEqual(len(self.activities()), 1, "activities must not pile up")
        self.assertIn("1", self.activities().summary)

    def test_activity_summary_translated(self):
        self.env["res.lang"]._activate_lang("fr_CA")
        self.manager.lang = "fr_CA"
        self.run_with([item("description_missing", BASE + "/a", "important")])
        summary = self.activities().summary
        # The French catalogue ships with the module.
        self.assertEqual(summary, "1 pages sans description")

    def test_detail_written_in_the_website_language(self):
        from odoo.addons.bf_website_seo.models.seo_crawler import _lt
        self.env["res.lang"]._activate_lang("fr_CA")
        self.website.default_lang_id = self.env.ref("base.lang_fr_CA")
        self.run_with([dict(item("h1_count", BASE + "/c"), detail=_lt("%(n)s H1 (exactly one expected)", n=2))])
        self.assertEqual(self.findings().detail, "2 H1 (un seul attendu)")

    def test_no_activity_without_open_finding(self):
        self.run_with([item("h1_count", BASE + "/c")])
        self.assertEqual(len(self.activities()), 1)
        self.run_with([])
        self.assertFalse(self.activities(), "the previous activity is withdrawn")
        self.run_with([])
        self.assertFalse(self.activities())

    def test_accepted_findings_do_not_trigger_activity(self):
        self.run_with([item("h1_count", BASE + "/c")])
        self.env["website.seo.finding.accept"].create(
            {"finding_ids": [(6, 0, self.findings().ids)], "reason": "Fine"}).action_confirm()
        self.run_with([item("h1_count", BASE + "/c")])
        self.assertFalse(self.activities())

    def test_no_responsible_no_activity(self):
        self.website.seo_responsible_id = False
        self.run_with([item("h1_count", BASE + "/c")])
        self.assertFalse(self.activities())

    # ------------------------------------------------------------ cron
    def test_run_now_queues_and_triggers_without_crawling(self):
        cron = self.env.ref("bf_website_seo.ir_cron_seo_health")
        with patch.object(type(cron), "_trigger") as trigger, \
                patch.object(type(self.Run), "_seo_execute") as execute:
            self.website.with_user(self.manager).action_seo_run_now()
            self.website.with_user(self.manager).action_seo_run_now()
        self.assertTrue(trigger.called)
        self.assertFalse(execute.called, "no crawl inside the request")
        queued = self.Run.search([("website_id", "=", self.website.id), ("state", "=", "queued")])
        self.assertEqual(len(queued), 1, "one queued check per website at a time")

    def test_cron_runs_queued_and_due_websites(self):
        other = self.env["website"].create({"name": "Disabled", "seo_health_enabled": False})
        self.Run.search([]).unlink()
        queued = self.Run.create({"website_id": self.website.id, "trigger": "manual"})
        done = []
        with patch.object(type(self.Run), "_seo_execute", lambda s: done.append(s.website_id)):
            self.Run._cron_seo_health()
        self.assertIn(self.website, done)
        self.assertEqual(done.count(self.website), 1)
        self.assertNotIn(other, done)
        self.assertTrue(queued)

    def test_end_to_end_with_mocked_http(self):
        """The real crawler through the scheduled action, HTTP mocked."""
        url = BASE + "/health-page"
        routes = basic_site({BASE + "/sitemap.xml": sitemap([BASE + "/", url]),
                             url: page(description="", canonical=url, hreflang={"fr-CA": url})})
        self.website.write({"language_ids": [(6, 0, self.env.ref("base.lang_en").ids)],
                            "default_lang_id": self.env.ref("base.lang_en").id})
        run = self.Run.create({"website_id": self.website.id})
        web = FakeWeb(routes)
        with web.patch(), patch("time.sleep"):
            run._seo_execute()
        self.assertEqual(run.state, "done")
        finding = self.findings().filtered(lambda f: f.check == "description_missing")
        self.assertEqual(finding.res_model, "website.page")
        self.assertTrue(all(h.get("Accept-Language") for _m, _u, h in web.calls))
