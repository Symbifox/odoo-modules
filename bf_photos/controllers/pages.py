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
from ..models.bf_photo_page import (
    HOST_PARAM, MAP_DECIMALS, RENDER_BUDGET, PHOTO_EXT, SIZES, clean_path, map_round,
)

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
    def _figures(page):
        """{line id: what the page's script needs to group a photo any way}: its rank in time
        among the dated photos (never the instant itself: the page tells the order, not the
        hour), the keys of its day, month, year and place in the author's time zone,
        their labels, and the rounded position when the page shows a map."""
        try:
            tz = ZoneInfo(page.user_id.tz or "UTC")
        except (ZoneInfoNotFoundError, ValueError):
            tz = ZoneInfo("UTC")
        locale = page.lang
        figures = {}
        dated = sorted((line for line in page.line_ids if line.taken_at), key=lambda line: line.taken_at)
        rank = {line.id: i for i, line in enumerate(dated)}
        for seq, line in enumerate(page.line_ids):
            fig = {"seq": seq, "t": "", "kday": "", "kmonth": "", "kyear": "", "lday": "", "lmonth": "",
                   "mday": "", "dnum": "", "kplace": (line.place or "").strip(), "lat": "", "lon": ""}
            if line.taken_at:
                when = line.taken_at.replace(tzinfo=timezone.utc)
                day = when.astimezone(tz).date()
                fig.update(t=str(rank[line.id]), kday=day.isoformat(), kmonth=day.strftime("%Y-%m"),
                           kyear=str(day.year), lday=format_date(day, format="full", locale=locale),
                           lmonth=format_date(day, format="LLLL y", locale=locale),
                           mday=format_date(day, format="LLL y", locale=locale), dnum=str(day.day))
            if page.show_map and (line.map_lat or line.map_lon):
                # rounded by the line itself: never better than about 1 km
                fig.update(lat=f"{map_round(line.map_lat):.{MAP_DECIMALS}f}",
                           lon=f"{map_round(line.map_lon):.{MAP_DECIMALS}f}")
            figures[line.id] = fig
        return figures

    @staticmethod
    def _sections(page, figures, by=None, order=None):
        """The page's photos grouped `by` day, month, year or place, in `order` (asc or desc).

        The page's script does the same when a visitor chooses another grouping: keep the two in
        step (photo_page.js, regroup). Within a group, dated photos by instant, then the undated
        ones; groups by key, a place by the instant of its first photo; the group without a date
        or a place last.
        """
        by = by or page.group_by or "day"
        desc = (order or page.sort_order) == "desc"
        groups = {}
        for line in page.line_ids:
            fig = figures[line.id]
            groups.setdefault(fig["k" + by], []).append(line)

        def inner(lines):
            dated = sorted((line for line in lines if figures[line.id]["t"]),
                           key=lambda line: (int(figures[line.id]["t"]), figures[line.id]["seq"]), reverse=desc)
            undated = sorted((line for line in lines if not figures[line.id]["t"]),
                             key=lambda line: figures[line.id]["seq"])
            return dated + undated

        sections = [{"key": key, "lines": inner(lines)} for key, lines in groups.items()]
        named = [sec for sec in sections if sec["key"]]
        if by == "place":
            def first(sec):
                t = figures[sec["lines"][0].id]["t"]
                return (0, -int(t) if desc else int(t), sec["key"]) if t else (1, 0, sec["key"])
            named.sort(key=first)
        else:
            named.sort(key=lambda sec: sec["key"], reverse=desc)
        for sec in named:
            fig = figures[sec["lines"][0].id]
            sec["label"] = {"day": fig["lday"], "month": fig["lmonth"], "year": fig["kyear"],
                            "place": fig["kplace"]}[by]
        return named + [dict(sec, label=False) for sec in sections if not sec["key"]]

    def _render(self, page, key, private):
        page.line_ids._ensure_meta(budget=RENDER_BUDGET)
        kind = "s" if private else "p"
        figures = self._figures(page)
        html = request.env["ir.qweb"].with_context(lang=page.lang)._render("bf_photos.photo_page", {
            "page": page,
            "figures": figures,
            "sections": self._sections(page, figures),
            "has_map": page.show_map and any(fig["lat"] for fig in figures.values()),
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
