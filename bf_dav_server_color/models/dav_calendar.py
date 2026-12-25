# License LGPL-3.0 or later (https://www.gnu.org/licenses/lgpl).
"""One color per calendar for apps.

The calendar's hex (``color``, the one calendar apps receive) is the only
source. Odoo's index (``odoo_color``, 0-11) follows it: the nearest palette
entry, written in the same gesture, so that bf_dav_server repaints the
events' index. The other way round, an index chosen alone (Odoo's own palette
picker) moves the hex to that palette color: the last one written wins, as in
bf_color.

In the calendar grid, a bf_color rule on ``bf_dav_calendar_id`` paints each
event with its calendar's exact hex. It sits before the rule on the old
Nextcloud calendar (``x_nc_calendar_id``, sequence 100), which kept painting
events with the color of a calendar they had left.
"""

import re

from odoo import api, models

from odoo.addons.bf_color.models.color_utils import (
    index_to_hex,
    nearest_index,
    normalize_hex,
)

# Apple Calendar and DAVx5 send #RRGGBBAA. The alpha is dropped to read the
# color; the value stored is left as the app sent it.
RGBA_RE = re.compile(r"^#?([0-9a-fA-F]{6})[0-9a-fA-F]{2}$")


def hex_of(value):
    """``#RRGGBB`` of a calendar color as apps write it, or ``False``."""
    if not isinstance(value, str):
        return False
    value = value.strip()
    rgba = RGBA_RE.match(value)
    if rgba:
        value = "#" + rgba.group(1)
    return normalize_hex(value)


class CalendarEvent(models.Model):
    _name = "calendar.event"
    _inherit = ["calendar.event", "bf.color.mixin"]


class BfDavCalendar(models.Model):
    _name = "bf.dav.calendar"
    _inherit = ["bf.dav.calendar", "bf.color.mixin"]

    def _bf_color_own(self):
        """A calendar's own color is the one apps receive."""
        return hex_of(self.color) or super()._bf_color_own()

    @api.model
    def _bf_dav_color_pair(self, vals):
        """Keep the hex and the index in step; the last one written wins."""
        if "color" in vals and "odoo_color" not in vals:
            own = hex_of(vals["color"])
            if own:
                return dict(vals, odoo_color=nearest_index(own))
        elif "odoo_color" in vals and "color" not in vals:
            palette = index_to_hex(vals["odoo_color"])
            if palette:
                return dict(vals, color=palette)
        return vals

    @api.model_create_multi
    def create(self, vals_list):
        default = self.default_get(["color"]).get("color")
        paired = []
        for vals in vals_list:
            if "color" not in vals and "odoo_color" not in vals and default:
                # The default hex (#29ABE2) left the index at 0: no color in Odoo.
                vals = dict(vals, color=default)
            paired.append(self._bf_dav_color_pair(vals))
        return super().create(paired)

    def write(self, vals):
        return super().write(self._bf_dav_color_pair(vals))

    @api.model
    def bf_panel_calendars(self, candidates=None):
        """The Calendars panel paints each calendar with its exact hex, as the grid does."""
        result = super().bf_panel_calendars(candidates)
        mine = result.get("mine") or []
        calendars = {cal.id: cal for cal in self.browse([entry["id"] for entry in mine])}
        for entry in mine:
            entry["color_hex"] = hex_of(calendars[entry["id"]].color)
        return result
