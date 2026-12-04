# Copyright 2026 Les services de consultation Blue Fox, Inc.
# License BUSL-1.1 (see LICENSE).
"""Les réservations d'un contact."""

from odoo import Command, fields, models


class ResPartner(models.Model):
    _inherit = "res.partner"

    resource_booking_ids = fields.Many2many(
        "resource.booking",
        "res_partner_resource_booking_rel",
        "res_partner_id",
        "resource_booking_id",
        string="Réservations",
        copy=False,
    )
    resource_booking_count = fields.Integer(
        string="Nombre de réservations", compute="_compute_resource_booking_count"
    )

    def _compute_resource_booking_count(self):
        comptes = dict(
            self.env["resource.booking"]._read_group(
                [("partner_ids", "in", self.ids)], ["partner_ids"], ["__count"]
            )
        )
        for partenaire in self:
            partenaire.resource_booking_count = comptes.get(partenaire, 0)

    def action_view_resource_booking(self):
        action = self.env["ir.actions.actions"]._for_xml_id(
            "bf_booking.resource_booking_action"
        )
        action["context"] = {
            "default_partner_ids": [Command.set(self.ids)],
            "search_default_partner_ids": self[:1].id,
        }
        action["domain"] = [("partner_ids", "in", self.ids)]
        return action
