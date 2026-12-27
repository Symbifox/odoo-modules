import json
import re
from datetime import datetime, timedelta

from odoo.tests import HttpCase, tagged


def blocks(html):
    return [json.loads(b) for b in
            re.findall(r'<script type="application/ld\+json">(.*?)</script>', html, re.S)]


def home_blocks(case):
    """JSON-LD of the homepage, from the method the layout template calls.

    Not over HTTP: in test mode on a migrated database, rendering a website
    homepage may fail on an asset of another module (website_mass_mailing),
    while the live server renders it fine. The template itself is exercised
    over HTTP by the blog post tests below.
    """
    home = case.env["website.page"].search(
        [("url", "=", case.website.homepage_url), ("website_id", "=", case.website.id)])
    text = case.website._seo_jsonld(home, case.base_url() + "/", "fr_CA")
    return [json.loads(text)] if text else []


def served_website(case):
    """The website answering the test server: pinned by its domain, so that a
    website created by a test (lower sequence) cannot take over."""
    website = case.env["website"].search([], limit=1)
    website.domain = case.base_url()
    return website


@tagged("post_install", "-at_install")
class TestJsonLd(HttpCase):

    def setUp(self):
        super().setUp()
        # A website of its own, with Odoo's standard homepage: a migrated
        # database may carry a customized homepage that says nothing about us.
        self.website = self.env["website"].create({"name": "JSON-LD site", "sequence": 1})
        self.website.domain = self.base_url()
        self.env["website"].search([("id", "!=", self.website.id), ("domain", "=", self.base_url())]).domain = False
        # new_page() files the page under the CURRENT website: pinned here, or
        # on a fresh database the page lands on the default website.
        url = self.website.with_context(website_id=self.website.id).new_page(
            "JSON-LD home", add_menu=False)["url"]
        home = self.env["website.page"].search([("url", "=", url), ("website_id", "=", self.website.id)])
        home.is_published = True
        self.website.homepage_url = url

    def test_homepage_carries_company_and_website(self):
        self.website.company_id.partner_id.write({"city": "Montréal", "phone": "514 555-0100"})
        self.website.seo_jsonld_organization = True
        (block,) = home_blocks(self)
        types = [n["@type"] for n in block["@graph"]]
        self.assertEqual(types, ["ProfessionalService", "WebSite"])
        self.assertEqual(block["@graph"][0]["address"]["addressLocality"], "Montréal")

    def test_homepage_block_can_be_turned_off(self):
        self.website.seo_jsonld_organization = False
        self.assertEqual(home_blocks(self), [])

    def _post(self):
        blog = self.env["blog.blog"].create({"name": "Articles"})
        return self.env["blog.post"].create({
            "name": "A title </script><b>trapped</b>", "blog_id": blog.id,
            "website_id": self.website.id,
            "website_meta_description": "A description", "is_published": True,
            # The day before: the request compares with the start of the test
            # transaction, where a post dated "now" is in the future.
            "published_date": datetime.now() - timedelta(days=1)})

    def test_blog_post_carries_blogposting_without_tag_leak(self):
        if "blog.post" not in self.env:
            self.skipTest("website_blog not installed")
        self.website.seo_jsonld_blog = True
        post = self._post()
        (block,) = blocks(self.url_open(post.website_url).text)
        (article,) = block["@graph"]
        self.assertEqual(article["@type"], "BlogPosting")
        self.assertEqual(article["headline"], "A title </script><b>trapped</b>")
        self.assertEqual(article["description"], "A description")
        self.assertIn("datePublished", article)

    def test_blog_post_block_can_be_turned_off(self):
        if "blog.post" not in self.env:
            self.skipTest("website_blog not installed")
        self.website.seo_jsonld_blog = False
        self.assertEqual(blocks(self.url_open(self._post().website_url).text), [])

    def test_ordinary_page_without_block(self):
        page = self.env["website.page"].search(
            [("url", "not in", ("/", self.website.homepage_url or "/")),
             ("website_id", "in", (self.website.id, False)), ("is_published", "=", True)], limit=1)
        if page:
            self.assertEqual(blocks(self.url_open(page.url).text), [])


