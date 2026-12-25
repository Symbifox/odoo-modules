# License LGPL-3.0 or later (https://www.gnu.org/licenses/lgpl).
"""Time off on the booking pages.

Two boxes on an appointment type, both off until ticked:

* **Open during my time off** (the VIP types): during time off, the person's
  meeting slots (bf_calendar_block_appointment) stay bookable through this
  type, public holidays included. Their working hours stay closed: only the
  slots they chose open. Every other busy event still closes the slot.
* **Show my time off**: a day off is listed on the booking page as « On time
  off » instead of being left out, when nobody who could take the
  appointment is there that day.
"""

from datetime import timedelta

from dateutil.relativedelta import relativedelta

from odoo import fields, models

from .calendar_event import EXCLUDE_LEAVE


class ResourceCalendar(models.Model):
    _inherit = "resource.calendar"

    def _leave_intervals_batch(self, start_dt, end_dt, resources=None, domain=None, tz=None,
                               any_calendar=False):
        # Under the key, a public holiday (a leave of no resource) does not close
        # the meeting slots of a type open during time off, for the person who
        # laid them only: a slot laid on a holiday is an opening they chose.
        # Their own leaves still count, and so does the holiday of everyone
        # else in the combination.
        result = super()._leave_intervals_batch(start_dt, end_dt, resources=resources,
                                                domain=domain, tz=tz, any_calendar=any_calendar)
        users = self.env.context.get(EXCLUDE_LEAVE)
        mine = resources.filtered(lambda r: r.user_id.id in users) if users and resources else None
        if mine:
            sans_feries = list(domain if domain is not None else [("time_type", "=", "leave")])
            sans_feries.append(("resource_id", "!=", False))
            propres = super()._leave_intervals_batch(start_dt, end_dt, resources=mine,
                                                     domain=sans_feries, tz=tz, any_calendar=any_calendar)
            for resource in mine:
                result[resource.id] = propres[resource.id]
        return result


class ResourceBookingType(models.Model):
    _inherit = "resource.booking.type"

    bf_open_during_leave = fields.Boolean(
        string="Open during my time off",
        help="During time off, the meeting slots of the people of this type stay bookable "
             "through it, public holidays included. Their working hours stay closed.")
    bf_show_leave = fields.Boolean(
        string="Show my time off",
        help="A day off is shown on the booking page as « On time off » instead of being "
             "left out, when nobody who could take the appointment is there that day.")


class ResourceBooking(models.Model):
    _inherit = "resource.booking"

    def _get_intervals(self, start_dt, end_dt, combination=None):
        result = super()._get_intervals(start_dt, end_dt, combination=combination)
        if not self[:1].type_id.bf_open_during_leave:
            return result
        combinaisons = self._combinaisons_analysees(combination).with_context(
            **self._contexte_d_analyse())
        personnes = combinaisons.mapped("resource_ids").filtered(
            lambda r: r.resource_type == "user" and r.user_id)
        if not personnes:
            return result
        plages = self.env["calendar.event"]._bf_plages_ouvertes(
            personnes.mapped("user_id"), start_dt, end_dt)
        if not plages:
            return result
        for combinaison in combinaisons:
            for ressource in combinaison.resource_ids:
                if ressource.resource_type != "user" or not ressource.user_id:
                    continue
                ouvertes = plages.get(ressource.user_id.id)
                if not ouvertes:
                    continue
                # Free time of the whole combination, computed without THIS
                # person's time off and public holidays only: a slot of theirs
                # opens when everyone else needed is there. Public
                # holidays as everywhere in bf_booking (``exclude_public_holidays``),
                # the global leaves dropped for them under EXCLUDE_LEAVE (above).
                libres = combinaison.with_context(
                    exclude_public_holidays=True, **{EXCLUDE_LEAVE: (ressource.user_id.id,)},
                )._get_intervals(start_dt, end_dt)
                result |= ouvertes & libres
        return result

    def _sync_meeting(self):
        super()._sync_meeting()
        # A slot opened during time off is accepted by the person on leave who
        # opened it: the declining of invitations of their absence would
        # otherwise decline the very appointment they offered.
        for booking in self.filtered(lambda b: b.type_id.bf_open_during_leave and b.meeting_id
                                     and b.start):
            personnes = booking.combination_id.resource_ids.filtered(
                lambda r: r.resource_type == "user" and r.user_id).user_id
            for user in personnes:
                day = booking._jour_du_debut_chez(user)
                if day not in self.env["calendar.event"]._bf_leave_days(user, day, day).get(user.id, ()):
                    continue
                booking.meeting_id.sudo().attendee_ids.filtered(
                    lambda a, p=user.partner_id: a.partner_id == p and a.state == "needsAction",
                ).write({"state": "accepted"})

    def _bf_leave_days_shown(self, values):
        """Days of the month on screen to show as time off, from today on.

        ``values``: ``start`` and ``now`` of the portal calendar. Called by the
        page's template, not added to ``_get_calendar_context``, whose keys
        bf_booking holds fixed (its test R16).
        """
        self.ensure_one()
        if not self.type_id.bf_show_leave:
            return []
        start = values["start"].date()
        first = max(start, values["now"].date())
        last = (start + relativedelta(months=1)) - timedelta(days=1)
        if first > last:
            return []
        combinaisons = self.combination_id or self.type_id.combination_rel_ids.combination_id
        groupes = [c.resource_ids.filtered(lambda r: r.resource_type == "user" and r.user_id).user_id
                   for c in combinaisons]
        if not groupes or not all(groupes):
            # A combination without a person (a room) is never on time off.
            return []
        conges = self.env["calendar.event"]._bf_leave_days(
            self.env["res.users"].union(*groupes), first, last)
        jours = []
        day = first
        while day <= last:
            # Off only when EVERY combination has someone away that day.
            if all(any(day in conges.get(u.id, ()) for u in groupe) for groupe in groupes):
                jours.append(day)
            day += timedelta(days=1)
        return jours
