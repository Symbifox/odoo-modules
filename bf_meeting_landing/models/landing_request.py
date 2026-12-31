"""Who else may reach a meeting page.

- `bf.meeting.landing.request`: an address the meeting does not know.
  - origin `self`: typed on the page by someone who is not invited;
  - origin `guest`: proposed by a recognised guest. On an ordinary meeting the
    guest adds directly (the row is then born `invited`, for the trail and the
    limits); on a sensitive one, nothing leaves before the organizer decides.
  The organizer decides: **Invite** (participant: invitation, .ics, agenda),
  **Give access** (reads the page with a code, no invitation) or **Refuse**.
- `bf.meeting.landing.resend`: one « Receive it again » sent, for the limits.

🔴 Nothing here ever carries the page's address into what Odoo keeps: the
organizer's notice is an activity on the request (it links to the request in
Odoo), and what reaches the requester is a standalone mail, attached to no
record and deleted once sent, like the access code (models/landing_access.py).

🔴 A public form must not fill the address book: the partner is created only
when someone decides (the organizer, or a recognised guest of an ordinary
meeting, whose address the page has proven).

🔴 Mail sent from a public route goes through the QUEUE: a synchronous send
holds an HTTP worker for the whole SMTP exchange (up to 30 s).
"""

import logging
import re

from markupsafe import Markup, escape
from psycopg2 import IntegrityError, OperationalError

from odoo import _, api, fields, models
from odoo.exceptions import AccessError, UserError
from odoo.tools import email_normalize

from .landing_access import brand_values, normalize

_logger = logging.getLogger(__name__)

# Deliberately permissive (bf_appointment's own rule): only a delivery proves
# an address.
EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")

# Requests typed on public pages, read in the database (every worker).
REQUESTS_PER_EVENT_DAY = 20
REQUESTS_PER_IP_HOUR = 10
# A refused address does not knock again the same day.
REFUSED_QUIET_HOURS = 24
# Participants a recognised guest may add or propose.
ADDS_PER_GUEST_DAY = 5
ADDS_PER_EVENT_DAY = 20
# « Receive it again », per address, meeting and kind.
RESENDS_PER_DAY = 3

MANAGER_GROUP = "bf_meeting.group_meeting_manager"


def valid_email(email):
    return bool(email) and len(email) <= 254 and bool(EMAIL_RE.match(email))


