# License LGPL-3.0 or later (https://www.gnu.org/licenses/lgpl).
"""Time off booked in the calendar.

An all-day event tagged *Time off* (a tag whose ``bf_is_leave`` is ticked) is
time off for its organizer. It holds one absence of their contact
(``bf.partner.absence``), and bf_contact_absence_autoreply does the rest from
that absence: the out-of-office reply for the period, invitations received
during it declined, the absence shown wherever the contact is. The event is
the gesture, the absence is the record: moving the event moves the absence,
archiving or deleting it archives the absence (its responder is switched off,
its send log kept), restoring it brings the absence back.

What is left alone, on purpose:

* a timed event (an afternoon off): it closes the booking pages like any busy
  event, but a responder for the whole day would answer people the person is
  there for;
* an occurrence of a recurring event: the email responder refuses those too
  (a recurring day off would arm it for centuries);
* an organizer who is not an active internal user.

A period the absence cannot take (another absence already covers those days,
or the responder belongs to someone else's mailbox) never blocks the event:
it is said on the event's thread, and the event is saved.
"""

import logging
from datetime import timedelta

from odoo import _, api, fields, models
from odoo.exceptions import UserError, ValidationError
from odoo.osv import expression
from odoo.tools.sql import column_exists, create_column

_logger = logging.getLogger(__name__)

# Context key: the ids of the users whose time off is left out of the busy
# time (the owner of a meeting slot of a type open during time off). Only
# theirs: the other people of the combination stay away when they are away.
EXCLUDE_LEAVE = "bf_exclude_leave"
LEAVE_FIELDS = {"categ_ids", "start", "stop", "start_date", "stop_date", "allday", "active",
                "user_id", "recurrency", "recurrence_id", "show_as"}
EMAIL_ADMIN = "bf_email_management.group_email_admin"


