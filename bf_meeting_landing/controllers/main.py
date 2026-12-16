"""`/rencontre/<token>`: the page an invitation points to.

Same rule as bf_meeting_portal and the agenda contribution page: the template
never receives a record, only the dictionaries built here. Whatever is added to
the template later can only reach what these dictionaries carry.

What it shows, and on what condition:
- Join: the event's room, unless the meeting is cancelled.
- Agenda: only once it really left (`email_sent_date`). `sent_date` is stamped
  by merely opening the composer and proves nothing (see bf_meeting_portal).
- Report: `report_state == 'sent'` AND `report_sent_date`, the portal's own
  rule minus the recipient check: the page opens by token, without login, so
  a forwarded invitation shows the report too. That is the intended trade-off.
- Reschedule and Cancel: only for an appointment, through bf_appointment's
  routes, which keep their own guards and notices.
- PDF of the report: whenever the report is shown (its rule already demands
  that every outside guest received it).
- PDF of the agenda: when the agenda is shown unchanged AND every outside
  guest was among its recipients. The PDF carries what the page leaves out:
  the participants' names and the shared documents, each behind a token
  link (bf_meeting `_bf_shared_document_links`). Those go only to people the
  agenda email already reached.

Both PDFs are rendered on request, like bf_meeting_portal's: the same report
as the attachment that left, not the same bytes.
"""

import logging
from datetime import timedelta

import pytz
from babel.dates import format_date, format_time

from odoo import fields, http
from odoo.http import content_disposition, request

from odoo.addons.bf_meeting_portal.controllers.portal import PortalMeeting

_logger = logging.getLogger(__name__)

# The Join button is the page's main action from this long before the start.
LIVE_BEFORE = timedelta(minutes=15)

# The trace of a sending precedes its snapshot by the time the send takes
# (rendering and SMTP for a direct send). Older than this: not its trace.
TRACE_SLACK = timedelta(minutes=10)


def _hex(value, default):
    value = (value or "").strip()
    if len(value) == 7 and value.startswith("#"):
        try:
            int(value[1:], 16)
            return value
        except ValueError:
            pass
    return default


def _luminance(color):
    def channel(c):
        c = c / 255.0
        return c / 12.92 if c <= 0.03928 else ((c + 0.055) / 1.055) ** 2.4
    r, g, b = (int(color[i:i + 2], 16) for i in (1, 3, 5))
    return 0.2126 * channel(r) + 0.7152 * channel(g) + 0.0722 * channel(b)


def _contrast(a, b):
    la, lb = sorted((_luminance(a), _luminance(b)), reverse=True)
    return (la + 0.05) / (lb + 0.05)


def _text_on(background, dark):
    """White if it reaches AA (4.5:1) on the background, else the darkest that does."""
    for candidate in ("#FFFFFF", dark, "#000000"):
        if _contrast(candidate, background) >= 4.5:
            return candidate
    return "#000000"