class LandingRequest(models.Model):
    _name = "bf.meeting.landing.request"
    _description = "Request to reach a meeting page"
    _inherit = ["mail.thread", "mail.activity.mixin"]  # noqa: RUF012 (Odoo's form)
    _order = "id desc"
    _rec_name = "email"

    event_id = fields.Many2one(
        "calendar.event", string="Meeting", required=True, readonly=True,
        index=True, ondelete="cascade")
    event_start = fields.Datetime(related="event_id.start", string="Starts")
    organizer_id = fields.Many2one(related="event_id.user_id", string="Organizer")
    email = fields.Char(string="Email", required=True, readonly=True, index=True)
    name = fields.Char(string="Name", readonly=True)
    lang = fields.Char(string="Language", readonly=True,
                       help="Language of the page the request came from.")
    origin = fields.Selection(
        [("self", "Asked on the page"), ("guest", "Proposed by a guest")],
        string="Origin", required=True, readonly=True, default="self")
    proposer_email = fields.Char(string="Proposed by", readonly=True,
                                 help="The address the proposing guest proved.")
    state = fields.Selection(
        [("pending", "To decide"),
         ("invited", "Invited"),
         ("reader", "Access given"),
         ("refused", "Refused")],
        string="Status", required=True, readonly=True, default="pending",
        index=True, tracking=True)
    partner_id = fields.Many2one("res.partner", string="Contact", readonly=True)
    decided_by_id = fields.Many2one("res.users", string="Decided by", readonly=True)
    decided_at = fields.Datetime(string="Decided on", readonly=True)
    ip_address = fields.Char(string="IP address", readonly=True)

    # ------------------------------------------------------------
    # Created from the page (sudo, public route)
    # ------------------------------------------------------------

    @api.model
    def _bf_ask(self, event, email, name=None, lang=None, ip=None):
        """A request from an address the meeting does not know. Returns the
        request, or an empty recordset when a limit says no. The page answers
        the same either way."""
        return self._bf_open(event, email, name=name, lang=lang, ip=ip,
                             origin="self")

    @api.model
    def _bf_open(self, event, email, name=None, lang=None, ip=None, origin="self",
                 proposer_email=None, state="pending"):
        Request = self.sudo()
        empty = Request.browse()
        email = normalize(email)
        if not valid_email(email) or not event:
            return empty
        name = (name or "").strip()[:120] or False
        # A real write on the event row before counting: two simultaneous
        # requests cannot both pass under the limits. The serialization error
        # must go up: Odoo replays the request.
        self.env.cr.execute(
            "UPDATE calendar_event SET write_date = write_date WHERE id = %s",
            (event.id,))
        if state == "pending":
            same = Request.search([("event_id", "=", event.id), ("email", "=", email),
                                   ("state", "=", "pending")], limit=1)
            if same:
                return same  # a reload, a second click: no second notice
            quiet = fields.Datetime.subtract(fields.Datetime.now(),
                                             hours=REFUSED_QUIET_HOURS)
            if Request.search_count([("event_id", "=", event.id), ("email", "=", email),
                                     ("state", "=", "refused"),
                                     ("decided_at", ">=", quiet)]):
                return empty
        day = fields.Datetime.subtract(fields.Datetime.now(), days=1)
        hour = fields.Datetime.subtract(fields.Datetime.now(), hours=1)

        def count(*domain, since=day):
            return Request.search_count([*domain, ("origin", "=", origin),
                                         ("create_date", ">=", since)])

        here = ("event_id", "=", event.id)
        if origin == "self":
            if count(here) >= REQUESTS_PER_EVENT_DAY:
                return empty
            from_ip = ("ip_address", "=", ip)
            if ip and count(from_ip, since=hour) >= REQUESTS_PER_IP_HOUR:
                return empty
        else:
            by_guest = ("proposer_email", "=", proposer_email)
            if count(here, by_guest) >= ADDS_PER_GUEST_DAY:
                return empty
            if count(here) >= ADDS_PER_EVENT_DAY:
                return empty
        Quiet = Request.with_context(mail_create_nolog=True, tracking_disable=True)
        request = Quiet.create({
            "event_id": event.id,
            "email": email,
            "name": name,
            "lang": lang or False,
            "origin": origin,
            "proposer_email": proposer_email or False,
            "state": state,
            "ip_address": ip or False,
        })
        if state == "pending":
            request._bf_notify_organizer()
        return request

    def _bf_organizer(self):
        """The internal user who decides: the organizer. No organizer (or an
        archived one): nobody gets an activity, and the request waits for a
        meeting manager, who reads them all. Not the event's creator: the
        record rule and `_bf_check_decider` would refuse them the request."""
        self.ensure_one()
        user = self.event_id.sudo().user_id
        if user and user.active and not user.share and not user._is_public():
            return user
        return self.env["res.users"]

    def _bf_notify_organizer(self):
        """An activity on the request, for the organizer. It links to the
        request in Odoo, never to the page."""
        for request in self:
            organizer = request._bf_organizer()
            if not organizer:
                _logger.warning("bf_meeting_landing: request %s has nobody to decide",
                                request.id)
                continue
            # The organizer's language, not the visitor's; the name and the
            # address are typed by anybody: escaped, never sanitized HTML.
            Lang = request.with_context(lang=organizer.lang or request.env.lang)
            who = request.name or request.email
            values = {
                "who": escape(request.name and f"{request.name} <{request.email}>"
                              or request.email),
                "proposer": escape(request.proposer_email or ""),
                "meeting": escape(request.event_id.sudo().name or ""),
            }
            if request.origin == "guest":
                summary = Lang.env._("Participant proposed: %(who)s", who=who)
                note = Markup(Lang.env._(
                    "%(proposer)s proposes to invite %(who)s to « %(meeting)s ». "
                    "Invite, give access to the page, or refuse.")) % values
            else:
                summary = Lang.env._("Access asked: %(who)s", who=who)
                note = Markup(Lang.env._(
                    "%(who)s asks to reach the page of « %(meeting)s ». "
                    "Invite, give access to the page, or refuse.")) % values
            try:
                request.sudo().with_context(
                    mail_notify_force_send=False,
                    lang=organizer.lang or request.env.lang,
                ).activity_schedule(
                    "mail.mail_activity_data_todo",
                    user_id=organizer.id,
                    summary=summary,
                    note=note,
                )
            except (IntegrityError, OperationalError):
                raise
            except Exception:
                _logger.exception("bf_meeting_landing: no activity for request %s",
                                  request.id)

    def _bf_tell_organizer_added(self, viewer):
        """A guest added someone to an ordinary meeting: a note to the
        organizer on the meeting (names and addresses, never the page)."""
        self.ensure_one()
        organizer = self._bf_organizer()
        event = self.event_id.sudo()
        who = self.name and f"{self.name} <{self.email}>" or self.email
        lang = organizer.lang if organizer else self.env.lang
        body = self.with_context(lang=lang).env._(
            "%(guest)s invited %(who)s from the meeting page.",
            guest=viewer["email"], who=who)
        try:
            event.with_context(mail_notify_force_send=False,
                               mail_create_nosubscribe=True).message_post(
                body=body, message_type="comment", subtype_xmlid="mail.mt_note",
                partner_ids=organizer.partner_id.ids if organizer else [])
        except (IntegrityError, OperationalError):
            raise
        except Exception:
            _logger.exception("bf_meeting_landing: organizer not told of request %s",
                              self.id)

    # ------------------------------------------------------------
    # Decisions (organizer, meeting manager, administrator)
    # ------------------------------------------------------------

    def _bf_check_decider(self):
        user = self.env.user
        if self.env.is_superuser() or user.has_group("base.group_system") \
                or user.has_group(MANAGER_GROUP):
            return
        for request in self:
            if request.sudo().event_id.user_id != user:
                raise AccessError(_("Only the organizer of the meeting decides."))

    def _bf_pending_only(self):
        if self.filtered(lambda r: r.state != "pending"):
            raise UserError(_("This request was already decided."))

    def _bf_partner(self):
        """The contact of this address: the one that exists, else a new one
        with the name and the address only (nothing guessed)."""
        self.ensure_one()
        Partner = self.env["res.partner"].sudo()
        # Exact: `=ilike` makes `_` and `%` wildcards, and `john_smith@` would
        # invite `john.smith@`.
        normalized = email_normalize(self.email)
        partner = Partner.search([("email_normalized", "=", normalized)], limit=1) \
            if normalized else Partner.browse()
        if not partner:
            values = {"name": self.name or self.email, "email": self.email}
            if self.lang and self.lang in dict(self.env["res.lang"].get_installed()):
                values["lang"] = self.lang
            partner = Partner.create(values)
        return partner

    def _bf_decided(self, state, partner=None):
        self.sudo().write({
            "state": state,
            "partner_id": partner.id if partner else False,
            "decided_by_id": self.env.user.id,
            "decided_at": fields.Datetime.now(),
        })
        self.sudo().activity_ids.action_feedback(
            feedback=dict(self._fields["state"]._description_selection(self.env))[state])

    def action_bf_invite(self):
        self._bf_check_decider()
        self._bf_pending_only()
        for request in self:
            event = request.event_id.sudo()._bf_landing_current()
            if not event.active or event.start <= fields.Datetime.now():
                raise UserError(_("This meeting has started or is cancelled: "
                                  "nobody can be invited to it any more."))
            partner = request._bf_partner()
            event._bf_landing_add_participant(partner)
            request._bf_decided("invited", partner)
        return True

    def action_bf_give_access(self):
        self._bf_check_decider()
        self._bf_pending_only()
        for request in self:
            event = request.event_id.sudo()._bf_landing_current()
            partner = request._bf_partner()
            event.sudo().write({"bf_landing_reader_ids": [(4, partner.id)]})
            request._bf_decided("reader", partner)
            request._bf_mail_access_given(event)
        return True

    def action_bf_refuse(self):
        self._bf_check_decider()
        self._bf_pending_only()
        self._bf_decided("refused")
        return True

    def _bf_mail_access_given(self, event):
        """Tell the requester, by a standalone mail (no record, deleted once
        sent): the page without its token, where a code lets them in."""
        self.ensure_one()
        base = (event.get_base_url() or "").rstrip("/")
        lang = self.lang or event._bf_landing_lang()
        en = not (lang or "fr").startswith("fr")
        company = event.user_id.company_id or self.env.company
        values = {
            "_en": en,
            "url": f"{base}{event._bf_landing_access_path(lang)}",
            "meeting": event.name or "",
            **brand_values(company),
        }
        self.env["bf.meeting.landing.otp"]._bf_standalone_mail(
            self.email, company,
            "Access to the meeting page" if en else "Accès à la page du rendez-vous",
            "bf_meeting_landing.mail_access_given", values)


