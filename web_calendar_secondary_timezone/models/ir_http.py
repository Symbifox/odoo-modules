# Copyright 2026 Les Services de consultation Blue Fox Inc.
# License AGPL-3.0 or later (https://www.gnu.org/licenses/agpl).

from odoo import models
from odoo.http import request


class IrHttp(models.AbstractModel):
    _inherit = "ir.http"

    def session_info(self):
        result = super().session_info()
        if request and request.session.uid:
            result["web_calendar_secondary_tz"] = (
                request.env.user.secondary_tz or False
            )
        return result