class CalendarEvent(models.Model):
    _inherit = "calendar.event"

    bf_is_leave = fields.Boolean(
        string="Time off", compute="_compute_bf_is_leave", store=True, index=True,
        help="The event carries a time off tag.")
    bf_leave_absence_id = fields.Many2one(
        "bf.partner.absence", string="Absence", readonly=True, copy=False, ondelete="set null",
        help="The absence this time off holds for its organizer.")

    def _auto_init(self):
        # 🔴 The column is made here, empty, so that Odoo does not compute it for
        # every event at installation: the computed values are flushed with
        # ``write_date``, so every CalDAV etag moved with no journal entry.
        # Measured on a real calendar: nearly every event stamped by the install.
        # No tag is time off before this module: empty is the right value.
        if not column_exists(self.env.cr, self._table, "bf_is_leave"):
            create_column(self.env.cr, self._table, "bf_is_leave", "boolean")
        return super()._auto_init()

    @api.depends("categ_ids.bf_is_leave")
    def _compute_bf_is_leave(self):
        for event in self:
            event.bf_is_leave = any(event.categ_ids.mapped("bf_is_leave"))

    # ------------------------------------------------------------------ busy time without the time off

    @api.model
    def _search(self, domain, offset=0, limit=None, order=None, **kwargs):
        users = self.env.context.get(EXCLUDE_LEAVE)
        if users:
            domain = expression.AND([
                domain or [], ["|", ("bf_is_leave", "=", False), ("user_id", "not in", list(users))]])
        return super()._search(domain, offset=offset, limit=limit, order=order, **kwargs)

    # ------------------------------------------------------------------ writes

    @api.model_create_multi
    def create(self, vals_list):
        events = super().create(vals_list)
        leaves = events.filtered("bf_is_leave")
        leaves._bf_leave_busy()
        leaves._bf_leave_sync()
        return events

    def write(self, vals):
        if not LEAVE_FIELDS & set(vals):
            return super().write(vals)
        before = self.filtered(lambda e: e.bf_is_leave or e.bf_leave_absence_id)
        result = super().write(vals)
        touched = before | self.filtered("bf_is_leave")
        touched.filtered("bf_is_leave")._bf_leave_busy()
        touched._bf_leave_sync()
        return result

    def unlink(self):
        absences = self.sudo().bf_leave_absence_id.filtered("active")
        result = super().unlink()
        if absences:
            # Archived, not deleted: the responder it armed keeps its send log.
            absences.write({"active": False})
        return result

    def _bf_leave_busy(self):
        """Time off is always busy: free, it would leave the booking pages open."""
        free = self.filtered(lambda e: e.show_as != "busy")
        if free:
            super(CalendarEvent, free).write({"show_as": "busy"})

    # ------------------------------------------------------------------ the absence

    def _bf_leave_person(self):
        """The organizer, when time off can be theirs: an active internal user."""
        self.ensure_one()
        user = self.sudo().user_id
        if not user or user.share or not user.active or user._is_superuser():
            return self.env["res.users"]
        return user

    def _bf_leave_wanted(self):
        self.ensure_one()
        return bool(
            self.active and self.bf_is_leave and self.allday and self.start_date
            and not self.recurrency and not self.recurrence_id and self._bf_leave_person())

    def _bf_leave_may_arm(self, person):
        """Whether whoever writes may set this person's out-of-office reply.

        🔴 Read on ``env.user``, which ``sudo()`` keeps:
        bf_contact_absence_autoreply lets any superuser write arm, and a
        calendar pull or an automated action runs as superuser on behalf of
        whoever changed the calendar. The person, an email administrator or an
        administrator may; the system account (crons, pulls) only switches off.
        """
        actor = self.env.user
        if actor._is_superuser() or actor.share:
            return False
        return actor == person or actor.has_group(EMAIL_ADMIN) or actor.has_group("base.group_system")

    def _bf_leave_too_long(self):
        """Longer than the ceiling of the detection by title (90 days unless set)."""
        self.ensure_one()
        days = ((self.stop_date or self.start_date) - self.start_date).days + 1
        return days > self.env["bf.email.absence"].sudo()._calendar_max_days()

    def _bf_leave_sync(self):
        """Create, move or archive the absence each time off holds.

        🔴 The absence is written with the rights of whoever writes the event,
        never as superuser: arming a responder writes to people under the
        absent person's name, and bf_contact_absence_autoreply lets only them
        (or an email administrator) do it. A colleague who tags someone else's
        event gets a note on the event, not their responder. Switching it off
        (archiving the absence) is left to anyone who may change the event.
        """
        Absence = self.env["bf.partner.absence"]
        for event in self:
            absence = event.sudo().bf_leave_absence_id
            if not event._bf_leave_wanted():
                if absence.active:
                    absence.write({"active": False})
                continue
            person = event._bf_leave_person()
            if absence and absence.partner_id != person.partner_id:
                # Handed to someone else: the former
                # organizer's absence, and the reply it armed, end here.
                absence.write({"active": False})
                super(CalendarEvent, event.sudo()).write({"bf_leave_absence_id": False})
                absence = Absence.sudo().browse()
            if event._bf_leave_too_long():
                if absence.active:
                    absence.write({"active": False})
                event._bf_leave_report(_(
                    "it lasts more than %s days; check its dates.",
                    self.env["bf.email.absence"].sudo()._calendar_max_days()))
                continue
            if not event._bf_leave_may_arm(person):
                # Someone else's hand neither sets nor moves the reply.
                if not (absence.active and absence.date_from == event.start_date
                        and absence.date_to == (event.stop_date or event.start_date)):
                    event._bf_leave_report(_(
                        "only %s, an email administrator or an administrator may set "
                        "their out-of-office reply.", person.name))
                continue
            absence = absence.with_env(self.env)
            vals = {
                "partner_id": person.partner_id.id,
                "date_from": event.start_date,
                "date_to": event.stop_date or event.start_date,
                "active": True,
            }
            try:
                with self.env.cr.savepoint():
                    # The reply armed by its title (bf_email_management) gives
                    # way to this one; rolled back with it if this one fails.
                    self.env["bf.email.absence"].sudo().search([
                        ("source", "=", "calendar"), ("calendar_event_id", "=", event.id),
                    ]).write({"active": False})
                    if absence:
                        absence.write(vals)
                    else:
                        # No reminder: bf_contact_absence would
                        # set a « check in on their return » on the person's own
                        # contact, quoting their last email.
                        absence = Absence.create(dict(
                            vals, nature="vacation", autoreply=True, autoreply_decline_meetings=True,
                            reminder=False, note=_("Time off booked in the calendar")))
                        super(CalendarEvent, event.sudo()).write({"bf_leave_absence_id": absence.id})
            except (UserError, ValidationError) as error:
                event._bf_leave_report(error)
                continue
            # The declining of invitations spares only the event it knows of:
            # the person's own time off is accepted, never declined.
            event.sudo().attendee_ids.filtered(
                lambda a, p=person.partner_id: a.partner_id == p and a.state == "needsAction",
            ).write({"state": "accepted"})

    def _bf_leave_report(self, error):
        """Say on the event why its absence could not follow, without blocking the save."""
        self.ensure_one()
        _logger.info("bf_calendar_leave: time off %s holds no absence: %s", self.id, error)
        self.sudo().message_post(
            body=_("This time off does not set your absence: %s", str(error)[:500]),
            subtype_xmlid="mail.mt_note")

    # ------------------------------------------------------------------ booking pages

    @api.model
    def _bf_leave_days(self, users, first_day, last_day):
        """``{user id: set of dates}`` of their time off between two dates, included."""
        if not users:
            return {}
        events = self.sudo().search([
            ("bf_is_leave", "=", True),
            ("allday", "=", True),
            ("user_id", "in", users.ids),
            ("start_date", "<=", last_day),
            ("stop_date", ">=", first_day),
        ])
        days = {}
        for event in events:
            day = max(event.start_date, first_day)
            end = min(event.stop_date or event.start_date, last_day)
            while day <= end:
                days.setdefault(event.user_id.id, set()).add(day)
                day += timedelta(days=1)
        return days
