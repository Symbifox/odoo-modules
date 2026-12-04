# Copyright 2026 Les services de consultation Blue Fox, Inc.
# License BUSL-1.1 (see LICENSE).
"""Activités de catégorie « Réservation » : elles s'ouvrent sur une réservation."""

from odoo import Command, _, fields, models
from odoo.exceptions import UserError
from odoo.tools import is_html_empty


class MailActivityType(models.Model):
    _inherit = "mail.activity.type"

    category = fields.Selection(
        selection_add=[("resource_booking", "Réservation")],
        ondelete={"resource_booking": "set default"},
    )


class MailActivity(models.Model):
    _inherit = "mail.activity"

    booking_id = fields.Many2one(
        "resource.booking", string="Réservation", ondelete="cascade"
    )

    def action_open_resource_booking(self):
        """Ouvrir la réservation de l'activité, ou un formulaire neuf pré-rempli."""
        self.ensure_one()
        action = self.env["ir.actions.actions"]._for_xml_id(
            "bf_booking.resource_booking_action"
        )
        action.update(
            {
                "view_mode": "form",
                "views": [(False, "form")],
                "target": "current",
                "res_id": self.booking_id.id,
                "context": {
                    "default_activity_type_id": self.activity_type_id.id,
                    "default_name": self.summary or self.res_name,
                    "default_description": self.note
                    if not is_html_empty(self.note)
                    else False,
                    "default_booking_activity_ids": [Command.set(self.ids)],
                },
            }
        )
        if not self.booking_id:
            action.pop("res_id")
        return action

    def _action_done(self, feedback=False, attachment_ids=None):
        # Lues AVANT : l'activité faite disparaît.
        reservations = (
            self.mapped("booking_id") if feedback else self.env["resource.booking"]
        )
        result = super()._action_done(feedback=feedback, attachment_ids=attachment_ids)
        for reservation in reservations:
            reservation.description = reservation._description_avec_commentaire(
                feedback
            )
        return result


class MailActivitySchedule(models.TransientModel):
    _inherit = "mail.activity.schedule"

    def action_open_resource_booking(self):
        self.ensure_one()
        if self.is_batch_mode:
            raise UserError(
                _(
                    "On ouvre une réservation pour un seul document à la fois : "
                    "sélectionnez-en un seul."
                )
            )
        activites = self._action_schedule_activities()
        return activites[:1].action_open_resource_booking()
