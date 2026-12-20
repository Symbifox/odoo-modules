# Copyright 2026 Les services de consultation Blue Fox, Inc.
# License BUSL-1.1 (see LICENSE).
"""Le type de réservation : durée, horaire, préavis et combinaisons offertes."""

import random

from odoo import Command, api, fields, models

from .resource_booking import _heures_minutes
from .resource_calendar import _controler_en_sudo


class ResourceBookingType(models.Model):
    _name = "resource.booking.type"
    _inherit = ("mail.thread", "mail.activity.mixin")
    _description = "Type de réservation"
    _sql_constraints = (
        (
            "duration_positive",
            "CHECK(duration > 0)",
            "La durée d'une réservation doit être positive.",
        ),
    )

    def _default_resource_calendar_id(self):
        return self.env.company.resource_calendar_id

    name = fields.Char(string="Nom", required=True, index=True, translate=True)
    active = fields.Boolean(string="Actif", default=True)
    company_id = fields.Many2one(
        "res.company",
        string="Société",
        index=True,
        default=lambda self: self.env.company,
    )
    duration = fields.Float(
        string="Durée",
        required=True,
        default=0.5,
        help="Durée d'une réservation, en heures.",
    )
    slot_duration = fields.Float(
        string="Pas entre deux créneaux",
        required=True,
        default=0.5,
        help="Écart, en heures, entre deux heures de début offertes.",
    )
    modifications_deadline = fields.Float(
        string="Délai de modification",
        required=True,
        default=24,
        help="Nombre d'heures avant le début en deçà duquel on ne peut plus "
        "réserver ni modifier.",
    )
    resource_calendar_id = fields.Many2one(
        "resource.calendar",
        string="Horaire offert",
        required=True,
        index=True,
        ondelete="restrict",
        default=_default_resource_calendar_id,
    )
    combination_assignment = fields.Selection(
        [
            ("sorted", "La première libre, dans l'ordre"),
            ("random", "Au hasard"),
        ],
        string="Attribution des combinaisons",
        required=True,
        default="random",
    )
    combination_rel_ids = fields.One2many(
        "resource.booking.type.combination.rel",
        "type_id",
        string="Combinaisons offertes",
        copy=True,
    )
    alarm_ids = fields.Many2many("calendar.alarm", string="Rappels par défaut")
    categ_ids = fields.Many2many("calendar.event.type", string="Étiquettes par défaut")
    location = fields.Char(string="Lieu")
    videocall_location = fields.Char(string="Lien de la rencontre")
    requester_advice = fields.Text(string="Conseils au demandeur", translate=True)
    booking_ids = fields.One2many("resource.booking", "type_id", string="Réservations")
    booking_count = fields.Integer(
        string="Nombre de réservations", compute="_compute_booking_count"
    )

    def _compute_booking_count(self):
        comptes = dict(
            self.env["resource.booking"]._read_group(
                [("type_id", "in", self.ids)], ["type_id"], ["__count"]
            )
        )
        for type_ in self:
            type_.booking_count = comptes.get(type_, 0)

    @api.constrains("booking_ids", "resource_calendar_id", "combination_rel_ids")
    def _check_bookings_scheduling(self):
        """Un type retouché ne déloge pas ses réservations : voir la combinaison."""
        _controler_en_sudo(self, [("type_id", "in", self.ids)])

    def _get_combinations_priorized(self):
        """Les combinaisons du type, dans l'ordre où les essayer (R26)."""
        self.ensure_one()
        relations = self.combination_rel_ids
        if self.combination_assignment == "sorted":
            relations = relations.sorted("sequence")
        combinaisons = relations.mapped("combination_id")
        if self.combination_assignment == "random":
            ordre = list(combinaisons.ids)
            random.shuffle(ordre)
            combinaisons = combinaisons.browse(ordre)
        return combinaisons

    def action_open_bookings(self):
        self.ensure_one()
        action = self.env["ir.actions.actions"]._for_xml_id(
            "bf_booking.resource_booking_action"
        )
        action["domain"] = [("type_id", "=", self.id)]
        action["context"] = {
            "default_type_id": self.id,
            "default_duration": self.duration,
            "default_description": self.requester_advice,
            "default_alarm_ids": [Command.set(self.alarm_ids.ids)],
            "calendar_slot_duration": _heures_minutes(self.slot_duration),
        }
        return action
