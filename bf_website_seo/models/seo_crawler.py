"""SEO health check: read a website like a search engine robot does.

Pure Python (requests + lxml), no ORM: the scheduled action gives it the
website facts, it returns findings. Threads only do HTTP and parsing.

Rules and thresholds follow the SEO audit used on Symbifox websites:

* title 25-65 characters, meta description 70-165 characters;
* alt="" marks a decorative image and is fine, only a MISSING alt is a finding;
* every request carries the language its URL promises (``Accept-Language``):
  without it, Odoo redirects a default-language URL to the visitor's language
  (303 to /en/...), and the check would measure the wrong page;
* Odoo answers transient 5xx when its workers are busy: a 5xx or a timeout is
  retried twice before it counts.
"""

import json
import logging
import re
import time
import unicodedata
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor
from http.cookiejar import DefaultCookiePolicy
from urllib.parse import urljoin, urlsplit, urlunsplit

import requests
from lxml import etree, html as lhtml

from odoo.tools.translate import LazyTranslate

_logger = logging.getLogger(__name__)
_lt = LazyTranslate(__name__)

TITLE_MIN, TITLE_MAX = 25, 65
DESCRIPTION_MIN, DESCRIPTION_MAX = 70, 165
BLOG_WORDS_MIN = 400
MAX_PAGES = 2000
MAX_INTERNAL_LINKS = 1500
MAX_EXTERNAL_LINKS = 500
TIMEOUT = 10
WORKERS = 3

# An Odoo blog post: /blog/<blog>/<slug>-<id>. Tag and pagination pages are not posts.
RE_BLOG_POST = re.compile(r"/blog/[^/]+/(?!tag/|page/)[^/]+-(\d+)/?$")

ORGANIZATION_TYPES = {"Organization", "LocalBusiness", "ProfessionalService", "Corporation",
                      "NGO", "EducationalOrganization", "GovernmentOrganization"}

# Status codes of sites that refuse robots: the link may be fine.
UNVERIFIABLE_CODES = {401, 403, 429, 999}

STOP_WORDS = set(
    "le la les de des du un une et ou en a au aux pour par sur dans avec sans ce ces "
    "son sa ses vos votre nos notre qui que quoi est sont pas plus the and or of to in "
    "for on with your our is are how what why".split()
)

# check -> severity
CHECKS = {
    "robots_missing": "blocking",
    "robots_no_sitemap": "important",
    "robots_disallow_all": "blocking",
    "http_no_https": "blocking",
    "www_duplicate": "important",
    "sitemap_empty": "blocking",
    "sitemap_foreign_host": "important",
    "sitemap_redirect": "important",
    "page_unreachable": "blocking",
    "page_not_200": "blocking",
    "noindex_in_sitemap": "blocking",
    "title_missing": "blocking",
    "title_length": "advice",
    "title_duplicate": "advice",
    "description_missing": "important",
    "description_length": "advice",
    "description_duplicate": "advice",
    "canonical_missing": "important",
    "canonical_other_host": "important",
    "canonical_other_page": "advice",
    "lang_missing": "important",
    "lang_mismatch": "important",
    "hreflang_missing": "important",
    "hreflang_not_reciprocal": "important",
    "h1_count": "advice",
    "img_missing_alt": "advice",
    "og_incomplete": "advice",
    "mixed_content": "important",
    "jsonld_invalid": "important",
    "jsonld_home_missing": "important",
    "jsonld_blog_missing": "advice",
    "blog_short": "advice",
    "blog_no_internal_link": "advice",
    "slug_mismatch": "advice",
    "dead_link_internal": "important",
    "dead_link_external": "important",
}


def normalize(url):
    """To compare a canonical with the URL: no fragment, no trailing slash."""
    p = urlsplit(url)
    path = re.sub(r"/index\.html$", "/", p.path).rstrip("/") or "/"
    return urlunsplit((p.scheme, p.netloc.lower(), path, p.query, ""))


