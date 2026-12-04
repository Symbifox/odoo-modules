"""Le portail `/my/bookings/<id>…` du cœur renvoie aux pages de ce module.

🔴 Le jeton d'une réservation (`access_token`) ouvrait deux familles de
pages : celles de ce module (`/appointment/b/<id>/<jeton>`) et celles du portail
de l'ancien cœur (`/my/bookings/<id>?access_token=<jeton>`). Les secondes
n'avaient aucune des gardes des premières : titre complet et participants tels
qu'au carnet, alors que le formulaire public retrouve la fiche par l'adresse
TAPÉE ; `/confirm` et `/cancel` qui agissaient sur un simple GET (un antivirus de
messagerie qui suit les liens suffit), sans contrôle d'expiration du lien
(`_link_is_usable`), sans les consentements demandés à l'écran.

Depuis 18.0.3.0.0, le cœur `bf_booking`
n'offre plus qu'une liste et une fiche minimales, et ce module renvoie TOUTE
personne qui passe le contrôle d'accès, par jeton ou par ses propres droits
(le demandeur connecté au portail, l'équipe), vers la page correspondante de
ce module. Le jeton est fabriqué s'il manque, APRÈS le contrôle. Aucune route
n'agit, ni par GET ni autrement : ni confirmation, ni annulation.

Le parcours d'une personne connectée n'est pas cassé : la liste du portail mène
à `get_portal_url()`, donc ici, donc à la page du module, qui porte le jeton.

Un accès refusé suit le comportement du cœur (redirection vers `/my`).
"""
from urllib.parse import quote

from odoo.exceptions import AccessError, MissingError
from odoo.http import request, route

from odoo.addons.bf_booking.controllers import portal


def _page_du_module(booking_id, access_token, suite=""):
    jeton = quote(str(access_token), safe="")
    return request.redirect(f"/appointment/b/{booking_id}/{jeton}{suite}", local=True)


class BookingPortalRenvoi(portal.CustomerPortal):

    def _bf_renvoi(self, booking_id, access_token, suite=""):
        """Le renvoi vers la page du module, ou None si l'accès est refusé."""
        try:
            booking_sudo = self._document_check_access(
                "resource.booking", booking_id, access_token)
        except (AccessError, MissingError):
            return None
        return _page_du_module(booking_id, booking_sudo._portal_ensure_token(), suite)

    @route()
    def portal_booking_page(self, booking_id, access_token=None, **kwargs):
        return self._bf_renvoi(booking_id, access_token) or super().portal_booking_page(
            booking_id, access_token=access_token, **kwargs)

    @route()
    def portal_booking_schedule(
        self, booking_id, access_token=None, year=None, month=None, error=None, **kwargs
    ):
        suite = "/schedule"
        if year and month:
            suite += f"/{year}/{month}"
        return self._bf_renvoi(booking_id, access_token, suite) or super(
        ).portal_booking_schedule(
            booking_id, access_token=access_token, year=year, month=month, error=error,
            **kwargs)

    @route()
    def portal_booking_cancel(self, booking_id, access_token=None, **kwargs):
        # La page d'annulation du module DEMANDE (GET) ; seul son POST annule.
        return self._bf_renvoi(
            booking_id, access_token, "/cancel"
        ) or super().portal_booking_cancel(
            booking_id, access_token=access_token, **kwargs)

    @route()
    def portal_booking_confirm(
        self, booking_id, access_token=None, when=None, **kwargs
    ):
        # Le créneau se confirme sur la page du module, par son POST.
        return self._bf_renvoi(booking_id, access_token) or super(
        ).portal_booking_confirm(
            booking_id, access_token=access_token, when=when, **kwargs)
