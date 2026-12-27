# Website SEO (`bf_website_seo`)

What a search engine reads from your Odoo website, set without developer mode,
and a monthly check that says what to fix.

## Why

Odoo gives a title and a description to every page built in the editor, but
leaves the rest in the dark: controller pages (terms, appointment booking) have
no description field, the sitemap announces everything that exists (an empty
shop, courses, forums), and nobody knows, page by page, what Google finds wrong.
This module settles those three points, website by website.

## Settings

*Website → Configuration → SEO → Settings*, open to every website designer (the
administrator finds the same boxes in *Website → Configuration → Settings*, SEO
section). Each website has its own settings.

**Sitemap exclusions.** One line per path, with its scope:

| Scope | Example | Excludes | Keeps |
|---|---|---|---|
| This path and its subpages | `/shop` | `/shop`, `/shop/product-1` | `/shopping` |
| This path only | `/blog` | `/blog` | every post |

An excluded page stays online: only `/sitemap.xml` stops announcing it, and the
link editor still offers it. Odoo caches the sitemap for 12 hours; saving an
exclusion clears that cache, so the change shows at once.

**Route descriptions.** For a page without SEO fields of its own (`/terms`,
`/appointment`, a route of another module): the path, an optional title and the
description, translatable with the language button. The title replaces the one
the page gives itself (often the technical name of its template), in front of
the website name. The description's length is compared with the range search
engines show without cutting (70 to 165 characters); outside it, a warning
shows without blocking. A page built in the editor, or a blog post, keeps the
title and description of its *Promote* panel.

**Sharing cards.** Odoo fills the Open Graph and Twitter tags only from the
page's SEO fields: a controller route announced the name of its template
("Public Appointment Landing") and no description. Without a title of their
own, the cards now take the tab's title; without a sharing description, the
page's meta description.

**Structured data (JSON-LD).** Two boxes, checked by default:

- *Company Structured Data*: on the home page, the company (name, logo,
  address, phone, email, the website's social networks), read from the
  company's record, and the website;
- *Blog Post Structured Data*: a `BlogPosting` on every post (title,
  description, date, author, cover image).

**Deferred reCAPTCHA** (unchecked by default). A newsletter form in the footer
makes reCAPTCHA (about 830 KB from Google) load on every page, before any
interaction. Checked, the option waits for the first interaction with a form
(focus, click, touch, key) and, at the latest, its submission. Same key, same
server-side verification.

> ⚠️ **The risk at the v3 threshold.** reCAPTCHA v3 scores the person on what
> it could observe. Loaded later, it observes for less time, and a legitimate
> person may get a lower score. If form submissions get refused after you
> check the option, lower the minimum score (*Settings → Integrations →
> reCAPTCHA*) or uncheck the option.

## SEO health

*Website → Configuration → SEO → Health* lists the **findings** of the latest
check, grouped by severity, then by check.

**The pass.** A monthly scheduled action reads the sitemap of each website (box
*Monthly SEO Health Check*), over HTTP, like a robot: every declared page, then,
one hop further, its versions in the other languages. Each request carries the
language its address promises, otherwise Odoo would redirect the French version
to the English one. *Run now* (on the list of checks or in the settings) queues
a pass; it starts in the background and the findings appear within minutes.

**The checks**, by severity:

| Severity | Checks |
|---|---|
| Blocking | page in error or unreachable, missing title, `noindex` page in the sitemap, empty sitemap, `robots.txt` missing or closing everything, http not redirecting to https |
| Important | missing description, canonical link missing or pointing to another domain, page language missing or wrong, language versions undeclared or not reciprocal, mixed http content, structured data unreadable or missing from the home page, redirected URL in the sitemap, www duplicating the site, dead links |
| Advice | title outside 25 to 65 characters, description outside 70 to 165, duplicate title or description, number of H1 other than one, images without an `alt` attribute, incomplete sharing tags, short post (under 400 words), post without a link to another post, address unrelated to the title, post without structured data |

An image with `alt=""` is decorative, and that is correct: only a **missing**
attribute counts.

**Links.** Internal links are always checked; an internal link that redirects
to another domain (a shortcut, an external form) counts as working. External
links are checked when the box *Check External Links* is ticked (the default):
a site that refuses robots (401, 403, 429, 999), a certificate error or a too
slow answer gives "not verifiable", counted on the pass, never "dead".

**On a finding**:

- *Open page* opens the page in the website preview, where the editor and the
  *Promote* panel are one click away;
- *Open record* opens the page or the post in the backend, where its SEO fields
  live (for a dead link, the page that cites it);
- *Accept* asks for a reason, which is mandatory.

**Life cycle.** A finding seen again stays open. A finding the pass no longer
sees becomes *Resolved*. An accepted finding stays accepted, with its reason,
as long as the pass sees it, and no longer counts in the summary; if it had
been resolved and comes back, it is open again. A partial pass (stopped by its
time limit) resolves nothing.

**The activity.** After each pass, the *SEO Manager* named in the settings
receives a *To-Do* activity on the pass's record, with a one-line summary
("12 pages without a description, 3 dead internal links…"). One activity at a
time: the next one replaces the previous one. No activity when no finding is
left open, or when no manager is named.

## Visitor language

A visitor without an account reads the website in its **default language**,
unless their address names another one (`/en/…`, a followed English link) or
they picked another one in the language selector (the `frontend_lang` cookie,
which an English page already visited also sets). The browser's language no
longer decides: without this module, Odoo takes it as a third resort, and
replaces it with English when the browser says nothing. A French speaker whose
browser was set to English was then sent to `/en/…` from their first page.

What does not change: a signed-in person reads the website in the language of
their user record, and a search engine robot in the default language, as
before. Pages without a selector or an English address (secure transfer,
document requests) still follow the browser: an English-speaking recipient
would otherwise have no way out.

## Access rights

| Who | Can |
|---|---|
| Website designer (`website.group_website_designer`) | read the health, run a pass, accept a finding, change the SEO settings |
| Restricted editor | nothing of this module |
| Administrator | also, the same settings in the website's settings |

In a multi-company setup, each person only sees the websites of the companies
they work in. No public route: the pass runs only in the scheduled action,
never during a request.

## Upgrading from 18.0.1.x

The system parameters `bf_website_seo.sitemap_exclusions` and
`bf_website_seo.descriptions_routes` become, at upgrade, settings lines for
each existing website, and are then deleted. The sitemap and the descriptions
served stay identical.

## Wizards are owner-scoped

Each wizard of this module carries a global record rule,
`[('create_uid', '=', user.id)]`, on read, write, create and unlink:

- `website.seo.finding.accept`

A transient model is a real table, and Odoo 18 does not restrict it to its
creator on its own: without the rule, any internal user could read a
colleague's wizard until the autovacuum cron cleared it. The rule is global,
like core's own wizard rules, so administrators do not read others' wizard
rows either. (A file uploaded in a wizard before it is saved is stored as an
attachment with `res_id` 0: Odoo lets its uploader and system administrators
read it, whatever the rule.) Tests: `tests/test_wizard_owner.py`.
