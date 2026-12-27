import time

import requests

from odoo.tests import TransactionCase, tagged

from odoo.addons.bf_website_seo.models.seo_crawler import SeoCrawler

from .common import BASE, FakeResponse, FakeWeb, basic_site, page, sitemap

LANGS = [("fr", "fr_CA"), ("en", "en_CA")]


@tagged("post_install", "-at_install")
class TestCrawler(TransactionCase):

    def crawl(self, routes, **kw):
        web = FakeWeb(routes)
        crawler = SeoCrawler(BASE, kw.pop("languages", LANGS), **kw)
        crawler.retry_delays = (0, 0)
        with web.patch():
            findings = crawler.run()
        return crawler, findings, web

    def checks(self, findings, url=None):
        return sorted({f["check"] for f in findings if url is None or f["url"] == url})

    def test_healthy_site_has_no_finding(self):
        crawler, findings, _web = self.crawl(basic_site())
        self.assertEqual(findings, [])
        self.assertEqual(crawler.stats["pages_read"], 2, "the /en page is reached through hreflang")

    def test_accept_language_follows_the_url(self):
        _c, _f, web = self.crawl(basic_site())
        sent = {url: h.get("Accept-Language") for _m, url, h in web.calls}
        self.assertTrue(sent[BASE + "/"].startswith("fr-CA"))
        self.assertTrue(sent[BASE + "/en"].startswith("en-CA"))

    def test_page_checks(self):
        url = BASE + "/bad"
        routes = basic_site({
            BASE + "/sitemap.xml": sitemap([BASE + "/", url]),
            url: page(title="Short", description="Too short", lang="en-CA", canonical=None,
                      h1=(), og=False, body='<img src="a.png"/><img src="b.png" alt=""/>'
                                            '<img src="http://x.test/c.png" alt="c"/>',
                      jsonld=["{not json"]),
        })
        _c, findings, _w = self.crawl(routes)
        self.assertEqual(self.checks(findings, url), sorted([
            "title_length", "description_length", "canonical_missing", "lang_mismatch",
            "h1_count", "img_missing_alt", "og_incomplete", "hreflang_missing",
            "mixed_content", "jsonld_invalid"]))
        alt = [f for f in findings if f["check"] == "img_missing_alt"][0]
        self.assertIn("1 image", str(alt["detail"]), 'alt="" is decorative and fine')

    def test_missing_title_and_description(self):
        url = BASE + "/empty"
        routes = basic_site({BASE + "/sitemap.xml": sitemap([BASE + "/", url]),
                             url: page(title="", description="", canonical=url,
                                       hreflang={"fr-CA": url})})
        _c, findings, _w = self.crawl(routes)
        self.assertIn("title_missing", self.checks(findings, url))
        self.assertIn("description_missing", self.checks(findings, url))
        sev = {f["check"]: f["severity"] for f in findings if f["url"] == url}
        self.assertEqual(sev["title_missing"], "blocking")
        self.assertEqual(sev["description_missing"], "important")

    def test_site_level_checks(self):
        routes = basic_site({
            BASE + "/robots.txt": "User-agent: *\nDisallow: /\n",
            "http://example.test/": FakeResponse("http://example.test/", 200, page()),
            "https://www.example.test/": FakeResponse("https://www.example.test/", 200, page()),
        })
        _c, findings, _w = self.crawl(routes)
        self.assertTrue({"robots_no_sitemap", "robots_disallow_all", "http_no_https",
                         "www_duplicate"} <= set(self.checks(findings)))

    def test_redirect_error_and_noindex_in_sitemap(self):
        moved, broken, hidden = BASE + "/moved", BASE + "/broken", BASE + "/hidden"
        routes = basic_site({
            BASE + "/sitemap.xml": sitemap([BASE + "/", moved, broken, hidden]),
            moved: FakeResponse(moved, 303, "", {"location": BASE + "/en/moved"}),
            broken: 404,
            hidden: page(canonical=hidden, hreflang={"fr-CA": hidden}).replace(
                "<head>", '<head><meta name="robots" content="noindex"/>'),
        })
        _c, findings, _w = self.crawl(routes)
        self.assertEqual(self.checks(findings, moved), ["sitemap_redirect"])
        self.assertEqual(self.checks(findings, broken), ["page_not_200"])
        self.assertEqual(self.checks(findings, hidden), ["noindex_in_sitemap"])

    def test_retry_on_transient_500(self):
        url = BASE + "/busy"
        ok = page(canonical=url, hreflang={"fr-CA": url})
        routes = basic_site({BASE + "/sitemap.xml": sitemap([BASE + "/", url]),
                             url: [500, requests.exceptions.ReadTimeout("slow"), ok]})
        _c, findings, web = self.crawl(routes)
        self.assertEqual(self.checks(findings, url), [])
        self.assertEqual(sum(1 for _m, u, _h in web.calls if u == url), 3)

    def test_persistent_500_is_reported(self):
        url = BASE + "/down"
        routes = basic_site({BASE + "/sitemap.xml": sitemap([BASE + "/", url]), url: 502})
        _c, findings, web = self.crawl(routes)
        self.assertEqual(self.checks(findings, url), ["page_not_200"])
        self.assertEqual(sum(1 for _m, u, _h in web.calls if u == url), 3, "two retries")

    def _linking_site(self, links):
        body = "".join(f'<a href="{href}">x</a>' for href in links)
        home = page(canonical=BASE + "/", hreflang={"fr-CA": BASE + "/"}, body=body,
                    jsonld=['{"@type": "Organization"}'])
        return {BASE + "/": home}

    def test_dead_internal_link_always_checked(self):
        routes = basic_site(pages=self._linking_site(["/nowhere", "/contact", "#top", "mailto:a@b.c"]))
        routes[BASE + "/contact"] = page()
        _c, findings, _w = self.crawl(routes, check_external=False)
        dead = [f for f in findings if f["check"] == "dead_link_internal"]
        self.assertEqual([f["url"] for f in dead], [BASE + "/nowhere"])
        self.assertEqual(dead[0]["page_url"], BASE + "/")
        self.assertEqual(dead[0]["severity"], "important")

    def test_internal_redirect_to_another_host_is_not_dead(self):
        routes = basic_site(pages=self._linking_site(["/r/short", "/moved", "/loop"]))
        routes.update({
            BASE + "/r/short": FakeResponse("s", 301, "", {"location": "https://elsewhere.test/form"}),
            "https://elsewhere.test/form": requests.exceptions.ConnectionError("unreachable"),
            BASE + "/moved": FakeResponse("m", 301, "", {"location": "/gone"}),
        })
        _c, findings, _w = self.crawl(routes, check_external=False)
        dead = sorted(f["url"] for f in findings if f["check"] == "dead_link_internal")
        self.assertEqual(dead, [BASE + "/loop", BASE + "/moved"], "/moved ends on a 404")

    def test_external_links_only_when_enabled(self):
        links = ["https://gone.test/x", "https://blocked.test/", "https://fine.test/",
                 "https://tls.test/", "https://slow.test/", "https://nohost.test/"]
        routes = basic_site(pages=self._linking_site(links))
        routes.update({
            "https://gone.test/x": 404,
            "https://blocked.test/": 403,
            "https://fine.test/": lambda method, headers: FakeResponse("f", 405 if method == "HEAD" else 200),
            "https://tls.test/": requests.exceptions.SSLError("bad certificate"),
            "https://slow.test/": requests.exceptions.ConnectTimeout("slow"),
            "https://nohost.test/": requests.exceptions.ConnectionError("Name or service not known"),
        })
        crawler, findings, web = self.crawl(dict(routes), check_external=False)
        self.assertFalse([f for f in findings if f["check"] == "dead_link_external"])
        self.assertFalse([u for _m, u, _h in web.calls if "gone.test" in u], "no request at all")

        crawler, findings, web = self.crawl(dict(routes), check_external=True)
        dead = sorted(f["url"] for f in findings if f["check"] == "dead_link_external")
        self.assertEqual(dead, ["https://gone.test/x", "https://nohost.test/"])
        self.assertEqual(crawler.stats["external_links_unverifiable"], 3, "403, TLS and timeout")
        self.assertEqual([m for m, u, _h in web.calls if u == "https://fine.test/"], ["HEAD", "GET"])

    def test_link_cache_one_request_per_target(self):
        a, b = BASE + "/a", BASE + "/b"
        body = '<a href="/target">x</a><a href="https://ext.test/">y</a>'
        routes = basic_site({
            BASE + "/sitemap.xml": sitemap([BASE + "/", a, b]),
            a: page(canonical=a, hreflang={"fr-CA": a}, body=body),
            b: page(canonical=b, hreflang={"fr-CA": b}, body=body),
            BASE + "/target": page(),
            "https://ext.test/": 200,
        })
        _c, _f, web = self.crawl(routes)
        self.assertEqual(sum(1 for _m, u, _h in web.calls if u == BASE + "/target"), 1)
        self.assertEqual(sum(1 for _m, u, _h in web.calls if u == "https://ext.test/"), 1)

    def test_duplicates_and_hreflang_reciprocity(self):
        a, b, en = BASE + "/a", BASE + "/b", BASE + "/en/a"
        routes = basic_site({
            BASE + "/sitemap.xml": sitemap([BASE + "/", a, b]),
            a: page(canonical=a, hreflang={"fr-CA": a, "en-CA": en},
                    title="Same title on two pages", description="Same description " * 5),
            b: page(canonical=b, hreflang={"fr-CA": b},
                    title="Same title on two pages", description="Same description " * 5),
            en: page(lang="en-CA", canonical=en, hreflang={"en-CA": en}),
        })
        _c, findings, _w = self.crawl(routes)
        self.assertIn("title_duplicate", self.checks(findings, a))
        self.assertIn("description_duplicate", self.checks(findings, b))
        self.assertIn("hreflang_not_reciprocal", self.checks(findings, a))

    def test_blog_post_checks(self):
        post = BASE + "/blog/news-1/completely-different-words-12"
        routes = basic_site({
            BASE + "/sitemap.xml": sitemap([BASE + "/", post]),
            post: page(canonical=post, hreflang={"fr-CA": post}, h1=("Odoo invoicing guide",),
                       body="<article>Few words here.</article>"),
        })
        _c, findings, _w = self.crawl(routes)
        self.assertEqual(self.checks(findings, post), sorted(
            ["jsonld_blog_missing", "blog_short", "blog_no_internal_link", "slug_mismatch"]))
        _c, findings, _w = self.crawl(routes, check_blog_jsonld=False)
        self.assertNotIn("jsonld_blog_missing", self.checks(findings, post))

    def test_homepage_organization_jsonld(self):
        routes = basic_site({BASE + "/": page(canonical=BASE + "/", hreflang={"fr-CA": BASE + "/"})})
        _c, findings, _w = self.crawl(routes)
        self.assertIn("jsonld_home_missing", self.checks(findings, BASE + "/"))
        _c, findings, _w = self.crawl(routes, check_organization=False)
        self.assertNotIn("jsonld_home_missing", self.checks(findings))

    def test_single_language_site_needs_no_hreflang(self):
        routes = basic_site({BASE + "/": page(canonical=BASE + "/", jsonld=['{"@type": "Organization"}'])})
        _c, findings, _w = self.crawl(routes, languages=[("fr", "fr_CA")])
        self.assertNotIn("hreflang_missing", self.checks(findings))

    def test_deadline_marks_the_run_partial(self):
        _c, _f, _w = self.crawl(basic_site())
        crawler, _f, _w = self.crawl(basic_site(), deadline=time.monotonic() - 1)
        self.assertTrue(crawler.partial)
