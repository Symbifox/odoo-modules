"""Intake route for the requests of persons concerned.

OFF BY DEFAULT. The route answers 404, as if it did not exist, until BOTH system parameters
are set: ``privacy_consent.rights_intake_enabled`` to 1 and
``privacy_consent.rights_intake_token`` to a secret of at least 32 characters. Why off: it
is a public address that writes in the register. It is only as safe as the secret its
caller holds, and who that caller is (the form service, an automation in between) is a
decision for the privacy officer, not a default.

What it accepts: one JSON object describing a request as received. What it never does:
link the request to a contact (a typed address proves nothing: s. 30 asks for an identity
that is verified), set a state, write to the person, or return anything about a person.
What bounds it: the shared secret (compared in constant time), a body of at most 16 KiB
refused by the server BEFORE it is read or parsed (``max_content_length`` of the route, read
by ``Dispatcher.pre_dispatch`` ahead of ``HttpDispatcher.dispatch``), and an hourly ceiling
on the requests it may open (``privacy_consent.rights_intake_hourly_cap``, 20 by default),
counted on what is already in the register. A ceiling of 0 means what it says: nothing
enters, every delivery is answered 429. A value that is not a whole number, or a negative
one, falls back on the default.

The date of receipt is the day it is AT THE COMPANY (the timezone of its contact), not the
server's: at 22:30 in Montréal the server is already on the next day, and the deadline would
be a day late. The register does it for every request opened by the system account, so a
bridge that calls ``register_request`` gets the same day as this route.

Known and left as is: while it is off, the route can still be told from an address that
does not exist (405 instead of 404 on another method, a shorter 404 page, 413 on a body
over the limit). What is hidden by the 404 is that it is switched on, not that the module
is installed.
"""
import hmac
import json
import logging
from datetime import timedelta

from werkzeug.exceptions import NotFound

from odoo import SUPERUSER_ID, fields, http
from odoo.exceptions import UserError, ValidationError
from odoo.http import request

_logger = logging.getLogger(__name__)

TOKEN_HEADER = "X-Privacy-Intake-Token"
TOKEN_MIN_LENGTH = 32
MAX_BODY_BYTES = 16 * 1024
HOURLY_CAP_DEFAULT = 20

# What a form may say, and how long each value may be. Nothing else is read.
TEXT_LIMITS = {
    "requester_name": 200,
    "requester_email": 200,
    "description": 5000,
    "external_reference": 120,
}
# The only text that may run over several lines.
MULTILINE = ("description",)


def _clean_text(value, limit, multiline):
    """The text as it will be stored, or None when it cannot be: not a text, too long,
    not encodable (a lone surrogate), or carrying a control character (a NUL byte)."""
    if not isinstance(value, str) or len(value) > limit:
        return None
    try:
        value.encode("utf-8")
    except UnicodeEncodeError:
        return None
    allowed = "\n\r\t" if multiline else ""
    if any(ord(char) < 32 and char not in allowed for char in value):
        return None
    return value.strip()


class PrivacyRightsIntake(http.Controller):

    @http.route("/privacy/rights/intake", type="http", auth="public", methods=["POST"],
                csrf=False, save_session=False, max_content_length=MAX_BODY_BYTES)
    def rights_intake(self, **kw):
        params = request.env["ir.config_parameter"].sudo()
        enabled = str(params.get_param(
            "privacy_consent.rights_intake_enabled") or "").strip().lower() in ("1", "true")
        secret = params.get_param("privacy_consent.rights_intake_token") or ""
        if not enabled or len(secret) < TOKEN_MIN_LENGTH:
            # Not switched on, or switched on without a real secret: there is no route.
            raise NotFound()

        given = request.httprequest.headers.get(TOKEN_HEADER, "")
        if not hmac.compare_digest(given.encode(), secret.encode()):
            _logger.warning("Rights intake refused: wrong or missing token")
            return self._response(403, "error", "Forbidden")

        length = request.httprequest.content_length
        if length is None or length > MAX_BODY_BYTES:
            return self._response(413, "error", "Body too large or of unknown length")
        try:
            data = json.loads(request.httprequest.get_data(cache=False))
        except (ValueError, UnicodeDecodeError, RecursionError):
            return self._response(400, "error", "Invalid JSON")
        if not isinstance(data, dict):
            return self._response(400, "error", "Invalid JSON")

        # As the system account, like a scheduled job: the public visitor is the author
        # of nothing in the register.
        Request = request.env(user=SUPERUSER_ID)["privacy.rights.request"]
        values = {"channel": "form"}
        for key, limit in TEXT_LIMITS.items():
            value = data.get(key)
            if value is None or value == "":
                continue
            value = _clean_text(value, limit, key in MULTILINE)
            if value is None:
                return self._response(400, "error", "Invalid value: %s" % key)
            values[key] = value
        for key in ("request_type", "requester_capacity"):
            value = data.get(key)
            if value is None or value == "":
                continue
            # A list or an object is not a key of the selection, and cannot be looked up.
            if not isinstance(value, str) or value not in dict(Request._fields[key].selection):
                return self._response(400, "error", "Invalid value: %s" % key)
            values[key] = value
        if not values.get("request_type") or not values.get("requester_name"):
            return self._response(400, "error", "request_type and requester_name are required")

        company = request.env.company
        reference = values.get("external_reference")
        if reference:
            existing = Request.search([
                ("external_reference", "=", reference),
                ("company_id", "=", company.id)], limit=1)
            if existing:
                # A second delivery of the same submission opens nothing.
                return self._response(200, "ok", reference=existing.name)

        # 0 is a ceiling like another: nothing enters.
        cap = Request._int_param(
            "privacy_consent.rights_intake_hourly_cap", HOURLY_CAP_DEFAULT, 0)
        since = fields.Datetime.now() - timedelta(hours=1)
        opened = Request.search_count([("origin", "=", "intake"), ("create_date", ">=", since)])
        if opened >= cap:
            _logger.warning("Rights intake refused: hourly ceiling of %s reached", cap)
            return self._response(429, "error", "Too many requests")

        # No date of receipt is given: for the system account the register takes the day
        # it is at the company (`_acting_today`), not the server's.
        values["company_id"] = company.id
        try:
            with request.env.cr.savepoint():
                record = Request.register_request(values, origin="intake")
        except (UserError, ValidationError):
            # What the register itself refuses is a bad request, not a server error.
            return self._response(400, "error", "Invalid request")
        return self._response(201, "ok", reference=record.name)

    @staticmethod
    def _response(status, state, message=None, reference=None):
        payload = {"status": state}
        if message:
            payload["message"] = message
        if reference:
            payload["reference"] = reference
        return request.make_json_response(payload, status=status)
