from urllib.parse import urlsplit

from odoo import _, http
from odoo.http import request

URL_PARAM = "bf_photos.nextcloud_url"


class BfPhotos(http.Controller):

    @http.route("/bf_photos/open", type="http", auth="user", methods=["GET"], sitemap=False)
    def open_library(self, **kw):
        base = (request.env["ir.config_parameter"].sudo().get_param(URL_PARAM) or "").strip().rstrip("/")
        parts = urlsplit(base)
        if parts.scheme not in ("https", "http") or not parts.netloc:
            return request.render("bf_photos.not_open", {
                "message": _("The photo library of this household is not open yet."),
            }, status=404)
        return request.redirect(f"{base}/apps/memories/", code=303, local=False)
