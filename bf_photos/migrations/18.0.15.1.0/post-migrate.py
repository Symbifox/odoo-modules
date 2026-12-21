"""18.0.15.1.0: the blocks (about, links, footer) leave the themes for their author.

Only one theme's blocks move per author: their default theme when it is active and has any,
else the first active theme one of their pages wears that has any. For the other themes
(archived, worn by no page, a second theme worn), the about and the footer are written to the
log, never published, and the links are dropped with the old table. The themes' old columns are dropped by the upgrade itself, after this script; the
old links' table is not (its model is gone from the registry), so it goes here once copied.
"""
import logging

from odoo import SUPERUSER_ID, api

_logger = logging.getLogger(__name__)


def migrate(cr, version):
    if not version:
        return
    cr.execute("UPDATE bf_photo_page_theme SET is_global = false WHERE is_global IS NULL")
    _move_blocks(cr)
    cr.execute("DROP TABLE IF EXISTS bf_photo_page_theme_link")


def _move_blocks(cr):
    cr.execute("""SELECT count(*) FROM information_schema.columns
                  WHERE table_name = 'bf_photo_page_theme' AND column_name IN ('about', 'footer')""")
    if cr.fetchone()[0] < 2:
        return
    cr.execute("SELECT to_regclass('bf_photo_page_theme_link') IS NOT NULL")
    has_links = cr.fetchone()[0]
    links = "EXISTS (SELECT 1 FROM bf_photo_page_theme_link l WHERE l.theme_id = t.id)" if has_links else "false"
    cr.execute(f"""
        SELECT t.id, t.user_id, t.about, t.footer
          FROM bf_photo_page_theme t
          JOIN res_users u ON u.id = t.user_id
         WHERE coalesce(btrim(t.about), '') <> '' OR coalesce(btrim(t.footer), '') <> '' OR {links}
         ORDER BY t.user_id, (u.bf_photo_page_theme_id = t.id AND t.active) IS TRUE DESC,
                  (t.active AND EXISTS (SELECT 1 FROM bf_photo_page p WHERE p.theme_id = t.id)) DESC, t.id""")
    rows = cr.fetchall()
    cr.execute("""SELECT t.id FROM bf_photo_page_theme t JOIN res_users u ON u.id = t.user_id
                   WHERE t.active AND (u.bf_photo_page_theme_id = t.id
                         OR EXISTS (SELECT 1 FROM bf_photo_page p WHERE p.theme_id = t.id))""")
    shown = {r[0] for r in cr.fetchall()}
    env = api.Environment(cr, SUPERUSER_ID, {})
    Author = env["bf.photo.author"]
    done = set()
    for theme_id, user_id, about, footer in rows:
        if theme_id not in shown or user_id in done or Author.search_count([("user_id", "=", user_id)]):
            _logger.warning("bf_photos 18.0.15.1.0: the blocks of theme %s (user %s) are not moved "
                            "(not shown, or another theme's are); about=%r footer=%r",
                            theme_id, user_id, about, footer)
            continue
        done.add(user_id)
        author = Author.create({"user_id": user_id, "about": about, "footer": footer})
        if has_links:
            cr.execute("""SELECT label, url, sequence FROM bf_photo_page_theme_link
                          WHERE theme_id = %s ORDER BY sequence, id""", [theme_id])
            for label, url, sequence in cr.fetchall():
                env["bf.photo.author.link"].create(
                    {"author_id": author.id, "label": label, "url": url, "sequence": sequence})
