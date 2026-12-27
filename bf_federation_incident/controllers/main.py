from odoo import http
from odoo.http import request


class InstantTicketController(http.Controller):

    @http.route("/bf_federation_incident/report", type="json", auth="user", methods=["POST"])
    def report(self, **payload):
        """The dialog's « ⚡ Instant ticket » button.

        ⚠️ Under the test server, every request shares one cursor: delivering from
        inside a request would wait on itself until the timeout. The outbox takes
        over there, as it does whenever the provider doesn't answer.
        """
        deliver_now = not request.env.registry.in_test_mode()
        return request.env["federation.incident"]._report_from_client(payload, deliver_now=deliver_now)
