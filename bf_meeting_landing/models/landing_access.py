"""Who is reading the page: an access code by email, then a recognised device.

The pattern is the client progression page of bf_stepbystep_clients,
copied rather than depended upon: this
module also runs where that one is not installed.

- `bf.meeting.landing.otp`: a code IN FLIGHT for one address. Six digits, half
  an hour, five tries. Only its HMAC fingerprint is kept, salted by the address
  and the database secret, compared in constant time.
- `bf.meeting.landing.device`: a RECOGNISED browser. The visitor who proved once
  that they read an address is not asked again for 90 days, on every page where
  that address is a guest or a recipient (« l'invité », not « la rencontre »).
  The cookie carries the device token; the database keeps its fingerprint only.
- `bf.meeting.landing.sent.document`: a document that really left in an agenda
  or report email. The page shows it without a code only
  while the file is still the one that left (checksum, or the same URL).

🔴 The page never says whether an address is invited. A code is only drawn for
an address the meeting knows; any other gets the same answer and a code that
will never match. The controller owns that rule (`_landing_allowed`).

🔴 The email leaves through the QUEUE, woken at once: a synchronous send on a
public route holds an HTTP worker for the whole SMTP exchange (tens of seconds
when the mail provider slows down).
"""

import hashlib
import hmac
import logging
import re
import secrets

from markupsafe import Markup, escape
from psycopg2 import IntegrityError, OperationalError

from odoo import api, fields, models, tools
from odoo.tools import consteq

_logger = logging.getLogger(__name__)

PARAM = "bf_meeting_landing.%s"
MINUTES_DEFAULT = 30
TRIES_DEFAULT = 5
# Tries per address per day, from ONE network address, and from all of them.
# Counted per network address first: a token holder
# burning a guest's tries from their own address must not lock the guest out.
TRIES_PER_DAY_DEFAULT = 20
TRIES_PER_DAY_ALL_DEFAULT = 100
CODES_PER_HOUR_DEFAULT = 5
# Codes drawn for one meeting per hour, from one network address and in all:
# the page cannot be used to flood its guests' mailboxes.
CODES_PER_EVENT_HOUR_DEFAULT = 10
CODES_PER_EVENT_HOUR_ALL_DEFAULT = 60
# « Send the code again » draws a new one once the first is this old.
RESEND_AFTER_MINUTES = 2
DEVICE_DAYS_DEFAULT = 90
SEEN_EVERY_MINUTES = 60
# Expired rows older than this are deleted when a code is drawn: no cron.
PURGE_AFTER_DAYS = 7


def fingerprint(env, salt, value):
    """HMAC-SHA256 of `value`, salted by `salt` and the database secret."""
    secret = env["ir.config_parameter"].sudo().get_param("database.secret") or ""
    message = f"{salt}:{value}".encode()
    return hmac.new(secret.encode(), message, hashlib.sha256).hexdigest()


def normalize(email):
    """The address as compared everywhere here, or ''."""
    return tools.email_normalize(email or "") or ""


