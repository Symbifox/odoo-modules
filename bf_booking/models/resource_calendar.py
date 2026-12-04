# Copyright 2026 Les services de consultation Blue Fox, Inc.
# License BUSL-1.1 (see LICENSE).
"""Horaires et ressources : les rendez-vous déjà pris comptent comme des absences."""

import pytz

from odoo import api, fields, models

from odoo.addons.resource.models.utils import Intervals

from .resource_booking import _availability_is_fitting


class Busy(Exception):
    """Signal : la ressource est occupée par l'événement examiné."""


def _utc_naif(valeur):
    return valeur.astimezone(pytz.utc).replace(tzinfo=None)


class ResourceCalendar(models.Model):
    _inherit = "resource.calendar"

    @api.constrains("attendance_ids", "leave_ids", "global_leave_ids", "tz")
    def _check_bookings_scheduling(self):
        """Un horaire retouché ne doit pas déloger une réservation confirmée à venir."""
        reservations = self.env["resource.booking"].search(
            [
                ("state", "=", "confirmed"),
                ("stop", ">=", fields.Datetime.now()),
                "|",
                ("combination_id.forced_calendar_id", "in", self.ids),
                ("combination_id.resource_ids.calendar_id", "in", self.ids),
            ]
        )
        reservations._check_scheduling()

    @api.model
    def _calendar_event_busy_intervals(
        self, start_dt, end_dt, resource, analyzed_booking_id
    ):
        """Les heures où des événements d'agenda retiennent cette ressource.

        Deux sources d'événements, cherchées l'une après l'autre puis réunies :
        ceux des réservations dont la combinaison compte la ressource, et, pour
        une ressource qui est un usager actif, ceux de son propre agenda (il
        organise, ou il participe sans avoir décliné). L'événement de la
        réservation analysée est toujours mis de côté.
        """
        Evenement = self.env["calendar.event"]
        if not resource:
            return Intervals([])
        fenetre = [
            ("active", "=", True),
            ("start", "<", _utc_naif(end_dt)),
            ("stop", ">", _utc_naif(start_dt)),
        ]
        par_reservation = Evenement.search(
            fenetre
            + [("resource_booking_ids.combination_id.resource_ids", "in", resource.ids)]
        )
        par_agenda = Evenement
        usager = resource.user_id if resource.resource_type == "user" else None
        if usager and usager.active:
            par_agenda = Evenement.search(
                fenetre
                + [
                    "|",
                    ("user_id", "=", usager.id),
                    (
                        "attendee_ids",
                        "any",
                        [
                            ("partner_id", "=", usager.partner_id.id),
                            ("state", "!=", "declined"),
                        ],
                    ),
                ]
            )
        retenus = (par_reservation | par_agenda).filtered(
            lambda ev: analyzed_booking_id not in ev.resource_booking_ids.ids
        )
        fuseau = start_dt.tzinfo or pytz.utc
        rien = self.env["resource.calendar.leaves"]
        return Intervals(
            [
                (
                    pytz.utc.localize(ev.start).astimezone(fuseau),
                    pytz.utc.localize(ev.stop).astimezone(fuseau),
                    rien,
                )
                for ev in retenus
            ]
        )

    def _leave_intervals_batch(
        self, start_dt, end_dt, resources=None, domain=None, tz=None, any_calendar=False
    ):
        """Pendant l'analyse d'une réservation, les rendez-vous sont des absences."""
        absences = super()._leave_intervals_batch(
            start_dt,
            end_dt,
            resources=resources,
            domain=domain,
            tz=tz,
            any_calendar=any_calendar,
        )
        analysee = self.env.context.get("analyzing_booking")
        if analysee is None or analysee is False or not resources:
            return absences
        for ressource in resources:
            occupe = self._calendar_event_busy_intervals(
                start_dt, end_dt, ressource, analysee
            )
            if occupe:
                absences[ressource.id] = absences[ressource.id] | occupe
        return absences


class ResourceResource(models.Model):
    _inherit = "resource.resource"

    @api.constrains("calendar_id", "resource_type", "tz", "user_id")
    def _check_bookings_scheduling(self):
        """Une ressource retouchée ne déloge pas les réservations qui la tiennent."""
        self.env["resource.booking"].search(
            [("combination_id.resource_ids", "in", self.ids)]
        )._check_scheduling()

    def is_available(self, start_dt, end_dt, domain=None, tz=None):
        """Vrai si la ressource est libre sur tout le créneau, rendez-vous compris."""
        self.ensure_one()
        horaire = self.calendar_id
        if not horaire:
            return False
        libre = horaire.with_context(analyzing_booking=-1)._work_intervals_batch(
            start_dt, end_dt, self, domain=domain, tz=tz
        )[self.id]
        return _availability_is_fitting(libre, start_dt, end_dt)
