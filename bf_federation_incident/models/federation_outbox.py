from odoo import fields, models


class FederationOutbox(models.Model):
    _inherit = "federation.outbox"

    kind = fields.Selection(
        selection_add=[("incident.share", "Instant ticket"),
                       ("incident.ticket", "Instant ticket: provider's ticket")],
        ondelete={"incident.share": "cascade", "incident.ticket": "cascade"})

    def _deliver(self):
        """The report learns whether it reached the provider, whichever pass delivered it."""
        ok, status = super()._deliver()
        if self.kind == "incident.share" and self.link_id and (ok or self.state == "failed"):
            record = self.link_id._record().exists()
            if record and record._name == "federation.incident":
                vals = {"delivery_state": "received", "delivered_at": fields.Datetime.now()} if ok \
                    else {"delivery_state": "failed"}
                record._federation_silent().write(vals)
        return ok, status
