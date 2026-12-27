"""A received instant ticket becomes a helpdesk ticket, one per distinct error."""

from datetime import timedelta

from markupsafe import Markup

from odoo import _, fields, models
from odoo.tools import email_normalize

from odoo.addons.bf_federation_incident.models.federation_incident import cap

#: The provider tells the client its ticket number a little after the share, not
#: during it: the client records our reference only once our answer reaches it,
#: and a status arriving before that would be refused as an unknown link.
TICKET_NOTICE_DELAY = timedelta(seconds=60)


class FederationIncident(models.Model):
    _inherit = "federation.incident"

    ticket_id = fields.Many2one("helpdesk.ticket", string="Helpdesk ticket", readonly=True,
                                index=True, ondelete="set null", copy=False)

    def _incident_received(self, peer, note):
        super()._incident_received(peer, note)
        for incident in self.filtered(lambda i: i.direction == "received"):
            ticket = incident._incident_open_ticket(peer)
            if ticket:
                incident._federation_silent().write({"ticket_id": ticket.id})
                count = self.sudo().search_count([("ticket_id", "=", ticket.id)])
                ticket.sudo().message_post(
                    body=Markup(_("<p>Same error again at %(peer)s, reported by <b>%(who)s</b> "
                                  "(%(count)s reports on this ticket).</p>")) % {
                        "peer": peer.name, "who": incident.reporter_name or _("someone"),
                        "count": count},
                    message_type="comment", subtype_xmlid="mail.mt_note")
            else:
                ticket = incident._incident_create_ticket(peer)
                incident._federation_silent().write({"ticket_id": ticket.id})

    def _incident_linked(self, link):
        super()._incident_linked(link)
        self._incident_push_ticket(delay=TICKET_NOTICE_DELAY)

    def _incident_open_ticket(self, peer):
        """The open ticket that already carries this error from this client, if any."""
        self.ensure_one()
        if not self.fingerprint:
            return self.env["helpdesk.ticket"]
        sibling = self.sudo().search([
            ("id", "!=", self.id), ("direction", "=", "received"),
            ("federation_peer_id", "=", peer.id), ("fingerprint", "=", self.fingerprint),
            ("ticket_id", "!=", False), ("ticket_id.stage_id.closed", "=", False)],
            order="id desc", limit=1)
        return sibling.ticket_id

    def _incident_partner(self, peer):
        """The person who reported it, inside the client's organisation and nowhere else.

        🔴 The name and address come from the peer. Matching them against every
        contact here would let one client attach its report, and our replies, to a
        person of another client's organisation. The search is bounded to the
        peer's own organisation, and a person not found there is created there.
        """
        self.ensure_one()
        Partner = self.env["res.partner"].sudo()
        org = peer.partner_id
        if not org:
            peer.sudo()._ensure_partner()
            org = peer.partner_id
        # Normalised, or nothing: the address comes from the peer, and a mail template
        # (the ticket's closing one) may write to it.
        email = email_normalize(self.reporter_email or "")
        if not email or not org:
            return org
        # ⚠️ Not `commercial_partner_id`: in production, the client's company record
        # had that stored field empty, so no contact ever matched and every report
        # created the same person again. `child_of` follows `parent_id` itself.
        person = Partner.search([("email_normalized", "=", email), ("id", "child_of", org.id)], limit=1)
        if person:
            return person
        return Partner.create({
            "name": self.reporter_name or email, "email": email, "parent_id": org.id, "type": "contact",
        })

    def _incident_ticket_description(self, peer):
        self.ensure_one()
        rows = [
            (_("Reported by"), f"{self.reporter_name or '?'} <{self.reporter_email or '?'}>"),
            (_("Client"), peer.name),
            (_("Occurred on"), fields.Datetime.to_string(self.occurred_at) + " UTC" if self.occurred_at else ""),
            (_("Page"), self.page or ""),
            (_("Model"), self.res_model or ""),
            (_("Dialog"), self.error_title or ""),
            (_("Exception"), self.exception_name or ""),
            (_("Odoo"), self.odoo_version or ""),
            (_("Browser"), self.user_agent or ""),
        ]
        body = Markup("<table class='table table-sm'>")
        for label, value in rows:
            if value:
                body += Markup("<tr><th>%s</th><td>%s</td></tr>") % (label, value)
        body += Markup("</table>")
        if self.message:
            body += Markup("<p><b>%s</b></p><pre>%s</pre>") % (_("Message"), self.message)
        if self.modules:
            body += Markup("<p><b>%s</b></p><pre>%s</pre>") % (_("Modules involved"), self.modules)
        if self.traceback:
            body += Markup("<p><b>%s</b></p><pre>%s</pre>") % (_("Technical details"), self.traceback)
        return body

    def _incident_create_ticket(self, peer):
        self.ensure_one()
        partner = self._incident_partner(peer)
        team = peer.incident_team_id
        channel = self.env.ref("bf_federation_incident_helpdesk.helpdesk_ticket_channel_instant",
                               raise_if_not_found=False)
        company = team.company_id or peer.company_id or self.env.company
        vals = {
            "name": cap(f"⚡ {peer.name} · {self.name}", 200),
            "description": self._incident_ticket_description(peer),
            "partner_id": partner.id or False,
            "partner_name": self.reporter_name or partner.name or "",
            "partner_email": email_normalize(self.reporter_email or "") or "",
            "team_id": team.id or False,
            "company_id": company.id,
            "channel_id": channel.id if channel else False,
        }
        # A ticket opened by a client's report is an ordinary ticket: the helpdesk's
        # own notifications, acknowledgements and triage apply. The silence the
        # federation keeps for its mirrors stops at the mirror.
        Ticket = self.env["helpdesk.ticket"].sudo().with_company(company).with_context(
            federation_inbound=False, tracking_disable=False, mail_create_nolog=False,
            mail_create_nosubscribe=False, mail_auto_subscribe_no_notify=False, mail_notrack=False,
            mail_activity_automation_skip=False)
        return Ticket.create(vals)

    def _incident_push_ticket(self, delay=None):
        """Send the ticket's number and stage to the client that reported it.

        The stage is named in the reporter's language when it is installed here.
        """
        now = fields.Datetime.now()
        langs = {lang for lang, _name in self.env["res.lang"].get_installed()}
        for incident in self.sudo().filtered(lambda i: i.direction == "received" and i.ticket_id):
            link = incident._federation_link()
            if not link or not link.active or link.origin != "remote":
                continue
            ticket = incident.ticket_id
            if incident.lang in langs:
                ticket = ticket.with_context(lang=incident.lang)
            entry = link.peer_id._enqueue("incident.ticket", {
                "number": ticket.number or "",
                "stage": ticket.stage_id.name or "",
                "closed": bool(ticket.stage_id.closed),
            }, link)
            if delay:
                entry.write({"next_attempt": now + delay})
