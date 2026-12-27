import importlib.util
import json
from pathlib import Path

from odoo.tests import TransactionCase, tagged

LEGACY_EXCLUSIONS = "bf_website_seo.sitemap_exclusions"
LEGACY_DESCRIPTIONS = "bf_website_seo.descriptions_routes"


@tagged("post_install", "-at_install")
class TestMigration(TransactionCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.env["res.lang"]._activate_lang("fr_CA")
        cls.env["res.lang"]._activate_lang("en_CA")
        fr = cls.env.ref("base.lang_fr_CA")
        en = cls.env.ref("base.lang_en_CA")
        cls.website = cls.env["website"].create({
            "name": "Migrated site", "default_lang_id": fr.id,
            "language_ids": [(6, 0, (fr | en).ids)]})
        cls.params = cls.env["ir.config_parameter"].sudo()

    def _set_legacy(self):
        self.params.set_param(LEGACY_EXCLUSIONS, "/slides, /shop/,=/blog,=/temoignages")
        self.params.set_param(LEGACY_DESCRIPTIONS, json.dumps({
            "/terms": {"fr": "Conditions en français", "en": "Terms in English"},
            "/appointment/": {"fr": "Rendez-vous", "en": "Appointment"},
        }))

    def _lines(self, website):
        excl = self.env["website.seo.sitemap.exclusion"].search([("website_id", "=", website.id)])
        desc = self.env["website.seo.route.description"].search([("website_id", "=", website.id)])
        return excl, desc

    def _migrate_through_script(self):
        path = Path(__file__).parent.parent / "migrations" / "18.0.2.0.0" / "post-migrate.py"
        spec = importlib.util.spec_from_file_location("bf_website_seo_post_migrate", path)
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        module.migrate(self.env.cr, "18.0.1.2.0")
        self.env.invalidate_all()

    def test_parameters_become_lines_then_disappear(self):
        self._set_legacy()
        self._migrate_through_script()
        excl, desc = self._lines(self.website)
        self.assertEqual(sorted((e.path, e.scope) for e in excl), [
            ("/blog", "exact"), ("/shop", "prefix"), ("/slides", "prefix"), ("/temoignages", "exact")])
        terms = desc.filtered(lambda d: d.path == "/terms")
        self.assertEqual(terms.with_context(lang="fr_CA").description, "Conditions en français")
        self.assertEqual(terms.with_context(lang="en_CA").description, "Terms in English")
        # en_US holds the website default language text (the fallback).
        self.assertEqual(terms.with_context(lang="en_US").description, "Conditions en français")
        self.assertTrue(desc.filtered(lambda d: d.path == "/appointment"))
        self.assertFalse(self.params.get_param(LEGACY_EXCLUSIONS))
        self.assertFalse(self.params.search([("key", "in", (LEGACY_EXCLUSIONS, LEGACY_DESCRIPTIONS))]))

    def test_every_website_gets_the_lines(self):
        self._set_legacy()
        self._migrate_through_script()
        for website in self.env["website"].search([]):
            excl, desc = self._lines(website)
            # A migrated database may already carry other lines: check ours are there.
            self.assertTrue({"/slides", "/shop", "/blog", "/temoignages"} <= set(excl.mapped("path")),
                            website.name)
            self.assertTrue({"/terms", "/appointment"} <= set(desc.mapped("path")), website.name)

    def test_idempotent(self):
        self._set_legacy()
        self._migrate_through_script()
        first = [len(x) for x in self._lines(self.website)]
        # Run again without parameters, then again with the parameters back.
        self._migrate_through_script()
        self._set_legacy()
        self._migrate_through_script()
        self.assertEqual([len(x) for x in self._lines(self.website)], first)

    def test_unreadable_json_does_not_break(self):
        self.params.set_param(LEGACY_DESCRIPTIONS, "{not json")
        self._migrate_through_script()
        self.assertFalse(self._lines(self.website)[1])
        self.assertFalse(self.params.get_param(LEGACY_DESCRIPTIONS))

    def test_new_database_has_no_default(self):
        """No website-specific default ships with the module: empty lists."""
        excl, desc = self._lines(self.website)
        self.assertFalse(excl)
        self.assertFalse(desc)
        self.assertFalse(self.env.ref("bf_website_seo.param_sitemap_exclusions", raise_if_not_found=False))
