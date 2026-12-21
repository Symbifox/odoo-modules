"""« Sensible »: a meeting whose page, agenda and report sit behind a code.

Ticked on the event:

- the page asks for an access code before showing anything but what the
  organizer's preview setting allows (`bf_landing_sensitive_preview`, set per
  company and per user: date and organizer by default);
- the agenda and report emails leave as a link to the page, without their
  content nor their attachments, to anyone who is not an internal user
  (mail_mail.py). What Odoo keeps stays whole.

A sensitive meeting has a page even without a video-call room: the page is
where its agenda and report are read.
"""

import pytz
from babel.dates import format_date, format_time

from odoo import api, fields, models

PREVIEW = [
    ("date", "Date and organizer"),
    ("title", "Title, date and organizer"),
    ("brand", "Company only"),
]


class CalendarEvent(models.Model):
    _inherit = "calendar.event"

    bf_sensitive = fields.Boolean(
        string="Sensitive",
        tracking=True,
        help="The meeting page asks guests for a code sent by email, and the "
             "agenda and the report leave as a link to that page, without "
             "their content. With the meeting page switched off, they leave "
             "without content and without link.",
    )
    bf_landing_on = fields.Boolean(compute="_compute_bf_landing_on")
    bf_landing_page_url = fields.Char(
        string="Meeting page",
        compute="_compute_bf_landing_page_url",
        help="The page the guests receive: Join, agenda and report once sent. "
             "Shown to those who can read this meeting's agenda or report, and "
             "for a sensitive meeting, whose page asks for a code.")

    @api.depends_context("uid")
    def _compute_bf_landing_page_url(self):
        """The page's address, for whoever may read what it shows.

        Any employee reads an event, and the page of a meeting that is not
        sensitive shows its agenda and report without a code.
        So it is filled only for a user who
        can read a linked agenda or report (their own access rules, no sudo),
        or when the meeting is sensitive. Checked BEFORE the URL is built: the
        URL draws the token.
        """
        for event in self:
            url = False
            if event.id and (event.sudo().bf_sensitive or event._bf_landing_reader()):
                url = event.sudo()._bf_landing_url()
            event.bf_landing_page_url = url or False

    def _bf_landing_reader(self):
        """True when the current user can read an agenda or a report of this
        meeting, or of an occurrence it replaced."""
        self.ensure_one()
        lineage = self._bf_landing_lineage().ids
        for model in ("meeting.agenda", "meeting.record"):
            Model = self.env[model]
            if Model.has_access("read") and Model.search_count(
                    [("calendar_event_id", "in", lineage)], limit=1):
                return True
        return False

    def _compute_bf_landing_on(self):
        enabled = self._bf_landing_enabled()
        for event in self:
            event.bf_landing_on = enabled

    def _bf_landing_when(self, lang, company):
        """Date line and time line, in the invitation's time zone, named.

        The time zone is the invitation's (bf_calendar_invite) under `company`,
        so the page, the link-only email and the invitation agree.
        """
        self.ensure_one()
        scoped = self.with_company(company)
        tz_name = (scoped._bf_mail_tz() if hasattr(scoped, "_bf_mail_tz") else "") \
            or self.user_id.tz or "America/Toronto"
        locale = lang.replace("-", "_")
        if self.allday:
            day = format_date(self.start_date or self.start, format="full", locale=locale)
            return {"day": day, "time": "", "tz": "", "zone": tz_name}
        try:
            tz = pytz.timezone(tz_name)
        except pytz.UnknownTimeZoneError:
            tz = pytz.timezone("America/Toronto")
        start = pytz.utc.localize(self.start).astimezone(tz)
        stop = pytz.utc.localize(self.stop).astimezone(tz) if self.stop else None
        day = format_date(start, format="full", locale=locale)
        fmt = "HH 'h' mm" if lang.startswith("fr") else "h:mm a"
        time = format_time(start, fmt, locale=locale)
        if stop:
            sep = " à " if lang.startswith("fr") else " to "
            time += sep + format_time(stop, fmt, locale=locale)
        city = tz.zone.split("/")[-1].replace("_", " ")
        return {"day": day, "time": time, "tz": city, "zone": tz.zone}

    def _bf_landing_preview(self):
        """What a sensitive page shows before the code: the organizer's choice,
        else their company's, else date and organizer."""
        self.ensure_one()
        user = self.user_id.sudo()
        choice = user.bf_landing_sensitive_preview if user else False
        if not choice:
            company = user.company_id or self.env.company
            choice = company.sudo().bf_landing_sensitive_preview
        return choice if choice in dict(PREVIEW) else "date"


class ResCompany(models.Model):
    _inherit = "res.company"

    bf_landing_sensitive_preview = fields.Selection(
        PREVIEW, string="Sensitive meeting page, before the code",
        default="date", required=True,
        help="What the page of a sensitive meeting shows to someone who has "
             "not entered the code yet. Each user can choose otherwise in "
             "their preferences.")


class ResUsers(models.Model):
    _inherit = "res.users"

    bf_landing_sensitive_preview = fields.Selection(
        PREVIEW, string="My sensitive meetings, before the code",
        help="What the page of a sensitive meeting you organize shows before "
             "the code. Empty: your company's setting.")

    @property
    def SELF_READABLE_FIELDS(self):
        return super().SELF_READABLE_FIELDS + ["bf_landing_sensitive_preview"]

    @property
    def SELF_WRITEABLE_FIELDS(self):
        return super().SELF_WRITEABLE_FIELDS + ["bf_landing_sensitive_preview"]


class ResConfigSettings(models.TransientModel):
    _inherit = "res.config.settings"

    bf_landing_sensitive_preview = fields.Selection(
        related="company_id.bf_landing_sensitive_preview", readonly=False)


class MeetingLinkMixin(models.AbstractModel):
    _inherit = "bf.meeting.link.mixin"

    bf_landing_sensitive = fields.Boolean(
        string="Sensitive meeting", compute="_compute_bf_landing_sensitive",
        help="The meeting is marked sensitive: this document leaves by email "
             "as a link to the meeting page, behind a code.")

    @api.depends("calendar_event_id.bf_sensitive")
    def _compute_bf_landing_sensitive(self):
        """Read on the CURRENT occurrence, like the email (mail_mail.py), and
        whether the page is on or not: the email leaves stripped either way."""
        for rec in self:
            event = rec.calendar_event_id.sudo()
            rec.bf_landing_sensitive = bool(
                event and event._bf_landing_current().bf_sensitive)