class LandingResend(models.Model):
    _name = "bf.meeting.landing.resend"
    _description = "Meeting page: sent again"
    _order = "id desc"
    _rec_name = "email"

    email = fields.Char(string="Sent to", required=True, readonly=True, index=True)
    event_id = fields.Many2one("calendar.event", string="Meeting", readonly=True,
                               index=True, ondelete="cascade")
    kind = fields.Selection(
        [("invitation", "Invitation"), ("agenda", "Agenda"),
         ("report", "Meeting report")],
        string="What", required=True, readonly=True)
    ip_address = fields.Char(string="IP address", readonly=True)

    @api.model
    def _bf_allowed(self, email, event, kind, ip=None):
        """The noted row when this address may receive `kind` again today,
        else False. Unlink the row when nothing left: the slot comes back."""
        email = normalize(email)
        self.env.cr.execute(
            "UPDATE calendar_event SET write_date = write_date WHERE id = %s",
            (event.id,))
        day = fields.Datetime.subtract(fields.Datetime.now(), days=1)
        Resend = self.sudo()
        if Resend.search_count([("email", "=", email), ("event_id", "=", event.id),
                                ("kind", "=", kind),
                                ("create_date", ">=", day)]) >= RESENDS_PER_DAY:
            return False
        return Resend.create({"email": email, "event_id": event.id, "kind": kind,
                              "ip_address": ip or False})
