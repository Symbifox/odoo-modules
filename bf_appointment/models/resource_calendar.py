"""Booking availability: which calendar events hold a resource.

``_calendar_event_busy_intervals`` is written here in full and replaces the
core one (no ``super()``). Two rules shape it:

1. a person-resource is held by their own agenda only when the event is marked
   busy. Google-synced all-day events ("Bureau", working location,
   "Occupé(e)") arrive with show_as='free' and the synced user as attendee,
   stored 08:00→18:00 UTC = 4h→14h Montréal. Counted as busy, they silently
   removed every workday morning from the public slot picker (reported by a
   tenant, 2026-07-03: the "Questionnaire d'audit initial" type only ever
   offered 14h/14h30/15h starts Mon-Thu and nothing on Fridays);
2. a booking whose type carries ``slot_capacity > 1`` only closes the slot once
   that many bookings sit on it. Below the cap the slot stays on offer, which
   is what an open house or a group intake needs. With the default capacity of
   1, a single booking closes the slot.

For a person-resource, only the events their partner is invited to are looked
at, whatever would make them busy.
"""

from pytz import UTC

from odoo import api, fields, models

from odoo.addons.resource.models.utils import Intervals

from .resource_resource import check_bookings_as_sudo


class ResourceCalendar(models.Model):
    _inherit = "resource.calendar"

    @api.constrains("attendance_ids", "global_leave_ids", "leave_ids", "tz")
    def _check_bookings_scheduling(self):
        """Même contrôle que le cœur, rejoué en sudo : voir `resource_resource.py`.

        Sans lui, créer une société (qui crée son horaire) ou retoucher un
        horaire de travail levait une AccessError pour un administrateur
        sans groupe Réservations.
        """
        return check_bookings_as_sudo(
            self,
            lambda records: super()._check_bookings_scheduling(),
            ["|",
             ("combination_id.forced_calendar_id", "in", self.ids),
             ("combination_id.resource_ids.calendar_id", "in", self.ids)],
        )

    @api.model
    def _calendar_event_busy_intervals(
            self, start_dt, end_dt, resource, analyzed_booking_id):
        """Les heures où des événements d'agenda retiennent `resource`.

        Remplace la méthode du cœur, sans `super()` : voir la docstring du
        module. Fenêtre à bornes incluses, comparée en UTC.
        """
        if start_dt.tzinfo is None or end_dt.tzinfo is None:
            raise ValueError(
                "Il faut des dates situées dans un fuseau.")
        if not resource:
            return Intervals([])
        usager = self.env["res.users"]
        if resource.resource_type == "user":
            usager = resource.user_id
        personne = bool(usager) and usager.active
        domaine = [
            ("active", "=", True),
            ("start", "<=", end_dt.astimezone(UTC).replace(tzinfo=None)),
            ("stop", ">=", start_dt.astimezone(UTC).replace(tzinfo=None)),
        ]
        if personne:
            domaine.append(("partner_ids", "in", usager.partner_id.ids))
        candidats = self.env["calendar.event"].search(domaine)

        def tenu_par_une_reservation(evenement):
            reservations = evenement.resource_booking_ids
            if resource not in reservations.combination_id.resource_ids:
                return False
            return not self._bf_slot_has_room(
                evenement, reservations, resource, analyzed_booking_id)

        def tenu_par_son_agenda(evenement):
            if not personne or evenement.show_as != "busy":
                return False
            if evenement.user_id == usager:
                return True
            return any(
                participant.partner_id == usager.partner_id
                and participant.state != "declined"
                for participant in evenement.attendee_ids
            )

        def occupe(evenement):
            if analyzed_booking_id in evenement.resource_booking_ids.ids:
                return False
            return tenu_par_une_reservation(evenement) or tenu_par_son_agenda(evenement)

        rien = self.env["resource.calendar.leaves"]
        return Intervals([
            (
                fields.Datetime.context_timestamp(self, evenement.start),
                fields.Datetime.context_timestamp(self, evenement.stop),
                rien,
            )
            for evenement in candidats
            if occupe(evenement)
        ])

    @api.model
    def _bf_slot_has_room(self, event, bookings, resource, analyzed_booking_id):
        """Reste-t-il de la place sur le créneau que cet événement occupe?

        Faux (donc « occupé ») dans le cas usuel, où une réservation retient le
        créneau pour elle seule. Vrai tant que le plafond du type n'est pas
        atteint, quand ce plafond est déclaré au-delà de 1.

        Le plafond est lu sur le TYPE, et le plus petit gagne quand plusieurs
        types se rencontrent sur un même événement : une place promise par un
        type ne se prend pas sur le dos d'un autre.

        ⚠️ Le comptage est fait en `sudo()`. Un visiteur anonyme ne peut pas
        lire les réservations des autres, et sans ça il verrait toujours de la
        place. Rien de ce qui est lu ne sort d'ici : seul un nombre est comparé
        au plafond.
        """
        types = bookings.mapped("type_id")
        capacities = [t.slot_capacity or 1 for t in types]
        capacity = min(capacities) if capacities else 1
        if capacity <= 1:
            return False
        domain = [
            ("type_id", "in", types.ids),
            ("state", "!=", "canceled"),
            ("start", "<", event.stop),
            ("stop", ">", event.start),
            ("combination_id.resource_ids", "in", resource.ids),
        ]
        if analyzed_booking_id and analyzed_booking_id > 0:
            domain.append(("id", "!=", analyzed_booking_id))
        taken = self.env["resource.booking"].sudo().search_count(domain)
        return taken < capacity