class LandingOtp(models.Model):
    _name = "bf.meeting.landing.otp"
    _description = "Access code sent for a meeting page"
    _order = "id desc"
    _rec_name = "email"

    email = fields.Char(string="Sent to", readonly=True, index=True, required=True)
    event_id = fields.Many2one(
        "calendar.event", string="Asked from", readonly=True, index=True,
        ondelete="set null")
    code_hash = fields.Char(string="Code fingerprint", readonly=True)
    expires_at = fields.Datetime(string="Expires at", readonly=True, index=True)
    attempts = fields.Integer(string="Attempts", readonly=True, default=0)
    sent_at = fields.Datetime(string="Sent at", readonly=True, index=True)
    mail_id = fields.Many2one("mail.mail", string="Message", readonly=True,
                              ondelete="set null")
    ip_address = fields.Char(string="IP address", readonly=True)

    # ------------------------------------------------------------
    # Limits
    # ------------------------------------------------------------

    @api.model
    def _param(self, key, default):
        value = self.env["ir.config_parameter"].sudo().get_param(PARAM % key, default)
        try:
            return max(int(value), 1)
        except (TypeError, ValueError):
            return default

    @api.model
    def _minutes(self):
        return self._param("otp_minutes", MINUTES_DEFAULT)

    @api.model
    def _tries(self):
        return self._param("otp_attempts", TRIES_DEFAULT)

    @api.model
    def _in_flight(self, email):
        """The code still valid and not exhausted for this address."""
        return self.sudo().search([
            ("email", "=", email),
            ("expires_at", ">", fields.Datetime.now()),
            ("attempts", "<", self._tries()),
        ], limit=1)

    @api.model
    def _tries_today(self, email, ip=None):
        since = fields.Datetime.subtract(fields.Datetime.now(), days=1)
        domain = [("email", "=", email), ("sent_at", ">=", since)]
        if ip is not None:
            domain.append(("ip_address", "=", ip))
        return sum(self.sudo().search(domain).mapped("attempts"))

    @api.model
    def _tries_spent(self, email, ip):
        """True when this address may not be tried any more today."""
        return (self._tries_today(email, ip) >= self._param(
            "otp_attempts_per_day", TRIES_PER_DAY_DEFAULT)
            or self._tries_today(email) >= self._param(
                "otp_attempts_per_day_all", TRIES_PER_DAY_ALL_DEFAULT))

    def _kill(self):
        """Worthless from now on; the row stays and counts against the limits."""
        self.sudo().write({"expires_at": fields.Datetime.now()})

    # ------------------------------------------------------------
    # Send
    # ------------------------------------------------------------

    @api.model
    def _send(self, email, event, lang, ip=None, resend=False):
        """Put a code on its way to `email` (already known to be allowed).

        Returns True when a code is in flight (new or reused). False means
        nothing will arrive: a limit, or the mail queue is off. The page says
        the same thing either way (it never tells whether an address is
        invited), so the reason is only logged.
        """
        email = normalize(email)
        if not email:
            return False
        if not self._queue_runs():
            _logger.warning("bf_meeting_landing: mail queue off, no access code sent")
            return False
        in_flight = self._in_flight(email)
        if in_flight and not in_flight._failed():
            # A reload, a link scanner or a second click must not burn a send
            # nor invalidate the code the guest is reading. « Send the code
            # again » does, once the first code is two minutes old: its email
            # may be lost.
            old = fields.Datetime.subtract(fields.Datetime.now(),
                                           minutes=RESEND_AFTER_MINUTES)
            if not (resend and in_flight.sent_at and in_flight.sent_at <= old):
                return True
        if in_flight:
            in_flight._kill()
        # A real write on the event row before counting, so that two
        # simultaneous requests cannot both pass under the limits. The
        # serialization error must go up: Odoo replays the request.
        self.env.cr.execute(
            "UPDATE calendar_event SET write_date = write_date WHERE id = %s",
            (event.id,))
        now = fields.Datetime.now()
        hour_ago = fields.Datetime.subtract(now, hours=1)
        Otp = self.sudo()
        if self._tries_spent(email, ip):
            return False
        if Otp.search_count([("email", "=", email), ("sent_at", ">=", hour_ago)]) \
                >= self._param("otp_per_hour", CODES_PER_HOUR_DEFAULT):
            return False
        event_hour = [("event_id", "=", event.id), ("sent_at", ">=", hour_ago)]
        if Otp.search_count(event_hour + [("ip_address", "=", ip)]) \
                >= self._param("otp_per_event_hour", CODES_PER_EVENT_HOUR_DEFAULT):
            return False
        if Otp.search_count(event_hour) >= self._param(
                "otp_per_event_hour_all", CODES_PER_EVENT_HOUR_ALL_DEFAULT):
            return False
        self._purge()
        code = "%06d" % secrets.randbelow(1000000)
        otp = Otp.create({
            "email": email,
            "event_id": event.id,
            "code_hash": fingerprint(self.env, f"landing-otp-{email}", code),
            "expires_at": fields.Datetime.add(now, minutes=self._minutes()),
            "sent_at": now,
            "ip_address": ip,
        })
        mail = otp._post(code, event, lang)
        if not mail:
            otp._kill()
            return False
        otp.mail_id = mail
        return True

    @api.model
    def _queue_runs(self):
        """`_trigger()` on a disabled cron does nothing, and Odoo disables a
        cron that crashed: the page would announce a code forever."""
        cron = self.env.ref("mail.ir_cron_mail_scheduler_action",
                            raise_if_not_found=False)
        return bool(cron and cron.sudo().active)

    def _failed(self):
        """The code's message will never leave (refused by the relay)."""
        self.ensure_one()
        mail = self.sudo().mail_id
        return bool(mail and mail.exists() and mail.state == "exception")

    @api.model
    def _purge(self):
        limit = fields.Datetime.subtract(fields.Datetime.now(), days=PURGE_AFTER_DAYS)
        self.sudo().search([("expires_at", "<", limit)], limit=500).unlink()
        self.env["bf.meeting.landing.device"].sudo().search(
            [("expires_at", "<", limit)], limit=500).unlink()

    def _post(self, code, event, lang):
        """Queue the code's email and wake the queue. Returns the mail.mail.

        🔴 Attached to no record: a template posting on the event would have
        put the code in clear in its chatter. `auto_delete`: the body carries
        the code, gone with the message once it left.
        """
        self.ensure_one()
        company = event.user_id.company_id or self.env.company
        en = not (lang or "fr").startswith("fr")
        values = {
            "_en": en,
            "code": code,
            "minutes": self._minutes(),
            **brand_values(company),
        }
        return self._bf_standalone_mail(
            self.email, company, "Your access code" if en else "Votre code d'accès",
            "bf_meeting_landing.mail_access_code", values)

    @api.model
    def _bf_standalone_mail(self, email_to, company, subject, template, values,
                            attachments=None):
        """A mail attached to no record, deleted once sent, queued and the
        queue woken (generalises the access code's). Returns the
        mail.mail, empty when it could not be queued.

        What Odoo keeps must never carry the page's address: a mail attached
        to a record would leave a copy in its chatter. `attachments`: list of
        (name, bytes, mimetype); stored on the mail only, deleted with it.
        """
        Mail = self.env["mail.mail"].sudo()
        try:
            body = self.env["ir.qweb"].sudo()._render(template, values)
            try:
                # No flush: envelop writes nothing, and a flushing savepoint that
                # rolls back clears the caller's precommit hooks (its tracking).
                with self.env.cr.savepoint(flush=False):
                    body = envelop(self.env, company, body, values.get("_en"))
            except (IntegrityError, OperationalError):
                raise
            except Exception:
                # The code, the notice or the copy still leaves, without the
                # house layout: its content alone says nothing more.
                _logger.warning("bf_meeting_landing: %s left without the mail layout",
                                template, exc_info=True)
            mail = Mail.create({
                "subject": subject,
                "body_html": body,
                "email_to": email_to,
                "email_from": company.partner_id.email_formatted or company.email,
                "auto_delete": True,
                "state": "outgoing",
            })
            if attachments:
                atts = self.env["ir.attachment"].sudo().create([{
                    "name": name,
                    "raw": raw,
                    "mimetype": mimetype,
                    "res_model": "mail.message",
                    "res_id": mail.mail_message_id.id,
                } for name, raw, mimetype in attachments])
                mail.attachment_ids = [(6, 0, atts.ids)]
        except (IntegrityError, OperationalError):
            raise  # concurrency: Odoo replays the request
        except Exception:
            # Wide on purpose: a tenant's stack of mail.mail overrides can raise
            # a UserError, which would answer 404 on a valid link.
            _logger.exception("bf_meeting_landing: standalone mail not queued")
            return Mail.browse()
        try:
            self.env.ref("mail.ir_cron_mail_scheduler_action").sudo()._trigger()
        except Exception:
            _logger.warning("bf_meeting_landing: queue not woken; the mail leaves "
                            "at its next run")
        return mail

    # ------------------------------------------------------------
    # Check
    # ------------------------------------------------------------

    @api.model
    def _check(self, email, code, ip=None):
        """True when `code` is the one in flight for `email`; the code is spent."""
        email = normalize(email)
        code = (code or "").strip()
        if not email or not code or len(code) > 12:
            return False
        otp = self._in_flight(email)
        if not otp:
            return False
        if self._tries_spent(email, ip):
            return False
        otp = otp.sudo()
        otp.attempts += 1
        given = fingerprint(self.env, f"landing-otp-{email}", code)
        if not otp.code_hash or not consteq(otp.code_hash, given):
            return False
        otp._kill()  # a right code serves once
        return True


