"""`/rencontre/<token>`: the page an invitation points to.

Same rule as bf_meeting_portal and the agenda contribution page: the template
never receives a record, only the dictionaries built here. Whatever is added to
the template later can only reach what these dictionaries carry.

What it shows, and on what condition:
- Join: the event's room, unless the meeting is cancelled.
- Agenda: only once it really left (`email_sent_date`). `sent_date` is stamped
  by merely opening the composer and proves nothing (see bf_meeting_portal).
  Since 18.0.2.2.0, a CONFIRMED (or done) agenda is shown as it is now, sent
  or not, changed since or not; its PDF still needs the
  proven, unchanged sending below. Since 18.0.2.3.0, once the meeting is held
  (agenda « done », or report on the page), the agenda is shown as it is now
  under the report, even if it changed since its sending.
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
import random
import time
from datetime import timedelta
from urllib.parse import urlsplit

import pytz
from babel.dates import format_datetime
from psycopg2 import IntegrityError, OperationalError
from werkzeug.utils import redirect

from odoo import fields, http, tools
from odoo.http import content_disposition, request

from odoo.addons.bf_meeting.controllers.main import MeetingContributionController
from odoo.addons.bf_meeting_portal.controllers.portal import PortalMeeting

from ..models.calendar_event import ROUTE
from ..models.landing_access import brand_values, mask, normalize, plain_paragraphs
from ..models.landing_participants import ACCESS_ROUTE
from ..models.landing_request import valid_email

_logger = logging.getLogger(__name__)

# The Join button is the page's main action from this long before the start.
LIVE_BEFORE = timedelta(minutes=15)

# The trace of a sending precedes its snapshot by the time the send takes
# (rendering and SMTP for a direct send). Older than this: not its trace.
TRACE_SLACK = timedelta(minutes=10)

# The recognised guest's cookie, valid on every meeting page.
COOKIE = "bf_rencontre_invite"
COOKIE_PATH = "/rencontre/"
MAX_TOPIC = 200
MAX_TEXT = 4000
# What one guest may post in ten minutes, read in the database (every worker).
POSTS_PER_10_MIN = 10
TOPICS_PER_10_MIN = 5
CHAT_SHOWN = 50
_RANDOM = random.SystemRandom()
NOTICES = ("sent", "wrong", "bad_email", "topic", "message", "rate", "forgot",
           "added", "proposed", "already", "invite_rate", "invite_bad", "resent",
           "resend_rate", "resend_failed",
           "closed", "empty", "down")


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

# A confirmed agenda is shown on the page as it is now, sent or not, changed
# since its sending or not. « done » counts only after a
# confirmation (`_agenda_was_confirmed`): a draft becomes « done » by itself
# when its report is created or its timer stopped.
CONFIRMED_AGENDA_STATES = ("confirmed", "done")


class MeetingLanding(http.Controller):

    @http.route("/rencontre/<string:token>", type="http", auth="public",
                methods=["GET"], sitemap=False)
    def meeting_landing(self, token, **kw):
        notice = kw.get("m") if kw.get("m") in NOTICES else None
        return self._render(token, notice=notice)

    def _render(self, token, notice=None, step=None, email=""):
        event = request.env["calendar.event"]._bf_landing_from_token(token)
        if not event:
            return request.not_found()
        lang = self._lang(event)
        request.update_context(lang=lang)
        event = event.with_context(lang=lang)
        values = self._page_ctx(event, lang, token)
        values["access"].update({
            "notice": notice,
            "step": step or "ask",
            "email": email,
        })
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
        if event.bf_sensitive and not self._viewer(event, agenda, self._report(event)):
            return request.not_found()
        return self._pdf("bf_meeting.action_report_meeting_agenda", agenda)

    @http.route("/rencontre/<string:token>/compte-rendu.pdf", type="http",
                auth="public", methods=["GET"], sitemap=False)
    def meeting_landing_report_pdf(self, token, **kw):
        event = request.env["calendar.event"]._bf_landing_from_token(token)
        report = self._report(event) if event else None
        if not report or not self._outside_guests(event):
            return request.not_found()
        if event.bf_sensitive and not self._viewer(event, self._agenda(event), report):
            return request.not_found()
        return self._pdf("bf_meeting.action_report_meeting_record", report)

    # ------------------------------------------------------------
    # Who is reading
    # ------------------------------------------------------------

    @staticmethod
    def _allowed(event, agenda, report, readers=True):
        """The partners a code may go to: the meeting's attendees and the
        recipients of the agenda and the report the page shows. Exact address
        only: a colleague of the same company is not invited."""
        partners = event.sudo().partner_ids
        # People the organizer gave access to the page.
        if readers:
            partners |= event._bf_landing_readers()
        if agenda:
            partners |= agenda.sudo().recipient_ids
        if report:
            partners |= report.sudo().report_recipient_ids
        return partners.filtered(lambda p: normalize(p.email))

    @classmethod
    def _viewer(cls, event, agenda, report):
        """The proven guest reading this page, or None.

        - an internal user logged into Odoo who is among `_allowed`: their
          login proves who they are;
        - else a browser whose cookie proved, by a code, an allowed address.
        """
        allowed = cls._allowed(event, agenda, report)
        # A reader (« Give access ») reads: no topic, no message, no
        # invitation from the page.
        members = {normalize(p.email)
                   for p in cls._allowed(event, agenda, report, readers=False)}
        user = request.env.user
        if user and not user._is_public() and not user.share:
            email = normalize(user.email)
            if user.partner_id in allowed or (
                    email and email in {normalize(p.email) for p in allowed}):
                return {"partner": user.partner_id, "email": email, "via": "session",
                        "reader": email not in members}
        device = cls._device()
        if device:
            # An outside partner signs before an employee who shares the address
            # (a shared mailbox): the guest must not post under a colleague's
            # name.
            partner = allowed.filtered(
                lambda p: normalize(p.email) == device.email).sorted(
                lambda p: (bool(p.user_ids.filtered(lambda u: not u.share)), p.id))[:1]
            if partner:
                return {"partner": partner, "email": device.email, "via": "device",
                        "reader": device.email not in members}
        return None

    @staticmethod
    def _device():
        token = request.httprequest.cookies.get(COOKIE)
        return request.env["bf.meeting.landing.device"].sudo()._recognise(token)

    @http.route("/rencontre/<string:token>/identifier", type="http",
                auth="public", methods=["POST"], sitemap=False)
    def meeting_landing_identify(self, token, **kw):
        """Ask for a code. The answer is the same whether the address is invited
        or not: the page never tells who is."""
        event = request.env["calendar.event"]._bf_landing_from_token(token)
        if not event:
            return request.not_found()
        email = normalize((kw.get("email") or "")[:254])
        if not valid_email(email):
            return self._render(token, notice="bad_email")
        Otp = request.env["bf.meeting.landing.otp"].sudo()
        if not Otp._queue_runs():
            # Said to everyone, invited or not: it reveals nothing about the
            # address, and spares a guest waiting for a code that cannot leave.
            return self._render(token, notice="down")
        self._identify(event, email, kw)
        return self._render(token, notice="sent", step="code", email=email)

    @http.route("/rencontre/<string:token>/code", type="http",
                auth="public", methods=["POST"], sitemap=False)
    def meeting_landing_code(self, token, **kw):
        event = request.env["calendar.event"]._bf_landing_from_token(token)
        if not event:
            return request.not_found()
        email = normalize((kw.get("email") or "")[:254])
        allowed = self._allowed(event, self._agenda(event), self._report(event))
        ok = False
        if email and email in {normalize(p.email) for p in allowed}:
            ok = request.env["bf.meeting.landing.otp"].sudo()._check(
                email, kw.get("code"), ip=request.httprequest.remote_addr)
        if not ok:
            return self._render(token, notice="wrong", step="code", email=email)
        return self._remember_and_go(email, token)

    @staticmethod
    def _remember_and_go(email, token):
        """The right code: this browser is recognised, on to the page."""
        device_token = request.env["bf.meeting.landing.device"].sudo()._remember(
            email, ip=request.httprequest.remote_addr)
        response = redirect(f"/rencontre/{token}", code=303)
        response.headers["Referrer-Policy"] = "no-referrer"
        days = request.env["bf.meeting.landing.device"].sudo()._days()
        response.set_cookie(
            COOKIE, device_token, max_age=days * 24 * 3600, httponly=True,
            secure=request.httprequest.is_secure, samesite="Lax", path=COOKIE_PATH)
        return response

    def _identify(self, event, email, kw):
        """Draw a code for an allowed address; else pass a request on to the
        organizer. The same short random wait either way,
        and the same answer: the page never tells who is invited."""
        allowed = self._allowed(event, self._agenda(event), self._report(event))
        # The code's email costs tens of milliseconds that would otherwise tell
        # an invited address from another.
        time.sleep(_RANDOM.uniform(0.15, 0.4))
        ip = request.httprequest.remote_addr
        try:
            if email in {normalize(p.email) for p in allowed}:
                request.env["bf.meeting.landing.otp"].sudo()._send(
                    email, event, self._lang(event), ip=ip,
                    resend=bool(kw.get("resend")))
            elif not kw.get("resend") and self._status(event) in ("upcoming", "live"):
                # No request for a meeting over or cancelled.
                request.env["bf.meeting.landing.request"].sudo()._bf_ask(
                    event, email, name=kw.get("name"), lang=self._lang(event), ip=ip)
        except (IntegrityError, OperationalError):
            raise  # Odoo replays: the limits rest on it
        except Exception:
            _logger.exception("bf_meeting_landing: access code for event %s", event.id)

    # ------------------------------------------------------------
    # The page without its token
    # ------------------------------------------------------------

    @staticmethod
    def _event_by_id(event_id):
        """The meeting behind `/rencontre/acces/<id>`, or an empty recordset.

        Empty alike for an id that does not exist, a page switched off and a
        meeting without a page: the gate must not tell them apart. A replaced
        occurrence leads to the one that replaced it, like its token does.
        """
        Event = request.env["calendar.event"].sudo().with_context(active_test=False)
        empty = Event.browse()
        if not isinstance(event_id, int) or not 0 < event_id < 2 ** 31:
            return empty
        event = Event.browse(event_id).exists()
        if not event:
            return empty
        event = event._bf_landing_current()
        if not event._bf_landing_enabled():
            return empty
        room = (event.videocall_location or "").strip()
        if not room.startswith(("http://", "https://")) and not event.bf_sensitive:
            return empty
        return event

    def _render_gate(self, event_id, lang_code, notice=None, step=None, email=""):
        """The gate: the same page for every id, nothing of the meeting."""
        en = lang_code == "en" if lang_code in ("en", "fr") else \
            (request.env.lang or "fr").startswith("en")
        request.update_context(lang="en_US" if en else "fr_CA")
        company = request.env.company
        values = {
            "_en": en,
            "brand": self._brand(company),
            "base": f"{ACCESS_ROUTE}{event_id}",
            "access": {
                "notice": notice,
                "step": step or "ask",
                "email": email,
                "csrf_token": request.csrf_token(),
                "minutes": request.env["bf.meeting.landing.otp"].sudo()._minutes(),
                "days": request.env["bf.meeting.landing.device"].sudo()._days(),
            },
        }
        response = request.render("bf_meeting_landing.landing_gate", values)
        self._guard_headers(response)
        response.headers["X-Frame-Options"] = "DENY"
        return response

    @http.route("/rencontre/acces/<int:event_id>", type="http", auth="public",
                methods=["GET"], sitemap=False)
    def meeting_access(self, event_id, **kw):
        event = self._event_by_id(event_id)
        # Nobody to recognise without a session or a cookie: skip the lookups,
        # which would make a real id answer measurably slower.
        known = (not request.env.user._is_public()
                 or request.httprequest.cookies.get(COOKIE))
        if event and known and self._viewer(
                event, self._agenda(event), self._report(event)):
            token = event._bf_landing_token_ensure()
            response = redirect(f"/rencontre/{token}", code=303)
            response.headers["Referrer-Policy"] = "no-referrer"
            response.headers["Cache-Control"] = "no-store"
            return response
        return self._render_gate(event_id, kw.get("l"))

    @http.route("/rencontre/acces/<int:event_id>/identifier", type="http",
                auth="public", methods=["POST"], sitemap=False)
    def meeting_access_identify(self, event_id, **kw):
        lang_code = kw.get("l")
        email = normalize((kw.get("email") or "")[:254])
        if not valid_email(email):
            return self._render_gate(event_id, lang_code, notice="bad_email")
        if not request.env["bf.meeting.landing.otp"].sudo()._queue_runs():
            return self._render_gate(event_id, lang_code, notice="down")
        event = self._event_by_id(event_id)
        # The code typed at the gate is checked only for the address asked from
        # this browser: an event id and someone's address must not be enough to
        # burn that person's tries for the day.
        request.session["bf_landing_gate"] = [int(event_id), email]
        if event:
            self._identify(event, email, kw)
        else:
            time.sleep(_RANDOM.uniform(0.15, 0.4))  # the same wait as a real meeting
        return self._render_gate(event_id, lang_code, notice="sent", step="code",
                                 email=email)

    @http.route("/rencontre/acces/<int:event_id>/code", type="http",
                auth="public", methods=["POST"], sitemap=False)
    def meeting_access_code(self, event_id, **kw):
        lang_code = kw.get("l")
        email = normalize((kw.get("email") or "")[:254])
        event = self._event_by_id(event_id)
        ok = False
        asked = request.session.get("bf_landing_gate") or []
        if event and email and list(asked) == [int(event_id), email]:
            allowed = self._allowed(event, self._agenda(event), self._report(event))
            if email in {normalize(p.email) for p in allowed}:
                ok = request.env["bf.meeting.landing.otp"].sudo()._check(
                    email, kw.get("code"), ip=request.httprequest.remote_addr)
        if not ok:
            time.sleep(_RANDOM.uniform(0.05, 0.2))
            return self._render_gate(event_id, lang_code, notice="wrong", step="code",
                                     email=email)
        return self._remember_and_go(email, event._bf_landing_token_ensure())

    @http.route("/rencontre/<string:token>/oublier", type="http",
                auth="public", methods=["POST"], sitemap=False)
    def meeting_landing_forget(self, token, **kw):
        """Forget this browser: its device dies, its cookie goes."""
        device = self._device()
        if device:
            device.sudo().unlink()
        response = redirect(f"/rencontre/{token}?m=forgot", code=303)
        response.delete_cookie(COOKIE, path=COOKIE_PATH)
        return response

    def _guarded(self, token, members_only=True):
        """(event, agenda, report, viewer) for a guest-only action, or None.
        `members_only`: a reader of the page is refused (only « Receive it
        again » serves them)."""
        event = request.env["calendar.event"]._bf_landing_from_token(token)
        if not event:
            return None
        agenda, report = self._agenda(event), self._report(event)
        viewer = self._viewer(event, agenda, report)
        if not viewer or (members_only and viewer.get("reader")):
            return None
        return event, agenda, report, viewer

    @http.route("/rencontre/<string:token>/sujet", type="http",
                auth="public", methods=["POST"], sitemap=False)
    def meeting_landing_topic(self, token, **kw):
        """Propose a topic for the agenda: the proven guest
        only, signed with their name, pending the organizer's review."""
        found = self._guarded(token)
        if not found:
            return request.not_found()
        event, agenda, _report, viewer = found
        # The same rule as the form: a POST must not reach what the page hides.
        shown, _confirmed = self._agenda_shown(event, agenda)
        if not self._topic_ctx(agenda, shown, self._status(event)):
            return redirect(f"/rencontre/{token}?m=closed", code=303)
        name = (kw.get("name") or "").strip()[:MAX_TOPIC]
        if not name:
            return redirect(f"/rencontre/{token}?m=empty#sujet", code=303)
        since = fields.Datetime.subtract(fields.Datetime.now(), minutes=10)
        Topic = request.env["meeting.agenda.topic"].sudo()
        if Topic.search_count([("contributor_email", "=", viewer["email"]),
                               ("create_date", ">=", since)]) >= TOPICS_PER_10_MIN:
            return redirect(f"/rencontre/{token}?m=rate#sujet", code=303)
        desc = (kw.get("description") or "").strip()[:MAX_TEXT]
        who = viewer["partner"].name or viewer["email"]
        Topic.create({
            "agenda_id": agenda.id,
            "sequence": max(agenda.topic_ids.mapped("sequence") or [0]) + 10,
            "name": name,
            "description": plain_paragraphs(desc) or False,
            "source": "contributed",
            "moderation_state": "pending",
            "contributor_name": who,
            "contributor_email": viewer["email"],
        })
        agenda.sudo()._notify_contribution("topic", who, name)
        return redirect(f"/rencontre/{token}?m=topic#sujet", code=303)

    @http.route("/rencontre/<string:token>/message", type="http",
                auth="public", methods=["POST"], sitemap=False)
    def meeting_landing_message(self, token, **kw):
        """Write to the meeting's thread: a public message,
        signed by the proven guest, on the report if the page shows one, else
        on the agenda."""
        found = self._guarded(token)
        if not found:
            return request.not_found()
        _event, agenda, report, viewer = found
        thread = report or agenda
        if not thread:
            return redirect(f"/rencontre/{token}?m=closed", code=303)
        text = (kw.get("text") or "").strip()[:MAX_TEXT]
        if not text:
            return redirect(f"/rencontre/{token}?m=empty#clavardage", code=303)
        partner = viewer["partner"]
        since = fields.Datetime.subtract(fields.Datetime.now(), minutes=10)
        recent = request.env["mail.message"].sudo().search_count([
            ("author_id", "=", partner.id), ("date", ">=", since),
            ("model", "in", ("meeting.agenda", "meeting.record")),
        ])
        if recent >= POSTS_PER_10_MIN:
            return redirect(f"/rencontre/{token}?m=rate#clavardage", code=303)
        thread.sudo().with_context(mail_create_nosubscribe=True).message_post(
            body=plain_paragraphs(text), message_type="comment",
            subtype_xmlid="mail.mt_comment", author_id=partner.id,
            email_from=partner.email_formatted)
        return redirect(f"/rencontre/{token}?m=message#clavardage", code=303)

    # ------------------------------------------------------------
    # Invite someone
    # ------------------------------------------------------------

    @http.route("/rencontre/<string:token>/participant", type="http",
                auth="public", methods=["POST"], sitemap=False)
    def meeting_landing_participant(self, token, **kw):
        """A recognised guest invites someone: at once
        on an ordinary meeting (invitation, .ics, agenda; the organizer is
        told), the organizer decides on a sensitive one."""
        found = self._guarded(token)
        if not found:
            return request.not_found()
        event, _agenda, _report, viewer = found
        if self._status(event) != "upcoming":
            return redirect(f"/rencontre/{token}?m=closed#inviter", code=303)
        email = normalize((kw.get("email") or "")[:254])
        name = (kw.get("name") or "").strip()[:120]
        if not valid_email(email):
            return redirect(f"/rencontre/{token}?m=invite_bad#inviter", code=303)
        if email in {normalize(p.email) for p in event.sudo().partner_ids}:
            return redirect(f"/rencontre/{token}?m=already#inviter", code=303)
        Request = request.env["bf.meeting.landing.request"].sudo()
        ip = request.httprequest.remote_addr
        lang = self._lang(event)
        if event.bf_sensitive:
            pending = Request._bf_open(event, email, name=name, lang=lang, ip=ip,
                                       origin="guest", proposer_email=viewer["email"])
            notice = "proposed" if pending else "invite_rate"
        else:
            done = Request._bf_open(event, email, name=name, lang=lang, ip=ip,
                                    origin="guest", proposer_email=viewer["email"],
                                    state="invited")
            if not done:
                notice = "invite_rate"
            else:
                partner = done._bf_partner()
                event._bf_landing_add_participant(partner)
                done.write({"partner_id": partner.id,
                            "decided_at": fields.Datetime.now()})
                done._bf_tell_organizer_added(viewer)
                notice = "added"
        return redirect(f"/rencontre/{token}?m={notice}#inviter", code=303)

    # ------------------------------------------------------------
    # Receive it again
    # ------------------------------------------------------------

    @http.route("/rencontre/<string:token>/recevoir", type="http",
                auth="public", methods=["POST"], sitemap=False)
    def meeting_landing_resend(self, token, **kw):
        """To the proven address only. Never a message
        on the agenda or the report: bf_meeting takes its snapshot again on
        any public message with recipients, and the page reads who received
        the last sending from it (the PDF would then vanish for everyone)."""
        found = self._guarded(token, members_only=False)
        if not found:
            return request.not_found()
        event, agenda, report, viewer = found
        lang = self._lang(event)
        status = self._status(event)
        shown, confirmed = self._agenda_shown(event, agenda)
        held = bool(shown) and (shown.state == "done" or bool(report))
        agenda_ctx = self._agenda_ctx(shown, confirmed, held)
        report_ctx = self._report_ctx(report)
        kind = kw.get("kind")
        if kind not in self._resend_ctx(event, agenda_ctx, report_ctx, viewer, status):
            return redirect(f"/rencontre/{token}?m=closed#recevoir", code=303)
        slot = request.env["bf.meeting.landing.resend"].sudo()._bf_allowed(
            viewer["email"], event, kind, ip=request.httprequest.remote_addr)
        if not slot:
            return redirect(f"/rencontre/{token}?m=resend_rate#recevoir", code=303)
        left = False
        try:
            if kind == "invitation":
                left = self._resend_invitation(event, viewer)
            else:
                proven = agenda if kind == "agenda" else report
                left = bool(self._resend_document(
                    kind, event, proven, shown, viewer, lang, token))
        except (IntegrityError, OperationalError):
            raise
        except Exception:
            _logger.exception("bf_meeting_landing: resend %s for event %s",
                              kind, event.id)
        if not left:
            # Said, never « sent » when nothing left; the slot comes back.
            slot.unlink()
            return redirect(f"/rencontre/{token}?m=resend_failed#recevoir", code=303)
        return redirect(f"/rencontre/{token}?m=resent#recevoir", code=303)

    @staticmethod
    def _resend_invitation(event, viewer):
        """Core's invitation again, queued. True when one was born: core skips
        the current user (`_should_notify_attendee`), and `calendar.block_mail`
        skips everyone."""
        attendee = event.sudo().attendee_ids.filtered(
            lambda a: a.partner_id == viewer["partner"]
            or normalize(a.partner_id.email) == viewer["email"])[:1]
        Message = request.env["mail.message"].sudo()
        mark = Message.search([], order="id desc", limit=1).id
        attendee.with_context(bf_landing_queue=True, mail_notify_force_send=False,
                              mail_notify_author=True)._send_invitation_emails()
        born = Message.search_count([
            ("id", ">", mark), ("model", "=", "calendar.event"),
            ("res_id", "=", event.id),
            ("message_type", "=", "user_notification"),
            ("partner_ids", "in", attendee.partner_id.ids)])
        event._bf_landing_wake_queue()
        return bool(born)

    def _resend_document(self, kind, event, proven, shown, viewer, lang, token):
        """The agenda or the report, by a standalone mail: the page's link, and
        the PDF the page serves when it serves one. A sensitive meeting: the
        link only, no title, no PDF."""
        en = not lang.startswith("fr")
        company = event.user_id.company_id or request.env.company
        sensitive = bool(event.bf_sensitive)
        attachments = []
        if not sensitive:
            ref = None
            if kind == "report" and proven and self._outside_guests(event):
                ref = "bf_meeting.action_report_meeting_record"
            elif kind == "agenda" and proven and shown == proven \
                    and self._agenda_pdf_allowed(event, proven):
                ref = "bf_meeting.action_report_meeting_agenda"
            if ref:
                try:
                    attachments = [self._pdf_file(ref, proven)]
                except (IntegrityError, OperationalError):
                    raise
                except Exception:
                    # The link still leaves; the PDF stays on the page.
                    _logger.exception("bf_meeting_landing: PDF of %s not rendered",
                                      proven)
        base = (event.get_base_url() or "").rstrip("/")
        when = event._bf_landing_when(lang, company)
        title = "" if sensitive else (event.name or "")
        values = {
            "_en": en,
            "kind": kind,
            "title": title,
            "when": "" if sensitive else " ".join(
                x for x in (when.get("day"), when.get("time")) if x),
            "url": f"{base}/rencontre/{token}",
            "pdf": bool(attachments),
            "sensitive": sensitive,
            **brand_values(company),
        }
        label = {"agenda": ("Agenda", "Ordre du jour"),
                 "report": ("Meeting report", "Compte rendu")}[kind][0 if en else 1]
        subject = f"{label}{': ' if en else ' : '}{title}" if title else label
        return request.env["bf.meeting.landing.otp"].sudo()._bf_standalone_mail(
            viewer["email"], company, subject, "bf_meeting_landing.mail_resend", values,
            attachments=attachments)

    @staticmethod
    def _pdf_file(report_ref, doc):
        pdf, _kind = request.env["ir.actions.report"].sudo().with_context(
            bf_landing_pdf=True)._render_qweb_pdf(report_ref, [doc.id])
        return (f"{doc._bf_nom_fichier_pdf()}.pdf", pdf, "application/pdf")

    @http.route("/rencontre/<string:token>/document/<int:attachment_id>",
                type="http", auth="public", methods=["GET"], sitemap=False)
    def meeting_landing_document(self, token, attachment_id, **kw):
        event = request.env["calendar.event"]._bf_landing_from_token(token)
        if not event:
            return request.not_found()
        agenda, report = self._agenda(event), self._report(event)
        viewer = self._viewer(event, agenda, report)
        if event.bf_sensitive and not viewer:
            return request.not_found()
        allowed = self._documents(agenda, report, viewer)
        att = allowed.filtered(lambda a: a.id == attachment_id and a.type == "binary")
        if not att:
            return request.not_found()
        response = request.env["ir.binary"]._get_stream_from(att.sudo()).get_response(
            as_attachment=True)
        self._guard_headers(response)
        response.headers["X-Content-Type-Options"] = "nosniff"
        return response

    @staticmethod
    def _documents(agenda, report, viewer):
        """The tab documents this reader may open.

        Without a code: only those that really left in an email, and only while
        the file is still the one that left. With one: every document of the
        tab meant for the participants and visible now.
        """
        Attachment = request.env["ir.attachment"].sudo()
        docs = Attachment
        for record in (agenda, report):
            if record:
                docs |= record.sudo()._bf_shared_documents()
        if viewer:
            return docs
        return request.env["bf.meeting.landing.sent.document"].sudo()._still_as_sent(docs)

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
        viewer = self._viewer(event, agenda, report)
        # A sensitive meeting shows nothing but its preview before the code
        # ; the organizer's setting says how much.
        locked = bool(event.bf_sensitive and not viewer)
        preview = event._bf_landing_preview() if locked else "all"
        # What the page SHOWS may be a confirmed agenda not sent yet; who may
        # see a sensitive page, the PDF and the documents still follow the
        # agenda whose sending is proven (`agenda`).
        shown, confirmed = self._agenda_shown(event, agenda)
        status = self._status(event)
        # Once the meeting is held (its agenda « done », or its report on the
        # page), the agenda is shown as it is now under the report, changed
        # since its sending or not.
        held = bool(shown) and (shown.state == "done" or bool(report))
        agenda_ctx = None if locked else self._agenda_ctx(shown, confirmed, held)
        if agenda_ctx and shown == agenda and self._agenda_pdf_allowed(event, agenda):
            agenda_ctx["pdf_url"] = f"/rencontre/{token}/ordre-du-jour.pdf"
        report_ctx = None if locked else self._report_ctx(report)
        if report_ctx and self._outside_guests(event):
            report_ctx["pdf_url"] = f"/rencontre/{token}/compte-rendu.pdf"
        # The company that wrote to the guests: the report's, else the
        # agenda's, else the organizer's. A multi-company tenant would
        # otherwise dress every page in the organizer's default company.
        company = (report.company_id or shown.company_id or agenda.company_id
                   or event.user_id.company_id or request.env.company)
        brand = self._brand(company)
        member = bool(viewer) and not viewer.get("reader")
        recording_ctx = report._bf_recording_for_page() if viewer and report else None
        recording_hint = bool(not viewer and not locked and report
                              and report._bf_recording_for_page())
        room = (event.videocall_location or "").strip()
        joinable = (status != "cancelled" and room.startswith(("http://", "https://"))
                    and not self._is_landing_address(room))
        join_url = room if joinable and not locked else ""
        documents = [] if locked else [
            {"name": att.name or "",
             "url": (att.url or "").strip() if att.type == "url"
             else f"/rencontre/{token}/document/{att.id}",
             "external": att.type == "url"}
            for att in self._documents(agenda, report, viewer)
            # bf_meeting already keeps only http(s) links; said again where
            # the href is written.
            if att.type != "url" or (att.url or "").strip().lower().startswith(
                ("https://", "http://"))]
        show_title = preview in ("all", "title")
        show_when = preview != "brand"
        return {
            "_en": en,
            "token": token,
            "brand": brand,
            "meeting": {
                "name": (event.name or "") if show_title else "",
                "when": event._bf_landing_when(lang, company) if show_when
                else {"day": "", "time": "", "tz": "", "num": "", "mon": ""},
                "organizer": (event.user_id.partner_id.name or "") if show_when else "",
                "status": status if show_when else "",
                "join_url": join_url,
                "sensitive": bool(event.bf_sensitive),
            },
            "locked": locked,
            # After the meeting the report leads, then the recording, then the
            # agenda; before it, the agenda leads.
            "after": bool(report_ctx) or status == "past",
            "agenda": agenda_ctx,
            "report": report_ctx,
            "documents": documents,
            "booking": None if locked else self._booking_ctx(event, status),
            "access": {
                "viewer": mask(viewer["email"]) if viewer else "",
                "via": viewer["via"] if viewer else "",
                "csrf_token": request.csrf_token(),
                "minutes": request.env["bf.meeting.landing.otp"].sudo()._minutes(),
                "days": request.env["bf.meeting.landing.device"].sudo()._days(),
            },
            # The recording, for a recognised visitor only (code or
            # internal session), sensitive meeting or not. Others are told it
            # exists only when the page is not locked.
            "recording": recording_ctx,
            "recording_hint": recording_hint,
            # `topic_form`, never `topic`: QWeb loops of the template iterate
            # `t-as` names in the same scope, and a loop named `topic` left the
            # form on every page, anonymous visitor and confirmed agenda included
            # (seen on real pages).
            "topic_form": self._topic_ctx(agenda, shown, status) if member else None,
            "chat": self._chat_ctx(agenda, report, lang, event._bf_landing_when(
                lang, company)["zone"]) if viewer else None,
            # Receive again, invite someone, the cycle of the meeting and the
            # sections it opens.
            "resend": self._resend_ctx(event, agenda_ctx, report_ctx, viewer, status)
            if viewer and not locked else [],
            "invite_form": {"protected": bool(event.bf_sensitive)}
            if member and status == "upcoming" else None,
            "can_post": bool(member),
            "steps": [] if locked or status == "cancelled" else self._steps(
                en, bool(self._booking_any(event)), agenda_ctx, report_ctx, status,
                bool(recording_ctx or recording_hint)),
            "opened": self._opened(agenda_ctx, report_ctx, status),
        }

    @staticmethod
    def _brand(company):
        primary = _hex(company.report_brand_primary, "#29ABE2")
        dark = _hex(company.report_brand_dark, "#2E3132")
        return {
            "primary": primary,
            "dark": dark,
            # Text ON the primary colour (Join button): white under a light brand blue
            # is 2.6:1, below AA. The darker of the two that passes wins.
            "on_primary": _text_on(primary, dark),
            "logo_url": f"/brand/logo/{company.id}/brand",
            "company": company.name or "",
        }

    @staticmethod
    def _booking_any(event):
        if "resource.booking" not in request.env:
            return None
        Booking = request.env["resource.booking"].sudo().with_context(active_test=False)
        return Booking.search(
            [("meeting_id", "=", event.id), ("state", "!=", "canceled")], limit=1)

    @staticmethod
    def _steps(en, booked, agenda_ctx, report_ctx, status, recorded):
        """The cycle of the meeting:
        booked or scheduled, agenda, meeting, report, recording when there is
        one. The first step not done is the current one; each step with a
        section opens it."""
        steps = [
            {"key": "booked", "label": ("Booked" if booked else "Scheduled") if en
             else ("Réservée" if booked else "Planifiée"),
             "done": True, "anchor": ""},
            {"key": "agenda", "label": "Agenda" if en else "Ordre du jour",
             "done": bool(agenda_ctx) and not agenda_ctx.get("changed"),
             "anchor": "ordre-du-jour" if agenda_ctx else ""},
            {"key": "meeting", "label": "Meeting" if en else "Rencontre",
             "done": status == "past", "anchor": ""},
            {"key": "report", "label": "Report" if en else "Compte rendu",
             "done": bool(report_ctx), "anchor": "compte-rendu" if report_ctx else ""},
        ]
        if recorded:
            steps.append({"key": "recording",
                          "label": "Recording" if en else "Enregistrement",
                          "done": True, "anchor": "enregistrement"})
        current = None
        if status == "live":
            current = "meeting"
        elif status == "past":
            # Held: what is still to come is after it (an agenda never sent is
            # not « current » once the meeting is over).
            after = steps[[st["key"] for st in steps].index("meeting") + 1:]
            current = next((st["key"] for st in after if not st["done"]), None)
        else:
            current = next((st["key"] for st in steps if not st["done"]), None)
        for st in steps:
            st["state"] = "current" if st["key"] == current else (
                "done" if st["done"] else "todo")
        return steps

    @staticmethod
    def _opened(agenda_ctx, report_ctx, status):
        """Sections open on arrival: what the moment is about. Before the
        meeting, the agenda; after it, the report (else still the agenda)."""
        if report_ctx and (status == "past" or not agenda_ctx):
            return ["compte-rendu"]
        if agenda_ctx:
            return ["ordre-du-jour"]
        return ["compte-rendu"] if report_ctx else []

    @staticmethod
    def _resend_ctx(event, agenda_ctx, report_ctx, viewer, status):
        """What the proven guest may receive again: the
        invitation if they are a participant and the meeting is ahead, the
        agenda and the report the page shows."""
        kinds = []
        partner = viewer["partner"]
        attendees = event.sudo().attendee_ids.filtered(
            lambda a: a.partner_id == partner
            or normalize(a.partner_id.email) == viewer["email"])
        if attendees and status in ("upcoming", "live"):
            kinds.append("invitation")
        if agenda_ctx and not agenda_ctx.get("changed"):
            kinds.append("agenda")
        if report_ctx:
            kinds.append("report")
        return kinds

    @staticmethod
    def _topic_ctx(agenda, shown, status):
        """The topic form, while the agenda takes contributions.

        Only for the agenda the page shows, before the meeting: a confirmed
        (or done) agenda shown on the page closes it even when an older sent
        draft still counts as open.
        """
        if status not in ("upcoming", "live") or not agenda or agenda != shown:
            return None
        if not agenda.sudo().contributions_open:
            return None
        return {"open": True}

    @staticmethod
    def _chat_ctx(agenda, report, lang, zone):
        """The meeting's public messages, oldest first.

        Public discussion only (`mail.mt_comment`, not internal): never a note,
        never a tracking line. A message that carried the agenda or the report
        itself (attachments, addressed to recipients) shows as one line.
        """
        records = [r for r in (agenda, report) if r]
        if not records:
            return None
        domain = ["|"] * (len(records) - 1)
        for rec in records:
            domain += ["&", ("model", "=", rec._name), ("res_id", "=", rec.id)]
        comment = request.env.ref("mail.mt_comment")
        messages = request.env["mail.message"].sudo().search(domain + [
            # Not `email`: an incoming reply, often a colleague answering an
            # internal notification.
            ("message_type", "=", "comment"),
            ("subtype_id", "=", comment.id),
            ("is_internal", "=", False),
        ], order="date desc, id desc", limit=CHAT_SHOWN)
        locale = lang.replace("-", "_")
        try:
            tz = pytz.timezone(zone)
        except pytz.UnknownTimeZoneError:
            tz = pytz.timezone("America/Toronto")
        rows = []
        for msg in reversed(messages):
            sent = bool(msg.attachment_ids and msg.partner_ids)
            if msg.partner_ids and not sent:
                continue  # addressed to some people only: not everyone's
            text = "" if sent else tools.html2plaintext(msg.body or "").strip()
            if not sent and not text:
                continue
            rows.append({
                "author": msg.author_id.name or tools.parse_contact_from_email(
                    msg.email_from or "")[0] or "",
                "date": format_datetime(
                    pytz.utc.localize(msg.date), tzinfo=tz, locale=locale,
                    format="d MMM y, HH 'h' mm" if lang.startswith("fr")
                    else "MMM d, y, h:mm a")
                if msg.date else "",
                "text": text[:MAX_TEXT],
                "sent": ("agenda" if msg.model == "meeting.agenda" else "report")
                if sent else "",
            })
        return {"messages": rows, "on": "report" if report else "agenda"}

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
    def _is_landing_address(url):
        """A meeting page's address, on any host: never a room to join.

        A meeting's room was once its own page (pasted by hand in the place,
        then carried to « Meeting URL »): Join opened
        the page again, in a loop, during the meeting. No button beats that.
        """
        try:
            path = urlsplit(url).path
        except ValueError:
            return False
        return path.startswith(ROUTE)

    @classmethod
    def _agenda_shown(cls, event, proven):
        """The agenda the page shows: the latest CONFIRMED (or done) one, as it
        is now, sent or not, changed since its sending or not.
        Confirming is the organizer saying « this is the agenda ».
        Else the agenda whose sending is proven, under the rules of `_agenda`.

        Display only. The PDF, the documents and who may open a sensitive page
        keep following the proven sending.

        The state alone is not enough: a
        DUPLICATED agenda keeps its state and its meeting, and a draft becomes
        « done » when its report is created. Counted: an agenda whose own
        history shows it entering « Confirmé », or leaving it.

        Returns (agenda, confirmed). The more recent of the confirmed one and
        the proven one wins (a newer agenda sent without being
        confirmed must not lose to an older confirmed one). `confirmed` says
        whether the agenda returned was itself confirmed: only then is it shown
        changed since its sending (a sent agenda edited, then
        put « done » by its report, must not show text that never left).
        """
        candidates = request.env["meeting.agenda"].sudo().search([
            ("calendar_event_id", "in", event._bf_landing_lineage().ids),
            ("state", "in", CONFIRMED_AGENDA_STATES),
        ], order="date desc, id desc")
        confirmed_ids = cls._agenda_was_confirmed(candidates | proven)
        best = next((a for a in candidates if a.id in confirmed_ids), candidates.browse())
        if proven and (not best or (proven.date, proven.id) > (best.date, best.id)):
            best = proven
        return best, bool(best) and best.id in confirmed_ids

    @staticmethod
    def _agenda_was_confirmed(agendas):
        """Ids of `agendas` whose state tracking shows « confirmed ».

        Tracking keeps the selection's LABEL, in the language of whoever made
        the change: every installed language's label is read.
        """
        if not agendas:
            return set()
        env = request.env
        field = env["ir.model.fields"].sudo()._get("meeting.agenda", "state")
        labels = {"confirmed"}
        for code, _name in env["res.lang"].get_installed():
            selection = dict(env["meeting.agenda"].with_context(lang=code)
                             .fields_get(["state"], ["selection"])["state"]["selection"])
            labels.add(selection.get("confirmed"))
        values = env["mail.tracking.value"].sudo().search([
            ("field_id", "=", field.id),
            ("mail_message_id.model", "=", "meeting.agenda"),
            ("mail_message_id.res_id", "in", agendas.ids),
        ])
        return {
            value.mail_message_id.res_id for value in values
            if value.new_value_char in labels or value.old_value_char in labels
        }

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
    def _agenda_ctx(agenda, confirmed=False, held=False):
        if not agenda:
            return None
        if agenda.has_changes_since_sent and not held and not (
                confirmed and agenda.state in CONFIRMED_AGENDA_STATES):
            # The page can only show the agenda as it is NOW; what left is
            # kept as fingerprints only. Changed since: say so, show nothing.
            # A confirmed agenda is shown as it is now, and so is the agenda
            # of a meeting held (after the meeting, the notice kept for a sent
            # agenda edited, then made « done », is lifted).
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


class ContributionGuard(MeetingContributionController):
    """bf_meeting's contribution page (`/meeting/agenda/<access_token>`) shows
    the title, the date, the objectives and the accepted topics, and takes
    anonymous proposals, without a code. Its token is in every full agenda
    email. A sensitive meeting's agenda answers 404 there: its guests propose
    topics on the meeting page, after the code."""

    def _resolve_agenda(self, token):
        agenda = super()._resolve_agenda(token)
        if agenda and agenda.sudo().bf_landing_sensitive:
            return False
        return agenda