class MeetingLanding(http.Controller):

    @http.route("/rencontre/<string:token>", type="http", auth="public",
                methods=["GET"], sitemap=False)
    def meeting_landing(self, token, **kw):
        event = request.env["calendar.event"]._bf_landing_from_token(token)
        if not event:
            return request.not_found()
        lang = self._lang(event)
        request.update_context(lang=lang)
        event = event.with_context(lang=lang)
        values = self._page_ctx(event, lang, token)
        response = request.render("bf_meeting_landing.landing_page", values)
        self._guard_headers(response)
        response.headers["X-Frame-Options"] = "DENY"
        return response

    @http.route("/rencontre/<string:token>/ordre-du-jour.pdf", type="http",
                auth="public", methods=["GET"], sitemap=False)
    def meeting_landing_agenda_pdf(self, token, **kw):
        event = request.env["calendar.event"]._bf_landing_from_token(token)
        agenda = self._agenda(event) if event else None
        if not agenda or not self._agenda_pdf_allowed(event, agenda):
            return request.not_found()
        return self._pdf("bf_meeting.action_report_meeting_agenda", agenda)

    @http.route("/rencontre/<string:token>/compte-rendu.pdf", type="http",
                auth="public", methods=["GET"], sitemap=False)
    def meeting_landing_report_pdf(self, token, **kw):
        event = request.env["calendar.event"]._bf_landing_from_token(token)
        report = self._report(event) if event else None
        if not report or not self._outside_guests(event):
            return request.not_found()
        return self._pdf("bf_meeting.action_report_meeting_record", report)

    @staticmethod
    def _guard_headers(response):
        response.headers["X-Robots-Tag"] = "noindex, nofollow"
        response.headers["Referrer-Policy"] = "no-referrer"
        response.headers["Cache-Control"] = "no-store"

    def _pdf(self, report_ref, doc):
        """The report, in its sending language (the template's `t-lang`).

        Without its shared documents (`bf_landing_pdf`, models/meeting_document.py).
        """
        pdf, _kind = request.env["ir.actions.report"].sudo().with_context(
            bf_landing_pdf=True)._render_qweb_pdf(report_ref, [doc.id])
        filename = f"{doc._bf_nom_fichier_pdf()}.pdf"
        response = request.make_response(pdf, headers=[
            ("Content-Type", "application/pdf"),
            ("Content-Length", len(pdf)),
            ("Content-Disposition", content_disposition(filename)),
            ("X-Content-Type-Options", "nosniff"),
        ])
        self._guard_headers(response)
        return response

    # ------------------------------------------------------------
    # Context
    # ------------------------------------------------------------

    @staticmethod
    def _lang(event):
        """The invitation's language (bf_calendar_invite), so page and email agree."""
        lang = getattr(event, "bf_mail_lang", False) or event.user_id.lang or "fr_CA"
        installed = [code for code, _name in request.env["res.lang"].get_installed()]
        return lang if lang in installed else (installed[0] if installed else "en_US")

    def _page_ctx(self, event, lang, token):
        en = not lang.startswith("fr")
        agenda = self._agenda(event)
        report = self._report(event)
        agenda_ctx = self._agenda_ctx(agenda)
        if agenda_ctx and self._agenda_pdf_allowed(event, agenda):
            agenda_ctx["pdf_url"] = f"/rencontre/{token}/ordre-du-jour.pdf"
        report_ctx = self._report_ctx(report)
        if report_ctx and self._outside_guests(event):
            report_ctx["pdf_url"] = f"/rencontre/{token}/compte-rendu.pdf"
        # The company that wrote to the guests: the report's, else the
        # agenda's, else the organizer's. A multi-company tenant would
        # otherwise dress every page in the organizer's default company.
        company = (report.company_id or agenda.company_id
                   or event.user_id.company_id or request.env.company)
        # The invitation's own time zone (bf_calendar_invite), so the page and
        # the email it came from show the same hour. Under that company:
        # `_bf_mail_tz` falls back on env.company, the public user's otherwise.
        scoped = event.with_company(company)
        tz_name = (scoped._bf_mail_tz() if hasattr(scoped, "_bf_mail_tz") else "") \
            or event.user_id.tz or "America/Toronto"
        primary = _hex(company.report_brand_primary, "#29ABE2")
        dark = _hex(company.report_brand_dark, "#2E3132")
        status = self._status(event)
        room = (event.videocall_location or "").strip()
        joinable = status != "cancelled" and room.startswith(("http://", "https://"))
        join_url = room if joinable else ""
        return {
            "_en": en,
            "brand": {
                "primary": primary,
                "dark": dark,
                # Text ON the primary colour (Join button): white under a light brand blue
                # is 2.6:1, below AA. The darker of the two that passes wins.
                "on_primary": _text_on(primary, dark),
                "logo_url": f"/brand/logo/{company.id}/brand",
                "company": company.name or "",
            },
            "meeting": {
                "name": event.name or "",
                "when": self._when(event, lang, tz_name),
                "organizer": event.user_id.partner_id.name or "",
                "status": status,
                "join_url": join_url,
            },
            "agenda": agenda_ctx,
            "report": report_ctx,
            "booking": self._booking_ctx(event, status),
        }

    @staticmethod
    def _status(event):
        if not event.active or getattr(event, "bf_event_status", "") == "cancelled":
            return "cancelled"
        now = fields.Datetime.now()
        if event.stop and event.stop < now:
            return "past"
        if event.start and event.start - LIVE_BEFORE <= now:
            return "live"
        return "upcoming"

    @staticmethod
    def _when(event, lang, tz_name):
        """Date line and time line, in the organizer's time zone, named."""
        locale = lang.replace("-", "_")
        if event.allday:
            day = format_date(event.start_date or event.start, format="full",
                              locale=locale)
            return {"day": day, "time": "", "tz": ""}
        try:
            tz = pytz.timezone(tz_name)
        except pytz.UnknownTimeZoneError:
            tz = pytz.timezone("America/Toronto")
        start = pytz.utc.localize(event.start).astimezone(tz)
        stop = pytz.utc.localize(event.stop).astimezone(tz) if event.stop else None
        day = format_date(start, format="full", locale=locale)
        fmt = "HH 'h' mm" if lang.startswith("fr") else "h:mm a"
        time = format_time(start, fmt, locale=locale)
        if stop:
            sep = " à " if lang.startswith("fr") else " to "
            time += sep + format_time(stop, fmt, locale=locale)
        city = tz.zone.split("/")[-1].replace("_", " ")
        return {"day": day, "time": time, "tz": city}

    @classmethod
    def _agenda(cls, event):
        """Latest agenda of this meeting whose sending is PROVEN.

        `email_sent_date` alone is not enough: before bf_meeting 18.0.3.78.1 an
        internal note with an @mention stamped it, and older agendas keep that
        stamp. Proof = declared sent outside Odoo, or a non-internal message
        with recipients in its chatter.
        """
        agendas = request.env["meeting.agenda"].sudo().search([
            ("calendar_event_id", "in", event._bf_landing_lineage().ids),
            ("email_sent_date", "!=", False),
            ("state", "!=", "cancelled"),
        ], order="email_sent_date desc")
        proven = (a for a in agendas if cls._agenda_really_left(a))
        return next(proven, agendas.browse())

    @staticmethod
    def _agenda_really_left(agenda):
        """Two traces count:

        - the composer: a `comment`, not internal, with `partner_ids`;
        - the direct send (`action_send_agenda`, template.send_mail): an
          `email_outgoing` message with no `partner_ids`, whose `mail.mail` is
          kept (bf_meeting's KEEP_SENT_MAIL).

        Agendas sent before bf_meeting kept that mail lost both traces with
        their purged mail: they stay off the page. Missing a real send only
        hides an agenda; the reverse would publish one that never left.
        """
        if agenda.sent_manually:
            return True
        messages = request.env["mail.message"].sudo().search([
            ("model", "=", "meeting.agenda"),
            ("res_id", "=", agenda.id),
            ("message_type", "in", ("comment", "email", "email_outgoing")),
            ("is_internal", "=", False),
            "|", ("subtype_id", "=", False), ("subtype_id.internal", "=", False),
        ])
        if messages.filtered(lambda m: m.message_type != "email_outgoing"
                             and m.partner_ids):
            return True
        # The direct send only. A follower notification also has a mail.mail,
        # queued or failed, and proves nothing (the notification is not the send).
        outgoing = messages.filtered(lambda m: m.message_type == "email_outgoing")
        return bool(outgoing and request.env["mail.mail"].sudo().search_count(
            [("mail_message_id", "in", outgoing.ids)], limit=1))

    @classmethod
    def _report(cls, event):
        """Latest report really sent to EVERY outside guest.

        A report is sometimes sent without an outside guest on purpose. The
        page must not hand them what the email did not.
        """
        records = request.env["meeting.record"].sudo().search([
            ("calendar_event_id", "in", event._bf_landing_lineage().ids),
            ("report_state", "=", "sent"),
            ("report_sent_date", "!=", False),
        ], order="report_sent_date desc")
        guests = cls._outside_guests(event)
        for record in records:
            if cls._reached_all(guests, record.report_recipient_ids):
                return record
        return records.browse()

    @classmethod
    def _agenda_pdf_allowed(cls, event, agenda):
        """The agenda's PDF: unchanged since its LAST sending, which reached
        every outside guest (first adversarial review of 18.0.1.2.0).

        - No snapshot of what left (sent before snapshots, or unreadable):
          `has_changes_since_sent` is then False by default, and proves
          nothing. Refused.
        - The recipients are those of the last real sending, not the fields:
          the composer can drop a guest, `recipient_ids` can change after the
          send, and bf_meeting retakes the snapshot on ANY public message
          with recipients (a note to one colleague included).
        - No outside guest: nobody the PDF is for. Refused.
        """
        if not agenda or agenda.has_changes_since_sent:
            return False
        if agenda.sent_baseline_missing or not agenda.sudo().sent_snapshot_json:
            return False
        guests = cls._outside_guests(event)
        if not guests:
            return False
        return cls._reached_all(guests, cls._agenda_last_recipients(agenda))

    @staticmethod
    def _agenda_last_recipients(agenda):
        """Who the agenda's last sending went to, read on its trace.

        bf_meeting retakes the snapshot (`sent_snapshot_date`) right after the
        trace of each sending. The trace read here must be THAT one: the
        latest outbound message, posted at most TRACE_SLACK before the
        snapshot. Older (its own trace purged with its mail.mail): refused,
        the previous sending's recipients prove nothing about this one.
        - composer: a public `comment` with `partner_ids`. Not `email`: in
          Odoo 18 that is an INCOMING message (second adversarial review: a
          guest's reply-all would have named who it copied);
        - direct send: an `email_outgoing` message whose kept mail.mail
          really left (`state == 'sent'`); queued or failed reached no one.
        Declared sent by hand and no trace: what the agenda email would have
        targeted (`recipient_ids`, else the participants).
        """
        Partner = request.env["res.partner"].sudo()
        messages = request.env["mail.message"].sudo().search([
            ("model", "=", "meeting.agenda"),
            ("res_id", "=", agenda.id),
            ("message_type", "in", ("comment", "email_outgoing")),
            ("is_internal", "=", False),
            "|", ("subtype_id", "=", False), ("subtype_id.internal", "=", False),
        ], order="id desc")
        Mail = request.env["mail.mail"].sudo()
        snapshot_date = agenda.sudo().sent_snapshot_date
        for message in messages:
            if message.message_type == "comment":
                if not message.partner_ids:
                    continue
                reached = message.partner_ids
            else:
                mails = Mail.search([("mail_message_id", "=", message.id)])
                if not mails:
                    continue
                reached = mails.filtered(lambda m: m.state == "sent").recipient_ids
            if not snapshot_date or message.date < snapshot_date - TRACE_SLACK:
                return Partner
            return reached
        if agenda.sent_manually:
            return agenda.recipient_ids or agenda.participant_ids
        return Partner

    @staticmethod
    def _reached_all(guests, recipients):
        """Every guest is a recipient, or its company is.

        A document addressed to « Client inc. » reached its contacts: the
        portal's own reading (bf_meeting_portal `_partner_ids`).
        """
        reached = set(recipients.ids)
        return all(g.id in reached or g.commercial_partner_id.id in reached
                   for g in guests)

    @staticmethod
    def _outside_guests(event):
        """Attendees who are not internal users of the tenant."""
        return event.partner_ids.filtered(
            lambda p: not p.user_ids.filtered(lambda u: not u.share))

    @staticmethod
    def _agenda_ctx(agenda):
        if not agenda:
            return None
        if agenda.has_changes_since_sent:
            # The page can only show the agenda as it is NOW; what left is
            # kept as fingerprints only. Changed since: say so, show nothing.
            return {"changed": True}
        # No contribution link: its token is a write access shared with the
        # agenda's recipients, and must never sit where a forwarded message
        # leads (bf_meeting `_bf_agenda_link`).
        return {
            "changed": False,
            "objectives": agenda.objectives or "",
            "context_html": agenda.context_html or "",
            "preparation_html": agenda.preparation_html or "",
            "topics": [
                {
                    "name": t.name or "",
                    "minutes": t.duration_planned or 0,
                    "presenter": t.presenter_id.name or "",
                }
                for t in agenda.published_topic_ids if t.name
            ],
        }

    @staticmethod
    def _report_ctx(record):
        if not record:
            return None
        # The portal's own whitelist: same sections as the PDF and the email.
        return PortalMeeting()._record_ctx(record)

    @staticmethod
    def _booking_ctx(event, status):
        if status != "upcoming" or "resource.booking" not in request.env:
            return None
        Booking = request.env["resource.booking"].sudo().with_context(active_test=False)
        booking = Booking.search([
            ("meeting_id", "=", event.id),
            ("state", "!=", "canceled"),
        ], limit=1)
        if not booking or not booking.access_token:
            return None
        base = f"/appointment/b/{booking.id}/{booking.access_token}"
        return {
            "reschedule_url": base + "/schedule",
            "cancel_url": base + "/cancel",
        }
