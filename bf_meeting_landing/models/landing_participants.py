"""The page by identity, and the people it lets in.

Two kinds of links:
- `/rencontre/<token>` (the emails): holding it proves the invitation.
- `/rencontre/acces/<id>` (shared surfaces: the appointment's confirmation
  page): it proves nothing. Before a session of an allowed internal user or a
  code, it shows NOTHING of the meeting, and answers the same for an id that
  does not exist: ids are guessed.

Readers (`bf_landing_reader_ids`): people the organizer gave access to the page
without inviting them. They receive codes like a guest, nothing else.
"""

import logging

from odoo import api, fields, models

_logger = logging.getLogger(__name__)

ACCESS_ROUTE = "/rencontre/acces/"


class CalendarEvent(models.Model):
    _inherit = "calendar.event"

    # Who may read the page without being invited. Same guard as the
    # token: it widens who reads the agenda and the report.
    bf_landing_reader_ids = fields.Many2many(
        "res.partner", "bf_landing_event_reader_rel", "event_id", "partner_id",
        string="Page readers", copy=False, readonly=True,
        groups="base.group_system")

    def _bf_landing_lang(self):
        """Language of the page: the invitation's (organizer's language)."""
        self.ensure_one()
        event = self.sudo()
        lang = getattr(event, "bf_mail_lang", False) or event.user_id.lang or "fr_CA"
        installed = [code for code, _name in self.env["res.lang"].get_installed()]
        return lang if lang in installed else (installed[0] if installed else "en_US")

    def _bf_landing_access_path(self, lang=None):
        """`/rencontre/acces/<id>`: the page without its token."""
        self.ensure_one()
        suffix = "?l=en" if (lang or "fr").startswith("en") else ""
        return f"{ACCESS_ROUTE}{self.id}{suffix}"

    def _bf_landing_readers(self):
        """Readers given on this occurrence or on the ones it replaced."""
        self.ensure_one()
        return self._bf_landing_lineage().sudo().bf_landing_reader_ids

    def _bf_landing_add_participant(self, partner):
        """Invite `partner`: invitation (with the .ics), participant of the
        current agenda. Through the appointment when the meeting is one (its
        own invitation, and the booking keeps its guest); else core's
        invitation. Queued, never synchronous (public route)."""
        self.ensure_one()
        event = self.sudo().with_context(bf_landing_queue=True,
                                         mail_notify_force_send=False)
        if partner in event.partner_ids:
            return False
        booking = self.env["resource.booking"].browse()
        if "resource.booking" in self.env:
            booking = self.env["resource.booking"].sudo().search(
                [("meeting_id", "=", event.id), ("state", "!=", "canceled")], limit=1)
        if booking and "resource.booking.guest" in self.env:
            Guest = self.env["resource.booking.guest"].sudo().with_context(
                bf_landing_queue=True, mail_notify_force_send=False)
            # One guest row per address on a booking (UNIQUE(booking_id, email)):
            # the booker may have named it already, pending or declined.
            guest = Guest.search([("booking_id", "=", booking.id),
                                  ("email", "=", partner.email)], limit=1)
            if guest:
                guest.write({"partner_id": partner.id})
            else:
                guest = Guest.create({
                    "booking_id": booking.id,
                    "email": partner.email,
                    "name": partner.name,
                    "partner_id": partner.id,
                })
            guest._bf_confirm()
        else:
            event.write({"partner_ids": [(4, partner.id)]})
        # Participant of the agenda only while it has not left: the participants
        # are in the snapshot of what left, and adding one to a sent agenda
        # turns the page's agenda into « changed since it was sent » for
        # everyone. The page and the
        # invitation give the newcomer the agenda as it is.
        agendas = self.env["meeting.agenda"].sudo().search([
            ("calendar_event_id", "in", self._bf_landing_lineage().ids),
            ("state", "not in", ("done", "cancelled")),
        ]).filtered(lambda a: not a.email_sent_date and not a.sent_snapshot_json)
        for agenda in agendas:
            if partner not in agenda.participant_ids:
                agenda.write({"participant_ids": [(4, partner.id)]})
        self._bf_landing_wake_queue()
        return True

    @api.model
    def _bf_landing_wake_queue(self):
        try:
            self.env.ref("mail.ir_cron_mail_scheduler_action").sudo()._trigger()
        except Exception:  # noqa: BLE001 (the mail leaves at the queue's next run)
            _logger.warning("bf_meeting_landing: queue not woken")


class CalendarAttendee(models.Model):
    _inherit = "calendar.attendee"

    def _send_mail_to_attendees(self, mail_template, force_send=False):
        # Core writes partner_ids with force_send=True: an SMTP exchange inside
        # an HTTP worker of a public route. From the page, the queue.
        if self.env.context.get("bf_landing_queue"):
            force_send = False
        return super()._send_mail_to_attendees(mail_template, force_send=force_send)


class ResourceBooking(models.Model):
    _inherit = "resource.booking"

    def _bf_landing_access_url(self, lang=None):
        """The page without its token, for the confirmation page of this
        appointment; False when there is no page to give (cancelled, no
        meeting, page switched off, nothing to join and not sensitive)."""
        self.ensure_one()
        try:
            booking = self.sudo()
            if booking.state == "canceled" or not booking.meeting_id:
                return False
            event = booking.meeting_id._bf_landing_current()
            if not event.active or not event._bf_landing_url():
                return False
            return event._bf_landing_access_path(lang)
        except Exception:
            # Never break the confirmation page over its extra button.
            _logger.exception("bf_meeting_landing: no page link for booking %s",
                              self.id)
            return False
