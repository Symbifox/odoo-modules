# Copyright 2026 Les services de consultation Blue Fox, Inc.
# License BUSL-1.1 (see LICENSE).
"""Portail minimal : une liste et une fiche en lecture seule.

Les routes d'action (planifier, confirmer, annuler) ne font rien ici : elles
ramènent à la fiche. Un module qui offre de vraies pages les surcharge.
"""

from urllib.parse import urlencode

from odoo.exceptions import AccessError, MissingError
from odoo.http import request, route

from odoo.addons.portal.controllers import portal
from odoo.addons.portal.controllers.portal import pager as portal_pager


class CustomerPortal(portal.CustomerPortal):
    def _prepare_home_portal_values(self, counters):
        values = super()._prepare_home_portal_values(counters)
        if "booking_count" in counters:
            Booking = request.env["resource.booking"]
            values["booking_count"] = (
                Booking.search_count([]) if Booking.has_access("read") else 0
            )
        return values

    def _booking_check_access(self, booking_id, access_token=None):
        """La réservation en sudo si la personne y a droit, sinon None.

        Droit propre ou jeton : le contrôle du portail standard.
        """
        try:
            return self._document_check_access(
                "resource.booking", booking_id, access_token
            )
        except (AccessError, MissingError):
            return None

    def _booking_sheet_url(self, booking_id, access_token=None):
        url = f"/my/bookings/{booking_id}"
        if access_token:
            url += "?" + urlencode({"access_token": access_token})
        return url

    @route(
        ["/my/bookings", "/my/bookings/page/<int:page>"],
        type="http",
        auth="user",
        website=True,
    )
    def portal_my_bookings(self, page=1, **kwargs):
        Booking = request.env["resource.booking"].with_context(using_portal=True)
        total = Booking.search_count([]) if Booking.has_access("read") else 0
        pager = portal_pager(
            url="/my/bookings", total=total, page=page, step=self._items_per_page
        )
        bookings = (
            Booking.search([], limit=self._items_per_page, offset=pager["offset"])
            if total
            else Booking
        )
        values = self._prepare_portal_layout_values()
        values.update(
            {
                "bookings": bookings,
                "page_name": "booking",
                "pager": pager,
                "default_url": "/my/bookings",
            }
        )
        return request.render("bf_booking.portal_my_bookings", values)

    @route("/my/bookings/<int:booking_id>", type="http", auth="public", website=True)
    def portal_booking_page(self, booking_id, access_token=None, **kwargs):
        booking_sudo = self._booking_check_access(booking_id, access_token)
        if not booking_sudo:
            return request.redirect("/my")
        fuseau = (
            booking_sudo.type_id.resource_calendar_id.tz
            or request.env.context.get("tz")
        )
        booking_sudo = booking_sudo.with_context(using_portal=True, tz=fuseau)
        values = self._prepare_portal_layout_values()
        values.update(
            {
                "page_name": "booking",
                "booking_sudo": booking_sudo,
                "booking_tz": fuseau or "UTC",
                "access_token": access_token,
            }
        )
        return request.render("bf_booking.portal_my_booking", values)

    @route(
        [
            "/my/bookings/<int:booking_id>/schedule",
            "/my/bookings/<int:booking_id>/schedule/<int:year>/<int:month>",
        ],
        type="http",
        auth="public",
        website=True,
    )
    def portal_booking_schedule(
        self, booking_id, access_token=None, year=None, month=None, error=None, **kwargs
    ):
        return self._booking_back_to_sheet(booking_id, access_token)

    @route(
        "/my/bookings/<int:booking_id>/cancel", type="http", auth="public", website=True
    )
    def portal_booking_cancel(self, booking_id, access_token=None, **kwargs):
        return self._booking_back_to_sheet(booking_id, access_token)

    @route(
        "/my/bookings/<int:booking_id>/confirm",
        type="http",
        auth="public",
        website=True,
    )
    def portal_booking_confirm(
        self, booking_id, access_token=None, when=None, **kwargs
    ):
        return self._booking_back_to_sheet(booking_id, access_token)

    def _booking_back_to_sheet(self, booking_id, access_token):
        if not self._booking_check_access(booking_id, access_token):
            return request.redirect("/my")
        return request.redirect(self._booking_sheet_url(booking_id, access_token))
