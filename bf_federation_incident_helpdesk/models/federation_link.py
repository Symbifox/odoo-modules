from markupsafe import Markup

from odoo import _, models


class FederationLink(models.Model):
    _inherit = "federation.link"

    def _apply_message(self, data):
        """What the person writes on their report afterwards also lands on the ticket.

        Once: a message replayed after a lost answer comes back from the base as the
        one already received, and its note is not posted a second time.
        """
        ref = str((data or {}).get("sender_message_ref") or "")
        deja = bool(ref) and bool(self.message_ids.filtered(
            lambda m: m.direction == "in" and m.remote_ref == ref))
        message = super()._apply_message(data)
        if message and not deja and self.res_model == "federation.incident":
            incident = self._record().exists()
            if incident and incident.ticket_id:
                incident.ticket_id.sudo().message_post(
                    body=Markup(_("<p>On their report, from %s:</p>")) % self.peer_id.name + message.body,
                    author_id=message.author_id.id,
                    message_type="comment", subtype_xmlid="mail.mt_note")
        return message
