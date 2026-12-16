"""The page's address goes into the email that leaves, and nowhere else.

The page shows the agenda, the report and the booking's Reschedule and Cancel
to whoever holds its address. Odoo keeps a copy of what it sends (chatter
message, attachment), and any internal user who reads the event reads that
copy: the address must not be in it. So the room is swapped for the page here,
in the values handed to the mail server, one email at a time, and nothing is
written back. What Odoo keeps, the composer preview included, gives the room.

Covered: every email whose record leads to an event (`EVENT_PATH`): core
invitation, change, reminder and update; bf_calendar_invite's invitation and
pokes; appointment confirmation, reminders and notices; agenda and report;
availability poll. Body, plain-text body and .ics attachments.
"""

import logging
import re

from markupsafe import Markup, escape

from odoo import models, tools

_logger = logging.getLogger(__name__)

EVENT_PATH = {
    "calendar.event": None,
    "calendar.attendee": "event_id",
    "resource.booking": "meeting_id",
    "resource.booking.guest": "booking_id.meeting_id",
    "appointment.poll.participant": "poll_id.booking_id.meeting_id",
    "meeting.agenda": "calendar_event_id",
    "meeting.record": "calendar_event_id",
}
# The room, as a whole address: not inside a longer one (`room/x`, `room?pwd`),
# not a parameter of another (`?u=room`). A full stop after it is a sentence.
_BEFORE = r"(?<![A-Za-z0-9_\-./?=&%:#~+@])"
_AFTER = r"(?![A-Za-z0-9_\-/?#%&=~+@:])"


def swap_rooms(body, rooms, landing):
    """`body` with each room address replaced by `landing`."""
    if not body or not landing:
        return body
    is_markup = isinstance(body, Markup)
    body = str(body)
    links = {(r or "").strip() for r in rooms}
    links = sorted((r for r in links if r.startswith(("http://", "https://"))),
                   key=len, reverse=True)
    for room in links:
        for old, new in {(room, landing), (str(escape(room)), str(escape(landing)))}:
            body = re.sub(_BEFORE + re.escape(old) + _AFTER,
                          lambda _m, n=new: n, body)
    return Markup(body) if is_markup else body


def _is_ics(name, mimetype):
    return (mimetype or "").startswith("text/calendar") or (
        (name or "").lower().endswith(".ics"))


class MailMail(models.Model):
    _inherit = "mail.mail"

    def _prepare_outgoing_list(self, *args, **kwargs):
        emails = super()._prepare_outgoing_list(*args, **kwargs)
        if not self.res_id or self.model not in EVENT_PATH:
            return emails  # every other email of the instance: nothing to do
        try:
            # A failed SQL statement (the token is drawn in SQL) must not
            # poison the mail queue's transaction: roll back to here.
            with self.env.cr.savepoint():
                self._bf_landing_outgoing(emails)
        except Exception:  # never lose an email over its link
            _logger.exception("bf_meeting_landing: mail %s left with the room", self.id)
        return emails

    def _bf_landing_outgoing(self, emails):
        if not self.res_id or self.model not in EVENT_PATH:
            return
        if self.model not in self.env:  # e.g. no poll module on this tenant
            return
        path = EVENT_PATH[self.model]
        record = self.env[self.model].sudo().browse(self.res_id).exists()
        event = (record.mapped(path) if path else record)[:1]
        landing = event and event._bf_landing_url()
        if not landing:
            return
        room = (event.videocall_location or "").strip()
        for email in emails:
            body = email.get("body")
            if body:
                swapped = swap_rooms(body, {room}, landing)
                if swapped != body:
                    email["body"] = swapped
                    email["body_alternative"] = tools.html2plaintext(swapped)
            if email.get("attachments"):
                email["attachments"] = [
                    (name, _bf_swap_ics(raw, room, landing)
                     if _is_ics(name, mimetype) else raw, mimetype)
                    for name, raw, mimetype in email["attachments"]
                ]


def _bf_swap_ics(raw, room, landing):
    from .calendar_event import _rewrite_ics
    try:
        import vobject
    except ImportError:  # core makes vobject optional; nothing to rewrite
        return raw
    try:
        return _rewrite_ics(vobject, raw, room, landing)
    except Exception:  # an unreadable .ics leaves as it came
        _logger.exception("bf_meeting_landing: .ics left as built")
        return raw
