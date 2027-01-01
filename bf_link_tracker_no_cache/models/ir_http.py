import re

from odoo import models
from odoo.http import request

# /r/<code>, /r/<code>/m/<trace> (mass mailing), /r/<code>/s/<sms> (SMS), with or
# without a website language prefix (/fr/r/..., /fr_CA/r/...).
_SHORT_LINK_PATH = re.compile(r"^(?:/[a-z]{2}(?:[_-][A-Za-z]{2,4})?)?/r/[^/]+(?:/|$)")


class IrHttp(models.AbstractModel):
    _inherit = "ir.http"

    @classmethod
    def _post_dispatch(cls, response):
        super()._post_dispatch(response)
        # A 301 is cached by browsers with no expiry: a later change of the
        # tracker's URL would never reach someone who already clicked.
        if getattr(response, "status_code", None) != 301:
            return
        try:
            path = request.httprequest.path
        except RuntimeError:  # no request bound
            return
        if not _SHORT_LINK_PATH.match(path or ""):
            return
        response.status_code = 302
        response.headers["Cache-Control"] = "no-store"
