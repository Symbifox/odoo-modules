import re

from odoo.tests import HttpCase, tagged


@tagged("post_install", "-at_install")
class TestBlogIndexH1(HttpCase):

    def setUp(self):
        super().setUp()
        self.website = self.env["website"].search([], limit=1)
        self.website.domain = self.base_url()
        self.blog = self.env["blog.blog"].create(
            {"name": "Blog for the H1 test", "website_id": self.website.id})
        self.cover = self.env.ref("website_blog.opt_blog_cover_post")
        self.cover.active = True

    def _h1s(self):
        r = self.url_open("/blog/%s" % self.blog.id)
        self.assertEqual(r.status_code, 200)
        return re.findall(r"<h1\b[^>]*>(.*?)</h1>", r.text, re.S)

    def test_blog_index_has_one_h1_with_the_blog_name(self):
        h1s = self._h1s()
        self.assertEqual(len(h1s), 1, h1s)
        self.assertIn("Blog for the H1 test", h1s[0])

    def test_website_specific_banner_keeps_the_h1(self):
        """A website that customised the banner in the editor works on its own
        copy of the view (copy-on-write): the H1 must follow it."""
        generic = self.env.ref("website_blog.opt_blog_cover_post_fullwidth_design")
        generic.with_context(website_id=self.website.id).write({"name": generic.name})
        self.assertTrue(self.env["ir.ui.view"].search(
            [("key", "=", generic.key), ("website_id", "=", self.website.id)]))
        h1s = self._h1s()
        self.assertEqual(len(h1s), 1, h1s)
        self.assertIn("Blog for the H1 test", h1s[0])
