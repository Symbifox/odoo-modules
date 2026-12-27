# Copyright 2026 Les Services de consultation Blue Fox Inc.
# License AGPL-3.0 or later (https://www.gnu.org/licenses/agpl).

from odoo import fields, models
from odoo.addons.base.models.res_partner import _tz_get


class ResUsers(models.Model):
    _inherit = "res.users"

    secondary_tz = fields.Selection(
        _tz_get,
        string="Secondary Timezone",
        help="Optional second timezone displayed underneath the primary time "
        "in the calendar week/day gutter. Leave empty to keep the stock "
        "single-timezone gutter.",
    )

    @property
    def SELF_READABLE_FIELDS(self):
        return super().SELF_READABLE_FIELDS + ["secondary_tz"]

    @property
    def SELF_WRITEABLE_FIELDS(self):
        return super().SELF_WRITEABLE_FIELDS + ["secondary_tz"]