@tagged("post_install", "-at_install")
class TestRouteDescriptions(HttpCase):

    def setUp(self):
        super().setUp()
        self.website = served_website(self)
        page_url = self.website.new_page("SEO test", add_menu=False)["url"]
        self.page = self.env["website.page"].search(
            [("url", "=", page_url), ("website_id", "=", self.website.id)], limit=1)
        # Unpublished, the page answers 404 and any assertion would test the 404 page.
        self.page.is_published = True
        self.page.view_id.website_meta_description = False

    def _meta(self, path, lang):
        # A fresh request each time: the session would keep Odoo's
        # frontend_lang cookie and redirect the next language.
        self.opener.cookies.clear()
        r = self.opener.get(self.base_url() + path, headers={"Accept-Language": lang},
                            allow_redirects=False, timeout=30)
        self.assertEqual(r.status_code, 200, path)
        html = r.text
        m = re.search(r'<meta name="description" content="([^"]*)"', html)
        return m and m.group(1)

    def test_route_without_field_gets_its_description_per_language(self):
        langs = self.website.language_ids
        line = self.env["website.seo.route.description"].create({
            "website_id": self.website.id, "path": self.page.url,
            "description": "Default language text"})
        for lang in langs:
            line.with_context(lang=lang.code).description = "Text in %s" % lang.code
        for lang in langs:
            prefix = "" if lang == self.website.default_lang_id else "/" + lang.url_code
            self.assertEqual(self._meta(prefix + self.page.url, lang.code.replace("_", "-")),
                             "Text in %s" % lang.code)

    def test_page_description_wins(self):
        self.page.view_id.website_meta_description = "Page own description"
        self.env["website.seo.route.description"].create({
            "website_id": self.website.id, "path": self.page.url, "description": "Must not win " * 6})
        html = self.url_open(self.page.url).text
        self.assertIn("Page own description", html)
        self.assertNotIn("Must not win", html)

    def _head(self, path, lang):
        self.opener.cookies.clear()
        r = self.opener.get(self.base_url() + path, headers={"Accept-Language": lang},
                            allow_redirects=False, timeout=30)
        self.assertEqual(r.status_code, 200, path)
        html = r.text

        def meta(attr, key):
            m = re.search(r'<meta %s="%s" content="([^"]*)"' % (attr, re.escape(key)), html)
            return m and m.group(1)
        title = re.search(r"<title>([^<]*)</title>", html)
        return {"title": title and title.group(1),
                "og:title": meta("property", "og:title"),
                "og:description": meta("property", "og:description"),
                "twitter:title": meta("name", "twitter:title"),
                "twitter:description": meta("name", "twitter:description")}

    def test_route_title_and_sharing_cards_per_language(self):
        langs = self.website.language_ids
        line = self.env["website.seo.route.description"].create({
            "website_id": self.website.id, "path": self.page.url,
            "title": "Default title", "description": "Default language text"})
        for lang in langs:
            line.with_context(lang=lang.code).write({
                "title": "Title in %s" % lang.code, "description": "Text in %s" % lang.code})
        for lang in langs:
            prefix = "" if lang == self.website.default_lang_id else "/" + lang.url_code
            head = self._head(prefix + self.page.url, lang.code.replace("_", "-"))
            expected = "Title in %s | %s" % (lang.code, self.website.name)
            self.assertEqual(head["title"], expected)
            self.assertEqual(head["og:title"], expected)
            self.assertEqual(head["twitter:title"], expected)
            self.assertEqual(head["og:description"], "Text in %s" % lang.code)
            self.assertEqual(head["twitter:description"], "Text in %s" % lang.code)

    def test_page_title_wins_over_route_title(self):
        self.page.view_id.website_meta_title = "Page own title"
        self.env["website.seo.route.description"].create({
            "website_id": self.website.id, "path": self.page.url,
            "title": "Must not win", "description": "Route description " * 5})
        head = self._head(self.page.url, "fr-CA")
        self.assertEqual(head["title"], "Page own title")
        self.assertEqual(head["og:title"], "Page own title")

    def test_sharing_cards_without_route_line(self):
        """No route line: the cards still follow the page's title, and its own
        description when it has one."""
        self.page.view_id.website_meta_description = "Page own description, long enough " * 3
        head = self._head(self.page.url, "fr-CA")
        self.assertTrue(head["title"])
        self.assertEqual(head["og:title"], head["title"])
        self.assertEqual(head["og:description"], self.page.view_id.website_meta_description)

    def test_other_website_line_ignored(self):
        other = self.env["website"].create({"name": "Other", "domain": "http://other.example"})
        self.env["website.seo.route.description"].create({
            "website_id": other.id, "path": self.page.url, "description": "Other website"})
        r = self.url_open(self.page.url)
        self.assertEqual(r.status_code, 200)
        self.assertNotIn("Other website", r.text)
