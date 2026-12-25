# License LGPL-3.0 or later (https://www.gnu.org/licenses/lgpl).
"""The « Time off » tag."""

import logging

_logger = logging.getLogger(__name__)

XMLID = "event_type_leave"


def post_init_hook(env):
    """Create the tag in the language of the house.

    Like the work blocks of bf_calendar_block: a tag name is not translated in
    Odoo, so it is written once in French or English. A tag of that name that
    no event carries is taken rather than doubled, and stays the user's (no
    xmlid: uninstalling would delete it). One already in use is left as it is
    and a new tag is made: ticking it would turn its events into time off at
    once. Nothing is tagged.
    """
    Type = env["calendar.event.type"].sudo().with_context(active_test=False)
    if Type.search([("bf_is_leave", "=", True)], limit=1):
        return
    admin = env.ref("base.user_admin", raise_if_not_found=False)
    lang = (admin and admin.lang) or env.company.partner_id.lang or "en_US"
    name = "Congé" if lang.startswith("fr") else "Time off"
    vals = {"bf_is_leave": True}
    tag = Type.search([("name", "=ilike", name)], limit=1)
    if tag and not tag._bf_events():
        if "color_hex" in Type._fields and not tag.color_hex:
            vals["color_hex"] = "#00897B"
        tag.write(vals)
        _logger.info("bf_calendar_leave: tag « %s » (%s) taken", tag.name, tag.id)
        return
    if tag:
        name = "Congé (absence)" if lang.startswith("fr") else "Time off (absence)"
    if "color_hex" in Type._fields:
        vals["color_hex"] = "#00897B"
    tag = Type.create(dict(vals, name=name))
    env["ir.model.data"].sudo().create({
        "module": "bf_calendar_leave", "name": XMLID, "model": "calendar.event.type",
        "res_id": tag.id, "noupdate": True,
    })
    _logger.info("bf_calendar_leave: tag « %s » (%s) created", tag.name, tag.id)
