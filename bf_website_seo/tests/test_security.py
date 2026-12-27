from unittest.mock import patch

from odoo.exceptions import AccessError
from odoo.service.model import get_public_method
from odoo.tests import TransactionCase, new_test_user, tagged


@tagged("post_install", "-at_install")
class TestSecurity(TransactionCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.website = cls.env["website"].create({"name": "Secured site"})
        cls.designer = new_test_user(cls.env, "seo_designer",
                                     groups="base.group_user,website.group_website_designer")
        cls.editor = new_test_user(cls.env, "seo_editor",
                                   groups="base.group_user,website.group_website_restricted_editor")
        cls.check_run = cls.env["website.seo.check.run"].create({"website_id": cls.website.id, "state": "done"})
        cls.finding = cls.env["website.seo.finding"].create({
            "website_id": cls.website.id, "run_id": cls.check_run.id, "key": "h1_count|/x",
            "url": "/x", "check": "h1_count", "severity": "advice"})

    def test_designer_reads_runs_accepts_and_configures(self):
        env = self.env(user=self.designer)
        self.assertTrue(env["website.seo.finding"].search([("id", "=", self.finding.id)]))
        env["website.seo.finding.accept"].create(
            {"finding_ids": [(6, 0, self.finding.ids)], "reason": "Designed so"}).action_confirm()
        self.assertEqual(self.finding.state, "accepted")
        self.assertEqual(self.finding.accepted_by_id, self.designer)
        website = self.website.with_user(self.designer)
        website.write({"seo_check_external_links": False, "seo_recaptcha_deferred": True,
                       "seo_responsible_id": self.designer.id})
        env["website.seo.sitemap.exclusion"].create({"website_id": self.website.id, "path": "/shop"})
        env["website.seo.route.description"].create(
            {"website_id": self.website.id, "path": "/terms", "description": "x" * 100})
        with patch.object(type(self.env["ir.cron"]), "_trigger"):
            website.action_seo_run_now()

    def test_restricted_editor_gets_nothing(self):
        env = self.env(user=self.editor)
        for model in ("website.seo.finding", "website.seo.check.run",
                      "website.seo.sitemap.exclusion", "website.seo.route.description"):
            with self.assertRaises(AccessError, msg=model):
                env[model].search([])
        with self.assertRaises(AccessError):
            self.website.with_user(self.editor).action_seo_run_now()
        with self.assertRaises(AccessError):
            self.check_run.with_user(self.editor).action_run_now()
        with self.assertRaises(AccessError):
            self.website.with_user(self.editor).write({"seo_check_external_links": False})

    def test_crawl_methods_not_callable_over_rpc(self):
        private = {
            "website.seo.check.run": ["_cron_seo_health", "_seo_execute", "_seo_crawler",
                                      "_seo_record_findings", "_seo_notify", "_seo_update_counters"],
            "website": ["_seo_migrate_legacy_params", "_seo_clear_sitemap_cache",
                        "_seo_sitemap_rules", "_seo_route_description", "_seo_jsonld"],
            "website.seo.finding": ["_seo_find_record"],
        }
        for model, names in private.items():
            for name in names:
                self.assertTrue(hasattr(self.env[model], name), name)
                with self.assertRaises(AccessError, msg=name):
                    get_public_method(self.env[model], name)

    def test_public_actions_do_not_crawl(self):
        """The only public entry points queue a check; none of them runs one."""
        Run = type(self.env["website.seo.check.run"])
        with patch.object(Run, "_seo_execute") as execute, \
                patch.object(type(self.env["ir.cron"]), "_trigger"):
            self.check_run.with_user(self.designer).action_run_now()
            self.website.with_user(self.designer).action_seo_run_now()
        self.assertFalse(execute.called)