class LandingDevice(models.Model):
    _name = "bf.meeting.landing.device"
    _description = "Browser recognised for meeting pages"
    _order = "id desc"
    _rec_name = "email"

    email = fields.Char(string="Proved address", readonly=True, index=True)
    token_hash = fields.Char(string="Device fingerprint", readonly=True, index=True)
    expires_at = fields.Datetime(string="Expires at", readonly=True, index=True)
    last_seen = fields.Datetime(string="Last seen", readonly=True)
    ip_address = fields.Char(string="IP address", readonly=True)

    @api.model
    def _days(self):
        return self.env["bf.meeting.landing.otp"]._param("device_days",
                                                         DEVICE_DAYS_DEFAULT)

    @api.model
    def _recognise(self, token):
        """The device of this cookie, if known and not expired; else empty."""
        empty = self.sudo().browse()
        if not token or not isinstance(token, str) or len(token) > 128 \
                or not token.isascii():
            return empty
        device = self.sudo().search([
            ("token_hash", "=", fingerprint(self.env, "landing-device", token)),
            ("expires_at", ">", fields.Datetime.now()),
        ], limit=1)
        if device:
            now = fields.Datetime.now()
            if not device.last_seen or device.last_seen < fields.Datetime.subtract(
                    now, minutes=SEEN_EVERY_MINUTES):
                device.last_seen = now
        return device

    @api.model
    def _remember(self, email, ip=None):
        """Create a device and return its token IN CLEAR, for the cookie only."""
        token = secrets.token_urlsafe(32)
        self.sudo().create({
            "email": normalize(email),
            "token_hash": fingerprint(self.env, "landing-device", token),
            "expires_at": fields.Datetime.add(fields.Datetime.now(), days=self._days()),
            "last_seen": fields.Datetime.now(),
            "ip_address": ip,
        })
        return token


