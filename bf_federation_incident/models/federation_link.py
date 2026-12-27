from odoo import api, models


class FederationLink(models.Model):
    _inherit = "federation.link"

    @api.model
    def _receive_share(self, peer, kind, sender_ref, card):
        link = super()._receive_share(peer, kind, sender_ref, card)
        if link and link.res_model == "federation.incident":
            record = link._record().exists()
            if record:
                record._incident_linked(link)
        return link
