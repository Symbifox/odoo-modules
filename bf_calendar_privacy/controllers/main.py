"""Les réponses sur l'enregistrement : la page d'invitation du cœur
(`/calendar/meeting/view`) et la page de refus du lien personnel signé."""

import logging
from urllib.parse import urlencode

from werkzeug.exceptions import BadRequest

from odoo import http
from odoo.exceptions import UserError
from odoo.http import request
from odoo.tools.misc import get_lang

from ..models.calendar_attendee import (
    DECISION_GRANT,
    REFUSAL_DECISIONS,
    normalize_decision,
)
from ..models.calendar_event import REFUSAL_PATH

_logger = logging.getLogger(__name__)

# Le vocabulaire des deux routes : `grant`, et un refus (`refuse` sans choix,
# `no_report` ou `manual_report` avec son choix). Toute autre valeur est une
# requête mal faite : 400, jamais un silence.
DECISIONS = (DECISION_GRANT,) + REFUSAL_DECISIONS


def _decision(choice):
    decision = normalize_decision(choice)
    if decision not in DECISIONS:
        raise BadRequest("Unknown choice.")
    return decision


class BfCalendarRecordingConsent(http.Controller):

    @http.route(
        "/calendar/meeting/recording-consent",
        type="http",
        auth="calendar",
        methods=["POST"],
    )
    def bf_recording_consent(self, token=None, id=None, choice=None, **kwargs):
        """La réponse donnée sur la page d'invitation du cœur.

        `auth="calendar"`, comme Accepter et Décliner du cœur : le jeton est lu
        dans l'ADRESSE, et une session ouverte au nom d'un autre partenaire que
        l'invité est refusée (une invitation transférée à un usager connecté).

        POST seulement : les antivirus de messagerie suivent les liens, et un
        GET qui consignerait un accord le ferait sans qu'un humain ait cliqué.
        Le jeton CSRF est vérifié par Odoo (le formulaire le porte).

        Mode hérité : l'accord ou le refus va au registre, comme avant. Mode
        « avis » : ce jeton se lit par RPC par tout employé, il ne prouve donc
        pas qui répond. Un refus y vaut pour CETTE rencontre, sans toucher au
        dossier de la personne ; un accord n'y est jamais consigné.
        """
        try:
            event_id = int(id or 0)
        except (TypeError, ValueError):
            return request.not_found()
        if not token or not event_id:
            return request.not_found()
        decision = _decision(choice)
        # Le jeton ET la rencontre : le jeton d'un invité ne répond que pour
        # lui, sur sa rencontre. Aucun autre paramètre ne désigne une personne,
        # et un jeton qui ne va pas avec la rencontre rend la même page
        # introuvable qu'un jeton inconnu.
        attendee = request.env["calendar.attendee"].sudo().search([
            ("access_token", "=", token),
            ("event_id", "=", event_id),
        ], limit=1)
        if not attendee:
            return request.not_found()
        retour = "/calendar/meeting/view?" + urlencode({"token": token, "id": event_id})
        block = attendee._bf_recording_block()
        try:
            if block and block.get("mode") == "notice":
                if decision in REFUSAL_DECISIONS:
                    attendee._bf_record_meeting_refusal(decision, request)
            else:
                # Mode hérité : un refus, avec ou sans choix, est un refus.
                attendee._bf_record_recording_answer(decision == DECISION_GRANT, request)
        except (UserError, ValueError):
            # Plus rien à répondre (déjà répondu ailleurs, rencontre passée) :
            # la page dira l'état au dossier, ce qui est la vraie réponse.
            _logger.info("Réponse d'enregistrement ignorée (invité %s) : rien à répondre",
                         attendee.id)
        return request.redirect(retour)

    # --- La page de refus, par le lien personnel signé --------

    def _bf_recording_guest(self, attendee_id, signature):
        """L'invité que ce lien désigne, ou rien : l'identifiant ET la
        signature. Un lien retouché rend la même page introuvable qu'un
        invité inconnu."""
        attendee = request.env["calendar.attendee"].sudo().browse(attendee_id).exists()
        if not attendee or not attendee._bf_recording_link_valid(signature):
            return None
        return attendee

    @http.route(
        REFUSAL_PATH + "/<int:attendee_id>/<string:signature>",
        type="http",
        auth="public",
        methods=["GET"],
        sitemap=False,
    )
    def bf_recording_page(self, attendee_id, signature, **kwargs):
        """La page de refus de l'invité. Lire ne consigne rien."""
        attendee = self._bf_recording_guest(attendee_id, signature)
        if attendee is None:
            return request.not_found()
        partner = attendee.partner_id
        lang = partner.lang or get_lang(request.env).code
        event = attendee.event_id.with_context(tz=partner.tz, lang=lang)
        contenu = request.env["ir.ui.view"].sudo().with_context(lang=lang)._render_template(
            "bf_calendar_privacy.recording_refusal_page", {
                "company": event.user_id.company_id or event.create_uid.company_id,
                "event": event,
                "attendee": attendee,
                "bf_rec": attendee.with_context(lang=lang)._bf_recording_notice_block(),
                "action": "%s/%d/%s" % (REFUSAL_PATH, attendee.id, signature),
            })
        return request.make_response(contenu, headers=[
            ("Content-Type", "text/html; charset=utf-8"),
            ("Cache-Control", "no-store"),
            ("Referrer-Policy", "no-referrer"),
        ])

    @http.route(
        REFUSAL_PATH + "/<int:attendee_id>/<string:signature>",
        type="http",
        auth="public",
        methods=["POST"],
        sitemap=False,
    )
    def bf_recording_decision(self, attendee_id, signature, choice=None, **kwargs):
        """Consigner le refus, ou le oui exprès de qui revient sur son refus.

        Le lien signé est l'identité de l'invité : il n'est écrit que dans SON
        courriel d'invitation, et ne se lit dans aucun champ de la base.
        """
        attendee = self._bf_recording_guest(attendee_id, signature)
        if attendee is None:
            return request.not_found()
        decision = _decision(choice)
        try:
            attendee._bf_record_recording_decision(decision, kwargs.get("version"), request)
        except (UserError, ValueError):
            _logger.info("Réponse d'enregistrement ignorée (invité %s) : rien à répondre",
                         attendee.id)
        return request.redirect("%s/%d/%s" % (REFUSAL_PATH, attendee.id, signature))