class LandingSentDocument(models.Model):
    """A document of the agenda or report tab that really left in an email."""

    _name = "bf.meeting.landing.sent.document"
    _description = "Meeting document proven sent"
    _order = "id desc"

    attachment_id = fields.Many2one("ir.attachment", required=True, index=True,
                                    ondelete="cascade", readonly=True)
    res_model = fields.Char(readonly=True, required=True)
    res_id = fields.Integer(readonly=True, required=True, index=True)
    checksum = fields.Char(readonly=True)
    url = fields.Char(readonly=True)
    sent_at = fields.Datetime(readonly=True)

    @api.model
    def _record_from_body(self, record, body):
        """Note every tab document whose link is in `body`, as it is now."""
        body = str(body or "")
        if not body:
            return
        documents = record._bf_shared_documents(at_now=False)
        now = fields.Datetime.now()
        rows = []
        for att in documents:
            if att.type == "url":
                url = (att.url or "").strip()
                if not url or (url not in body and str(escape(url)) not in body):
                    continue
                rows.append({"url": url})
            else:
                if f"/web/content/{att.id}?" not in body:
                    continue
                rows.append({"checksum": att.checksum})
            rows[-1].update({"attachment_id": att.id, "res_model": record._name,
                             "res_id": record.id, "sent_at": now})
        if rows:
            self.sudo().create(rows)

    @api.model
    def _still_as_sent(self, attachments):
        """The attachments among `attachments` unchanged since they left."""
        proofs = self.sudo().search([("attachment_id", "in", attachments.ids)])
        ok = set()
        for proof in proofs:
            att = proof.attachment_id
            if att.type == "url":
                if proof.url and (att.url or "").strip() == proof.url:
                    ok.add(att.id)
            elif proof.checksum and att.checksum == proof.checksum:
                ok.add(att.id)
        return attachments.filtered(lambda a: a.id in ok)


MAIL_LAYOUT = "bf_onboarding_base.bf_mail_layout"
# Ink of a house layout (field bf_mail_sentier): a button is ink with white text.
SENTIER_INK = "#16222D"
BODY_MARK = "BFX-LANDING-BODY-MARK"
HEX_COLOUR = re.compile(r"^#(?:[0-9A-Fa-f]{3}){1,2}$")


