from odoo import _, api, fields, models
from odoo.exceptions import ValidationError


class FederationPeer(models.Model):
    _inherit = "federation.peer"

    # --- On the managed side: this peer is our IT provider ---------------------------
    incident_provider = fields.Boolean(
        string="Our IT provider", tracking=True,
        help="Error dialogs here offer « ⚡ Instant ticket with <this peer> ». One click "
             "hands the error to this peer, without what looks like personal data. "
             "One provider per company.")
    incident_scope = fields.Selection(
        [("crash", "Crashes only"), ("all", "Crashes and warnings")],
        string="Offer the button on", default="crash", required=True, tracking=True,
        help="Warnings are the messages Odoo raises on purpose: a missing field, a "
             "refused access, a rule that blocks. Opening them to tickets helps people "
             "who are stuck, and brings more tickets.")
    incident_ready = fields.Boolean(
        string="Provider accepts instant tickets", compute="_compute_incident_ready",
        help="The peer announced it can receive instant tickets. If not, it doesn't "
             "have the module yet: once it does, testing the connection refreshes it.")
    incident_count = fields.Integer(string="Instant tickets", compute="_compute_incident_count")

    @api.depends("state", "accepted_kinds")
    def _compute_incident_ready(self):
        for peer in self:
            peer.incident_ready = peer.state == "active" and peer.accepts("incident.share")

    def _compute_incident_count(self):
        Incident = self.env["federation.incident"]
        for peer in self:
            peer.incident_count = Incident.search_count([("federation_peer_id", "=", peer.id)]) if peer.id else 0

    @api.constrains("incident_provider", "company_id")
    def _check_one_incident_provider(self):
        for peer in self.filtered("incident_provider"):
            others = self.search([("id", "!=", peer.id), ("incident_provider", "=", True),
                                  ("company_id", "=", peer.company_id.id)])
            if others:
                raise ValidationError(_("%(company)s already hands its errors to %(other)s: "
                                        "one IT provider per company.") % {
                    "company": peer.company_id.name or _("This instance"), "other": others[0].name})

    @api.model
    def _incident_providers(self, companies):
        """The active providers of these companies that can receive an instant ticket."""
        peers = self.sudo().search([
            ("incident_provider", "=", True), ("state", "=", "active"),
            "|", ("company_id", "=", False), ("company_id", "in", companies.ids)], order="id")
        return peers.filtered(lambda p: p.accepts("incident.share"))

    def write(self, vals):
        res = super().write(vals)
        if vals.get("incident_provider") or vals.get("inbound_policy") == "listed":
            self._incident_accept_inbound()
        return res

    @api.model_create_multi
    def create(self, vals_list):
        peers = super().create(vals_list)
        peers.filtered("incident_provider")._incident_accept_inbound()
        return peers

    def _incident_accept_inbound(self):
        """A provider must be able to tell us where its ticket stands.

        With « only what is ticked », the ticket's progress would be refused on
        arrival and the person who reported would never hear back.
        """
        model = self.env["ir.model"].sudo()._get("federation.incident")
        for peer in self.filtered(lambda p: p.incident_provider and p.inbound_policy == "listed"):
            if model not in peer.inbound_model_ids:
                peer.sudo().inbound_model_ids = [(4, model.id)]

    def action_view_incidents(self):
        self.ensure_one()
        action = self.env["ir.actions.act_window"]._for_xml_id(
            "bf_federation_incident.action_federation_incident")
        action["domain"] = [("federation_peer_id", "=", self.id)]
        action["context"] = {}
        return action