def bare_host(host):
    return (host or "").lower().removeprefix("www.")


def words(text):
    t = unicodedata.normalize("NFKD", (text or "").lower())
    t = "".join(c for c in t if not unicodedata.combining(c))
    return [w for w in re.findall(r"[a-z0-9]+", t) if w not in STOP_WORDS and len(w) > 2]


class SeoCrawler:
    """One health check of one website.

    :param base: public root URL of the website (scheme + host)
    :param languages: [(url_code, iso_code)] of the website, default first;
        e.g. [("fr", "fr_CA"), ("en", "en_CA")]
    :param check_external: also check links to other hosts
    :param check_organization / check_blog_jsonld: the website publishes these
        JSON-LD blocks, so their absence is a finding
    :param deadline: time.monotonic() value after which no new page is read
    """

    retry_delays = (2, 5)

    def __init__(self, base, languages, check_external=True, check_organization=True,
                 check_blog_jsonld=True, deadline=None, user_agent=None):
        self.base = base.rstrip("/")
        self.host = urlsplit(self.base).netloc
        self.languages = languages or [("en", "en_US")]
        self.check_external = check_external
        self.check_organization = check_organization
        self.check_blog_jsonld = check_blog_jsonld
        self.deadline = deadline
        self.findings = []
        self.stats = defaultdict(int)
        self.partial = False
        self._cache = {}
        self.session = requests.Session()
        self.session.headers["User-Agent"] = user_agent or "Odoo-SEO-health-check/18.0"
        self.session.max_redirects = 10
        # No cookies: Odoo remembers the last language in `frontend_lang`, and
        # every default-language URL read after an /en/ page would redirect.
        self.session.cookies.set_policy(DefaultCookiePolicy(allowed_domains=[]))

    # ------------------------------------------------------------ utilities
    def finding(self, check, url, detail, page_url=None):
        self.findings.append({"check": check, "severity": CHECKS[check], "url": url,
                              "page_url": page_url or url, "detail": detail})

    def lang_of(self, url):
        """(url_code, iso_code) promised by the URL: /en/... -> English."""
        segments = [s for s in urlsplit(url).path.split("/") if s]
        first = segments[0] if segments else ""
        for code, iso in self.languages[1:]:
            if first == code:
                return code, iso
        return self.languages[0]

    def accept_language(self, url):
        iso = self.lang_of(url)[1]
        tag = iso.replace("_", "-")
        return f"{tag},{tag.split('-')[0]};q=0.9"

    def expired(self):
        if self.deadline and time.monotonic() > self.deadline:
            self.partial = True
            return True
        return False

    def is_internal(self, url):
        return bare_host(urlsplit(url).netloc) == bare_host(self.host)

    def get(self, url, follow=False, method="GET"):
        """Response, or the exception. A 5xx or a timeout is retried twice."""
        result = None
        for attempt in range(len(self.retry_delays) + 1):
            try:
                result = self.session.request(
                    method, url, headers={"Accept-Language": self.accept_language(url)},
                    allow_redirects=follow, timeout=TIMEOUT)
            except requests.exceptions.SSLError as exc:
                return exc
            except requests.exceptions.Timeout as exc:
                result = exc
            except requests.exceptions.RequestException as exc:
                return exc
            if not isinstance(result, Exception) and result.status_code < 500:
                return result
            if attempt < len(self.retry_delays):
                time.sleep(self.retry_delays[attempt])
        return result

    # ------------------------------------------------------------ site level
    def read_sitemap(self, url, depth=0):
        r = self.get(url, follow=True)
        if isinstance(r, Exception) or r.status_code != 200:
            return []
        try:
            tree = etree.fromstring(r.content)
        except etree.XMLSyntaxError:
            return []
        ns = {"s": "http://www.sitemaps.org/schemas/sitemap/0.9"}
        if tree.tag.endswith("sitemapindex") and depth < 2:
            urls = []
            for loc in tree.xpath("//s:sitemap/s:loc/text()", namespaces=ns):
                urls += self.read_sitemap(loc.strip(), depth + 1)
            return urls
        return [u.strip() for u in tree.xpath("//s:url/s:loc/text()", namespaces=ns)]

    def check_site(self):
        base = self.base
        r = self.get(f"{base}/robots.txt")
        if isinstance(r, Exception) or r.status_code != 200:
            self.finding("robots_missing", f"{base}/robots.txt", _lt("robots.txt does not answer 200"))
            sitemaps = [f"{base}/sitemap.xml"]
        else:
            sitemaps = re.findall(r"(?im)^\s*sitemap:\s*(\S+)", r.text) or [f"{base}/sitemap.xml"]
            if not re.search(r"(?im)^\s*sitemap:", r.text):
                self.finding("robots_no_sitemap", f"{base}/robots.txt",
                             _lt("robots.txt does not declare a Sitemap: line"))
            if re.search(r"(?im)^\s*disallow:\s*/\s*$", r.text):
                self.finding("robots_disallow_all", f"{base}/robots.txt",
                             _lt("“Disallow: /” closes the whole website to robots"))

        if base.startswith("https://"):
            r = self.get(f"http://{self.host}/")
            if not isinstance(r, Exception) and not (
                    r.is_redirect and r.headers.get("location", "").startswith("https://")):
                self.finding("http_no_https", f"http://{self.host}/",
                             _lt("http does not redirect to https (code %(code)s)", code=r.status_code))
            if not self.host.startswith("www."):
                r = self.get(f"https://www.{self.host}/")
                if not isinstance(r, Exception) and r.status_code == 200:
                    self.finding("www_duplicate", f"https://www.{self.host}/",
                                 _lt("%(www)s serves the website (200) instead of redirecting to %(host)s",
                                     www="www." + self.host, host=self.host))

        urls = []
        for sitemap in sitemaps:
            urls += self.read_sitemap(sitemap)
        urls = list(dict.fromkeys(urls))
        self.stats["sitemap_urls"] = len(urls)
        if not urls:
            self.finding("sitemap_empty", sitemaps[0], _lt("sitemap missing, unreadable or empty"))
        for u in urls:
            if not self.is_internal(u):
                self.finding("sitemap_foreign_host", u, _lt("URL of another host in the sitemap"))
        # The homepage is always checked, even if the sitemap forgets it.
        if normalize(base + "/") not in {normalize(u) for u in urls}:
            urls.insert(0, base + "/")
        return urls[:MAX_PAGES]

    # ------------------------------------------------------------ page level
    def analyze_page(self, url):
        if self.expired():
            return None
        r = self.get(url)
        if isinstance(r, Exception):
            self.finding("page_unreachable", url, _lt("no answer: %(error)s", error=str(r)[:200]))
            return None
        if r.is_redirect:
            self.finding("sitemap_redirect", url,
                         _lt("%(code)s to %(location)s: the sitemap should give the final URL",
                             code=r.status_code, location=r.headers.get("location")))
            return None
        if r.status_code != 200:
            self.finding("page_not_200", url, _lt("code %(code)s", code=r.status_code))
            return None
        if "html" not in r.headers.get("content-type", ""):
            return None
        try:
            doc = lhtml.fromstring(r.content)
        except (etree.ParserError, ValueError):
            return None

        def texts(xp):
            return [x.strip() for x in doc.xpath(xp) if isinstance(x, str)]

        def first(xp):
            return (texts(xp) or [""])[0]

        page = {
            "url": url,
            "title": " ".join(first("//title/text()").split()),
            "description": first("//meta[@name='description']/@content"),
            "canonical": first("//link[@rel='canonical']/@href"),
            "lang": first("/html/@lang"),
            "robots": first("//meta[@name='robots']/@content").lower(),
            "h1": [" ".join(h.text_content().split()) for h in doc.xpath("//h1")],
            "hreflang": {a.get("hreflang"): a.get("href")
                         for a in doc.xpath("//link[@rel='alternate'][@hreflang]")},
            "og": {m.get("property"): m.get("content")
                   for m in doc.xpath("//meta[starts-with(@property,'og:')]")},
            # alt="" is the right mark of a decorative image: only a MISSING alt counts.
            "imgs_no_alt": len(doc.xpath("//img[not(@alt)][not(@role='presentation')]"
                                         "[not(@aria-hidden='true')]")),
            "jsonld": [],
            "jsonld_invalid": 0,
            "links": set(),
            "external": set(),
            "mixed": len(doc.xpath("//img[starts-with(@src,'http://')] | "
                                   "//script[starts-with(@src,'http://')] | "
                                   "//link[@rel='stylesheet'][starts-with(@href,'http://')]")),
            "blog_post": bool(RE_BLOG_POST.search(urlsplit(url).path)),
        }
        for block in doc.xpath("//script[@type='application/ld+json']/text()"):
            try:
                data = json.loads(block)
            except ValueError:
                page["jsonld_invalid"] += 1
                continue
            items = data if isinstance(data, list) else data.get("@graph", [data]) \
                if isinstance(data, dict) else []
            for item in items:
                kind = item.get("@type") if isinstance(item, dict) else None
                page["jsonld"] += kind if isinstance(kind, list) else [kind] if kind else []
        for href in doc.xpath("//a[@href]/@href"):
            href = (href or "").strip()
            if not href or href.startswith(("#", "mailto:", "tel:", "javascript:", "sms:")):
                continue
            target = urljoin(url, href.split("#")[0])
            p = urlsplit(target)
            if p.scheme not in ("http", "https"):
                continue
            if self.is_internal(target):
                page["links"].add(target)
            else:
                page["external"].add(target)
        if page["blog_post"]:
            body = doc.xpath("//*[contains(@class,'o_wblog_post_content_field')]") or \
                doc.xpath("//*[@id='o_wblog_post_content']") or doc.xpath("//article")
            page["words"] = len((body[0].text_content() if body else "").split())
            page["post_links"] = sum(1 for link in page["links"]
                                     if RE_BLOG_POST.search(urlsplit(link).path)
                                     and normalize(link) != normalize(url))
        return page

    def check_page(self, p):
        u = p["url"]
        expected = self.lang_of(u)[1].split("_")[0].lower()

        if "noindex" in p["robots"]:
            self.finding("noindex_in_sitemap", u, _lt("noindex page declared in the sitemap"))

        n = len(p["title"])
        if not n:
            self.finding("title_missing", u, _lt("no <title>"))
        elif n < TITLE_MIN or n > TITLE_MAX:
            self.finding("title_length", u,
                         _lt("%(n)s characters (aim for %(min)s–%(max)s): “%(text)s”",
                             n=n, min=TITLE_MIN, max=TITLE_MAX, text=p["title"]))

        n = len(p["description"])
        if not n:
            self.finding("description_missing", u, _lt("no meta description"))
        elif n < DESCRIPTION_MIN or n > DESCRIPTION_MAX:
            self.finding("description_length", u,
                         _lt("%(n)s characters (aim for %(min)s–%(max)s)",
                             n=n, min=DESCRIPTION_MIN, max=DESCRIPTION_MAX))

        if not p["canonical"]:
            self.finding("canonical_missing", u, _lt("no rel=canonical"))
        else:
            c = urlsplit(p["canonical"])
            if c.netloc.lower() != urlsplit(u).netloc.lower():
                self.finding("canonical_other_host", u,
                             _lt("canonical on %(canonical)s, page served on %(page)s",
                                 canonical=c.netloc, page=urlsplit(u).netloc))
            elif normalize(p["canonical"]) != normalize(u):
                self.finding("canonical_other_page", u, _lt("canonical → %(url)s", url=p["canonical"]))

        if not p["lang"]:
            self.finding("lang_missing", u, _lt("<html> without lang attribute"))
        elif not p["lang"].lower().startswith(expected):
            self.finding("lang_mismatch", u, _lt("lang=%(lang)s on a “%(expected)s” URL", lang=p["lang"], expected=expected))

        if len(p["h1"]) != 1:
            self.finding("h1_count", u, _lt("%(n)s H1 (exactly one expected)", n=len(p["h1"])))
        if p["imgs_no_alt"]:
            self.finding("img_missing_alt", u, _lt("%(n)s image(s) without alt attribute", n=p["imgs_no_alt"]))
        for prop in ("og:title", "og:description", "og:image"):
            if not p["og"].get(prop):
                self.finding("og_incomplete", u, _lt("%(tag)s missing", tag=prop))
                break
        if len(self.languages) > 1 and not p["hreflang"]:
            self.finding("hreflang_missing", u, _lt("no alternate language declared (hreflang)"))
        if p["mixed"]:
            self.finding("mixed_content", u, _lt("%(n)s resource(s) loaded over http://", n=p["mixed"]))
        if p["jsonld_invalid"]:
            self.finding("jsonld_invalid", u, _lt("%(n)s unreadable JSON-LD block(s)", n=p["jsonld_invalid"]))

        if p["blog_post"]:
            self.stats["blog_posts"] += 1
            if self.check_blog_jsonld and not {"BlogPosting", "Article"} & set(p["jsonld"]):
                self.finding("jsonld_blog_missing", u, _lt("no BlogPosting/Article JSON-LD"))
            if p.get("words", 0) < BLOG_WORDS_MIN:
                self.finding("blog_short", u, _lt("%(n)s words in the body (aim for %(min)s or more)",
                                                  n=p.get("words", 0), min=BLOG_WORDS_MIN))
            if not p.get("post_links"):
                self.finding("blog_no_internal_link", u, _lt("no link to another blog post"))
            slug = urlsplit(u).path.rstrip("/").rsplit("/", 1)[-1]
            heading = p["h1"][0] if p["h1"] else p["title"]
            slug_words, title_words = set(words(re.sub(r"-\d+$", "", slug))), set(words(heading))
            if slug_words and title_words and len(slug_words & title_words) / len(slug_words) < 0.3:
                self.finding("slug_mismatch", u,
                             _lt("the URL shares almost no word with the title “%(title)s”", title=heading))

    def check_together(self, pages):
        """What only shows when comparing pages with each other."""
        by_url = {normalize(p["url"]): p for p in pages}

        for field, check in (("title", "title_duplicate"), ("description", "description_duplicate")):
            groups = defaultdict(list)
            for p in pages:
                if p[field]:
                    groups[p[field]].append(p["url"])
            for value, urls in groups.items():
                if len(urls) > 1:
                    for u in urls:
                        self.finding(check, u, _lt("shared by %(n)s pages: “%(text)s”", n=len(urls), text=value[:80]))

        # Reciprocal hreflang: if A names B as its alternate, B must point back to A.
        for p in pages:
            me = normalize(p["url"])
            for lang, href in p["hreflang"].items():
                if lang == "x-default" or not href or normalize(href) == me:
                    continue
                other = by_url.get(normalize(href))
                if other is None:
                    continue
                if me not in {normalize(h) for h in other["hreflang"].values() if h}:
                    self.finding("hreflang_not_reciprocal", p["url"],
                                 _lt("%(lang)s → %(url)s, which does not point back here", lang=lang, url=href))

        home = by_url.get(normalize(self.base + "/"))
        if self.check_organization and home is not None \
                and not set(home["jsonld"]) & ORGANIZATION_TYPES:
            self.finding("jsonld_home_missing", home["url"],
                         _lt("no organization JSON-LD (Organization, LocalBusiness...) on the homepage"))

        # Dead links: one request per unique target, not per occurrence.
        sources = defaultdict(set)
        for p in pages:
            for link in p["links"]:
                if normalize(link) not in by_url:
                    sources[link].add(p["url"])
        internal = sorted(sources)[:MAX_INTERNAL_LINKS]
        self.stats["internal_links_checked"] = len(internal)
        for link, code in self._map(self.internal_status, internal):
            if code == 0 or code >= 400:
                origin = sorted(sources[link])
                self.finding("dead_link_internal", link,
                             _lt("%(status)s, linked from %(n)s page(s), including %(page)s",
                                 status=("code %s" % code) if code else _lt("no answer"),
                                 n=len(origin), page=origin[0]), page_url=origin[0])

        if not self.check_external:
            return
        ext_sources = defaultdict(set)
        for p in pages:
            for link in p["external"]:
                ext_sources[link].add(p["url"])
        external = sorted(ext_sources)[:MAX_EXTERNAL_LINKS]
        self.stats["external_links_checked"] = len(external)
        for link, verdict in self._map(self.external_status, external):
            # A dead verdict may be a lazy translation, which refuses ==.
            fine = isinstance(verdict, str) and verdict in ("ok", "unverifiable")
            if fine and verdict == "unverifiable":
                self.stats["external_links_unverifiable"] += 1
            elif not fine:
                origin = sorted(ext_sources[link])
                self.finding("dead_link_external", link,
                             _lt("%(status)s, linked from %(n)s page(s), including %(page)s",
                                 status=verdict, n=len(origin), page=origin[0]),
                             page_url=origin[0])

    def _map(self, func, items):
        results = []
        with ThreadPoolExecutor(WORKERS) as ex:
            for item, value in zip(items, ex.map(func, items)):
                results.append((item, value))
        return results

    def internal_status(self, url):
        if url in self._cache:
            return self._cache[url]
        if self.expired():
            return 200  # not checked, not reported
        # Follow redirects only while they stay on the website: a link
        # shortener (/r/...) or a moved page that leads to another host is a
        # working internal link; the external target is another question.
        target = url
        for _hop in range(6):
            r = self.get(target)
            if isinstance(r, Exception) or not r.is_redirect:
                break
            target = urljoin(target, r.headers.get("location", ""))
            if not self.is_internal(target):
                self._cache[url] = 200
                return 200
        code = 0 if isinstance(r, Exception) else r.status_code
        self._cache[url] = code
        return code

    def external_status(self, url):
        """'ok', 'unverifiable' or a short reason why the link is dead."""
        if url in self._cache:
            return self._cache[url]
        if self.expired():
            return "ok"
        r = self.get(url, follow=True, method="HEAD")
        if isinstance(r, Exception) or r.status_code >= 400:
            # Many servers refuse HEAD (405, 404, 403...): ask again with GET.
            r = self.get(url, follow=True)
        if isinstance(r, requests.exceptions.SSLError):
            verdict = "unverifiable"
        elif isinstance(r, requests.exceptions.Timeout):
            verdict = "unverifiable"
        elif isinstance(r, Exception):
            verdict = _lt("unreachable (%(error)s)", error=type(r).__name__)
        elif r.status_code in UNVERIFIABLE_CODES:
            verdict = "unverifiable"
        elif r.status_code >= 400:
            verdict = "code %s" % r.status_code
        else:
            verdict = "ok"
        self._cache[url] = verdict
        return verdict

    # ------------------------------------------------------------------ run
    def run(self):
        urls = self.check_site()
        pages = [p for _url, p in self._map(self.analyze_page, urls) if p]
        # Odoo only lists the default language in the sitemap: the other
        # languages exist for a robot only through hreflang. Follow them once.
        seen = {normalize(p["url"]) for p in pages}
        others = sorted({h for p in pages for h in p["hreflang"].values()
                         if h and normalize(h) not in seen and self.is_internal(h)})
        others = others[:max(0, MAX_PAGES - len(pages))]
        pages += [p for _url, p in self._map(self.analyze_page, others) if p]
        self.stats["pages_read"] = len(pages)
        self.stats["pages_from_hreflang"] = len(others)
        for p in pages:
            self.check_page(p)
        self.check_together(pages)
        self.session.close()
        return self.findings