def _colour(value, fallback):
    """A colour that may go into a style attribute: a hex value, else the fallback."""
    value = (value or "").strip() if isinstance(value, str) else ""
    return value if HEX_COLOUR.match(value) else fallback


def brand_values(company):
    """The colours the module's own emails still read, now that the common
    layout draws the header and footer.

    `button`: white text must stand on it. House layout (bf_mail_sentier): ink. Elsewhere, the
    brand accent darkened just enough for white text (bluefox_branding), else
    the dark brand colour; a light accent can fall well under 4.5:1 with white.
    """
    company = company.sudo()
    fields_ = company._fields
    dark = _colour(company.report_brand_dark if "report_brand_dark" in fields_ else "",
                   "#2E3132")
    if "bf_mail_sentier" in fields_ and company.bf_mail_sentier:
        button = SENTIER_INK
    elif hasattr(company, "_brand_primary_on_white") and "report_brand_primary" in fields_ \
            and company.report_brand_primary:
        button = _colour(company._brand_primary_on_white(), dark)
    else:
        button = dark
    return {"dark": dark, "button": button}


def layout_lang(env, company, en):
    """The language the layout renders in: its translatable parts (tagline,
    footer, legal links) follow the reader. Always an ACTIVE language: a
    context in an inactive one raises (« Invalid language code »).

    English: en_CA, else any active en_*, else en_US. French: the company's own
    language when it is French, else fr_CA, else any active fr_*. Nothing that
    fits: the current context's language.
    """
    active = [code for code, _name in env["res.lang"].get_installed()]
    if en:
        # en_US is always accepted in a context, active or not.
        wanted = ["en_CA"] + [c for c in active if c.startswith("en")]
        return next((c for c in wanted if c in active), "en_US")
    else:
        own = company.sudo().partner_id.lang or ""
        wanted = ([own] if own.startswith("fr") else []) + ["fr_CA"] \
            + [c for c in active if c.startswith("fr")]
    return next((c for c in wanted if c in active), env.lang or None)


def envelop(env, company, body, en):
    """The module's own email inside the common email layout
    (bf_onboarding_base.bf_mail_layout): bluefox_branding's layout (a dependency
    through bf_appointment), or a house layout that replaces it where the company
    ticks `bf_mail_sentier`.
    The four templates keep only their content; they used to draw their own
    small shell.

    The layout is rendered around a mark, replaced afterwards by the body:
    `mail.message.body` would pass it through the sanitizer. Rendered as superuser: whoever
    triggers the email (the organizer giving access) may not read the
    company. Local links (a banner, the logo) are made absolute: the
    reader's mailbox has no base URL.
    """
    from odoo.tools import is_html_empty

    env = env(context=dict(env.context, lang=layout_lang(env, company, en)), su=True)
    company = company.with_env(env)
    message = env["mail.message"].new({"body": Markup(f"<p>{BODY_MARK}</p>"), "preview": ""})
    html = str(env["ir.qweb"]._render(MAIL_LAYOUT, {
        "message": message,
        "company": company,
        "is_html_empty": is_html_empty,
        "has_button_access": False,
        "subtitles": [],
        "tracking_values": [],
        "signature": "",
        "email_add_signature": False,
    }, minimal_qcontext=True))
    if html.count(f"<p>{BODY_MARK}</p>") != 1:
        raise ValueError("bf_meeting_landing: the body mark left the mail layout")
    html = html.replace(f"<p>{BODY_MARK}</p>", str(body))
    return Markup(env["mail.render.mixin"]._replace_local_links(html))


def mask(email):
    """`a***@domain.com`: enough to recognise one's own box, not to learn one."""
    if "@" not in (email or ""):
        return ""
    local, domain = email.rsplit("@", 1)
    return "%s***@%s" % (local[:1] if len(local) > 1 else "", domain)


def plain_paragraphs(text):
    """Visitor text as safe HTML paragraphs."""
    parts = [p.strip() for p in (text or "").split("\n")]
    return Markup("").join(Markup("<p>%s</p>") % p for p in parts if p)
