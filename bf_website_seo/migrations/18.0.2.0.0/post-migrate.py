"""18.0.1.x -> 18.0.2.0.0: the SEO system parameters become per-website lines.

* bf_website_seo.sitemap_exclusions (prefixes, "=/x" for an exact path)
  -> website.seo.sitemap.exclusion, for every existing website;
* bf_website_seo.descriptions_routes (JSON {path: {fr, en}})
  -> website.seo.route.description, translated;
then both parameters are deleted. Idempotent.
"""
import logging

from odoo import SUPERUSER_ID, api

_logger = logging.getLogger(__name__)


def migrate(cr, version):
    if not version:
        return
    env = api.Environment(cr, SUPERUSER_ID, {})
    env["website"]._seo_migrate_legacy_params()
    _logger.info("bf_website_seo: legacy SEO parameters migrated to per-website settings")
