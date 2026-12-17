"""Photo pages: served on their own host, images relayed from Nextcloud's previews.

A visitor never reaches Nextcloud: the page and each image come from Odoo, which
asks Nextcloud for the preview of the photo (re-encoded, without its metadata, so
without its location) and passes it on. No share link exposes the original.
"""
from datetime import timezone
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

import requests
from babel.dates import format_date
from werkzeug.exceptions import NotFound

from odoo import http
from odoo.exceptions import UserError
from odoo.http import request

from ..models.bf_photo_contribution import RETOUCHED_STATES
from ..models.bf_photo_page import HOST_PARAM, PHOTO_EXT, SIZES, clean_path

HEADERS = {
    # The secret link must not leave in a Referer when a visitor follows a link to Pexels.
    "Referrer-Policy": "no-referrer",
    "X-Content-Type-Options": "nosniff",
}


class BfPhotoPages(http.Controller):

    def _check_host(self):
        host = (request.env["ir.config_parameter"].sudo().get_param(HOST_PARAM) or "").strip().lower()
        if not host or request.httprequest.host.split(":")[0].lower() != host:
            raise NotFound()

    def _page(self, key, private):
        """The page this key opens, or NotFound. Same rule for the page and its images."""
        self._check_host()
        if not key or len(key) > 128:
            raise NotFound()
        Page = request.env["bf.photo.page"].sudo()
        if private:
            page = Page.search([("access_token", "=", key), ("visibility", "=", "private"),
                                ("published", "=", True)], limit=1)
        else:
            page = Page.search([("slug", "=", key), ("visibility", "=", "public"),
                                ("published", "=", True)], limit=1)
            if page and not request.env["ir.config_parameter"].sudo().get_param(
                    "bf_photos.public_pages_allowed"):
                page = Page  # the assessment was withdrawn after publication: closed again
        if not page:
            raise NotFound()
        return page

    @staticmethod
    def _sections(page):
        """The page's photos by day of capture (author's time zone), oldest first; undated last."""
        try:
            tz = ZoneInfo(page.user_id.tz or "UTC")
        except (ZoneInfoNotFoundError, ValueError):
            tz = ZoneInfo("UTC")
        locale = page.lang
        days, undated = {}, []
        for line in page.line_ids:
            if line.taken_at:
                day = line.taken_at.replace(tzinfo=timezone.utc).astimezone(tz).date()
                days.setdefault(day, []).append(line)
            else:
                undated.append(line)
        sections = []
        for day in sorted(days):
            lines = sorted(days[day], key=lambda line: (line.taken_at, line.sequence, line.id))
            sections.append({"date": day.isoformat(), "lines": lines,
                             "label": format_date(day, format="full", locale=locale),
                             "month": format_date(day, format="LLL y", locale=locale),
                             "day": str(day.day)})
        if undated:
            sections.append({"date": "", "lines": undated, "label": False, "month": "", "day": ""})
        return sections

    def _render(self, page, key, private):
        page.line_ids._ensure_meta()
        kind = "s" if private else "p"
        html = request.env["ir.qweb"].with_context(lang=page.lang)._render("bf_photos.photo_page", {
            "page": page,
            "sections": self._sections(page),
            "img": lambda line, size: f"/photos/i/{line.id}/{size}/{kind}/{key}",
            "private": private,
        })
        headers = dict(HEADERS)
        if private:
            headers["X-Robots-Tag"] = "noindex, nofollow"
            headers["Cache-Control"] = "private, no-store"
        html = "<!DOCTYPE html>\n" + str(html)
        return request.make_response(html, headers=list(headers.items()) + [
            ("Content-Type", "text/html; charset=utf-8")])

    @http.route("/photos/<string:slug>", type="http", auth="public", methods=["GET"], sitemap=False)
    def public_page(self, slug, **kw):
        return self._render(self._page(slug, private=False), slug, private=False)

    @http.route("/photos/s/<string:token>", type="http", auth="public", methods=["GET"], sitemap=False)
    def private_page(self, token, **kw):
        return self._render(self._page(token, private=True), token, private=True)

    @http.route("/photos/i/<int:line_id>/<int:size>/<string:kind>/<string:key>", type="http",
                auth="public", methods=["GET"], sitemap=False)
    def image(self, line_id, size, kind, key, **kw):
        if size not in SIZES or kind not in ("s", "p"):
            raise NotFound()
        private = kind == "s"
        page = self._page(key, private=private)
        line = page.line_ids.filtered(lambda line: line.id == line_id)
        if not line:
            raise NotFound()
        fid = line._fileid()
        preview = fid and page._nc_preview(fid, size)
        if not preview:
            raise NotFound()
        content, ctype = preview
        headers = dict(HEADERS)
        headers["Content-Type"] = ctype
        headers["Cache-Control"] = "private, max-age=3600" if private else "public, max-age=86400"
        if private:
            headers["X-Robots-Tag"] = "noindex, nofollow"
        return request.make_response(content, headers=list(headers.items()))

    @http.route("/bf_photos/preview/<int:rec_id>", type="http", auth="user", methods=["GET"], sitemap=False)
    def contribution_preview(self, rec_id, version=None, **kw):
        """A large preview of one's own candidate or contribution, for the mosaic's viewer.

        Read with the household's service account: reserved to the photo pages group, and
        bound to the folders a page may show, whatever path the record carries.
        ``version=original`` asks for the original even once retouched: the "before" of the
        before/after, and the photo a crop is drawn on.
        """
        env = request.env
        if not env.user.has_group("bf_photos.group_photo_pages"):
            raise NotFound()
        rec = env["bf.photo.contribution"].search([("id", "=", rec_id)], limit=1)  # record rules apply
        if not rec:
            raise NotFound()
        Page = env["bf.photo.page"].sudo()
        # once retouched (ready, sent, published, declined, withdrawn), the version that went
        # or goes to the platform
        retouched = (version != "original" and rec.state in RETOUCHED_STATES and rec.nc_path)
        path = clean_path((rec.nc_path if retouched else rec.source_path) or rec.nc_path,
                          Page._roots(), PHOTO_EXT)
        try:
            meta = path and Page._nc_meta(path, measure=False)
            preview = meta and Page._nc_preview(meta["fileid"], 2048)
        except (UserError, requests.RequestException):
            meta = preview = False  # the service account not set, or not answering: the owner's own

        if not preview and not retouched and rec.source_fileid and rec.storage_id.kind == "nextcloud":
            # 18.0.11.0.0: a photo of a storage the service account does not see, read with the
            # owner's own connection (the caller: the record rule gave us their own photo only)
            preview = rec.storage_id._nc_preview(rec.source_fileid, 2048)
        if not preview:
            raise NotFound()
        content, ctype = preview
        return request.make_response(content, headers=[
            ("Content-Type", ctype), ("Cache-Control", "private, max-age=3600"),
            ("X-Content-Type-Options", "nosniff")])
