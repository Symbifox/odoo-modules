from unittest.mock import patch

from odoo.tests import TransactionCase, tagged

from odoo.addons.website.models.website import Website as WebsiteBase


@tagged("post_install", "-at_install")
class TestSitemapExclusions(TransactionCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.website = cls.env["website"].create({"name": "SEO test site"})
        cls.other = cls.env["website"].create({"name": "SEO other site"})
        cls.Exclusion = cls.env["website.seo.sitemap.exclusion"]

    def setUp(self):
        super().setUp()
        self.pages = [
            {"loc": "/"}, {"loc": "/shop"}, {"loc": "/shop/product-12"},
            {"loc": "/shopping-guide"}, {"loc": "/slides/course-1"},
            {"loc": "/blog/articles-2/post-3"},
        ]

    def _locs(self, website, query_string=None):
        with patch.object(WebsiteBase, "_enumerate_pages",
                          lambda s, query_string=None, force=False: iter(self.pages)):
            return [p["loc"] for p in website._enumerate_pages(query_string=query_string)]

    def _exclude(self, website, path, scope="prefix"):
        return self.Exclusion.create({"website_id": website.id, "path": path, "scope": scope})

    def test_prefix_excludes_sub_pages_not_homonyms(self):
        self._exclude(self.website, "/slides")
        self._exclude(self.website, " /shop/ ")
        # /shopping-guide starts like /shop without being one of its sub-pages.
        self.assertEqual(self._locs(self.website), ["/", "/shopping-guide", "/blog/articles-2/post-3"])

    def test_exact_excludes_only_the_path(self):
        self.pages.append({"loc": "/blog"})
        self._exclude(self.website, "/blog", "exact")
        self.assertEqual(self._locs(self.website), [p["loc"] for p in self.pages if p["loc"] != "/blog"])

    def test_rules_are_per_website(self):
        self._exclude(self.website, "/shop")
        self.assertEqual(len(self._locs(self.other)), len(self.pages))
        self.assertNotIn("/shop", self._locs(self.website))

    def test_link_editor_not_filtered(self):
        self._exclude(self.website, "/shop")
        self.assertEqual(len(self._locs(self.website, query_string="sho")), len(self.pages))

    def test_no_rule_standard_sitemap(self):
        self.assertEqual(len(self._locs(self.website)), len(self.pages))

    def test_path_is_normalized_and_unique(self):
        line = self._exclude(self.website, "shop/")
        self.assertEqual(line.path, "/shop")
        with self.assertRaises(Exception), self.cr.savepoint():
            self._exclude(self.website, "/shop")

    def _cache(self, website, suffix=""):
        return self.env["ir.attachment"].create({
            "name": f"/sitemap-{website.id}{suffix}.xml", "url": f"/sitemap-{website.id}{suffix}.xml",
            "type": "binary", "raw": b"<urlset/>", "mimetype": "application/xml"})

    def test_saving_an_exclusion_clears_this_website_cache_only(self):
        own = self._cache(self.website, "-a1b2c3d4") | self._cache(self.website, "-a1b2c3d4-2")
        other = self._cache(self.other, "-a1b2c3d4")
        line = self._exclude(self.website, "/shop")
        self.assertFalse(own.exists(), "create must clear the cached sitemap of the website")
        self.assertTrue(other.exists(), "another website's cache must stay")
        own = self._cache(self.website, "-a1b2c3d4")
        line.scope = "exact"
        self.assertFalse(own.exists(), "write must clear the cache")
        own = self._cache(self.website, "-a1b2c3d4")
        line.unlink()
        self.assertFalse(own.exists(), "unlink must clear the cache")
        self.assertTrue(other.exists())
