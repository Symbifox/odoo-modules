# Website SEO: blog (`bf_website_seo_blog`)

Bridge between `bf_website_seo` and Odoo's blog (`website_blog`), installed on
its own when both are present.

## Why

A blog's index page (`/blog/<blog>`) shows the blog's name in its banner, but
Odoo renders it in a plain block: the page has **no top-level heading (H1)** at
all. Search engines read the H1 as the subject of the page, and the SEO pass of
`bf_website_seo` reports it ("0 H1").

## What it does

In the full-width banner of the index, the blog's name becomes the page's H1.
It keeps its element id, hence the banner's styles (display size, weight):
nothing changes on screen. A website that customised its banner in the editor
(a copy specific to that website) receives the change too.

## Dependencies

`bf_website_seo`, `website_blog`.

## License

Business Source License 1.1, see `LICENSE`. Production use for your own internal
operations is granted; providing it to third parties as a product or service
requires a separate agreement. Each version converts to LGPL-3.0-or-later on its
Change Date, stated in `LICENSE`.
