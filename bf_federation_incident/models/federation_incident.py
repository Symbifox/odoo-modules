"""The instant ticket: an error seen on a managed instance, handed to its IT provider.

One model on both sides, like `federation.document`: the managed instance
creates the report from the error dialog and shares it, the provider receives
the mirror. `direction` says which side a record is on.

What travels is what the error dialog already showed the person, minus what
looks like personal data. The provider acts for the client under its mandate;
it still receives the least it needs to diagnose, not the record the person
was editing.
"""

import logging
import re
from datetime import timedelta

from markupsafe import Markup

from odoo import _, api, fields, models, release
from odoo.http import request

from odoo.addons.bf_federation.models import transport

_logger = logging.getLogger(__name__)

KINDS = [("server", "Server error"), ("client", "Client error"), ("warning", "Warning")]
MAX_TITLE = 200
MAX_MESSAGE = 2000
MAX_TRACEBACK = 20000
MAX_PAGE = 500
#: A person can send this many tickets an hour; past that, the dialog says so.
RATE_PER_HOUR = 20
#: The same error from the same person within this delay is the same ticket.
REPEAT_MINUTES = 10

_EMAIL = re.compile(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+")
# A run of digits and separators; replaced only when it holds nine digits or more
# (telephone, social insurance, card, account numbers). A date keeps its eight.
_NUMBER_RUN = re.compile(r"\+?\d[\d \-().]{5,}\d")
_POSTAL_CODE = re.compile(r"\b[ABCEGHJ-NPRSTVXY]\d[ABCEGHJ-NPRSTV-Z] ?\d[ABCEGHJ-NPRSTV-Z]\d\b", re.IGNORECASE)
# PostgreSQL quotes the offending value back: « Key (email)=(jane@x.ca) already exists ».
_CONSTRAINT_VALUE = re.compile(r"\)=\(([^)]*)\)")
_PY_FRAME = re.compile(r'File "([^"]+)", line \d+, in (\S+)')
_JS_FRAME = re.compile(r"at (\S+) \(([^)]+?)(?::\d+:\d+)?\)")
_JS_MODULE = re.compile(r"@([a-z0-9_]+)/")


def redact(text):
    """Remove what looks like personal data from a message or a stack."""
    if not text:
        return ""
    text = _EMAIL.sub("[email]", text)
    text = _CONSTRAINT_VALUE.sub(")=([value])", text)
    text = _POSTAL_CODE.sub("[postal code]", text)
    return _NUMBER_RUN.sub(
        lambda m: "[number]" if sum(c.isdigit() for c in m.group(0)) >= 9 else m.group(0), text)


def cap(text, limit):
    """Keep the head and the tail: the cause is at one end, the crash at the other."""
    if not text or len(text) <= limit:
        return text or ""
    head = limit * 6 // 10
    return text[:head] + "\n[…]\n" + text[-(limit - head):]


def frames(stack):
    """The frames that name where it broke, closest to the error first, without line numbers.

    Line numbers move with every version; the file and the function don't. A
    Python stack reads top-down to the error, a JavaScript one bottom-up.
    """
    py = _PY_FRAME.findall(stack or "")
    if py:
        return ["/".join(path.split("/")[-3:]) + ":" + func for path, func in reversed(py)]
    return [path.split("/")[-1].split("?")[0] + ":" + func for func, path in _JS_FRAME.findall(stack or "")]


class FederationIncident(models.Model):
    _name = "federation.incident"
    _description = "Instant ticket"
    _inherit = ["mail.thread", "federation.federable"]
    _order = "id desc"
    # The person who reported it only reads it, and still answers in its chatter.
    _mail_post_access = "read"

    _federation_kind = "incident"
    _federation_verbs = ("ticket",)

    name = fields.Char(string="Summary", required=True)
    direction = fields.Selection(
        [("sent", "Sent from here"), ("received", "Received")],
        string="Direction", required=True, default="sent", readonly=True)
    kind = fields.Selection(KINDS, string="Kind", required=True, default="server", readonly=True)
    error_title = fields.Char(string="Dialog title", readonly=True)
    exception_name = fields.Char(string="Exception", readonly=True)
    message = fields.Text(string="Message", readonly=True)
    traceback = fields.Text(string="Technical details", readonly=True)
    page = fields.Char(string="Page", readonly=True, help="Where the error appeared, on the instance that reported it.")
    res_model = fields.Char(string="Model", readonly=True)
    modules = fields.Text(string="Modules involved", readonly=True,
                          help="The modules named in the stack, with the version installed where it broke.")
    odoo_version = fields.Char(string="Odoo version", readonly=True)
    user_agent = fields.Char(string="Browser", readonly=True)
    lang = fields.Char(string="Language", readonly=True)
    fingerprint = fields.Char(string="Fingerprint", readonly=True, index=True,
                              help="Same error, same fingerprint: repeats are recognised by it.")
    occurred_at = fields.Datetime(string="Occurred on", readonly=True, default=fields.Datetime.now)

    reporter_id = fields.Many2one("res.users", string="Reported by", readonly=True, index=True)
    reporter_name = fields.Char(string="Reporter", readonly=True)
    reporter_email = fields.Char(string="Reporter's e-mail", readonly=True)

    delivery_state = fields.Selection(
        [("pending", "Waiting for the provider"), ("received", "Received by the provider"),
         ("failed", "Not delivered")],
        string="Delivery", default="pending", readonly=True, tracking=True)
    delivered_at = fields.Datetime(string="Delivered on", readonly=True)
    ticket_ref = fields.Char(string="Ticket", readonly=True, tracking=True,
                             help="The ticket number at the provider.")
    ticket_stage = fields.Char(string="Ticket stage", readonly=True, tracking=True)
    ticket_closed = fields.Boolean(string="Ticket closed", readonly=True)
    company_id = fields.Many2one("res.company", string="Company", default=lambda self: self.env.company)
    active = fields.Boolean(default=True)

    # --- The federation contract -------------------------------------------------------
    def _federation_allowed_peers(self):
        """A report goes to the provider this company designated; a mirror stays with its sender."""
        self.ensure_one()
        Peer = self.env["federation.peer"].sudo()
        if self.direction == "received":
            return Peer.search([("state", "=", "active")])
        return Peer._incident_providers(self.company_id)

    def _search_federation_possible(self, operator, value):
        wanted = bool(value) if operator in ("=", "==") else not bool(value)
        return [("direction", "=" if wanted else "!=", "sent")]

    def _federation_label_the(self):
        return _("the instant ticket")

    def _federation_label_this(self):
        return _("this instant ticket")

    def _federation_notify_partners(self):
        """Who hears about it here: the reporter on the sending side, the peer's contact on the other."""
        self.ensure_one()
        if self.direction == "sent":
            return self.reporter_id.partner_id
        return self.federation_peer_id.mirror_user_id.partner_id

    def _federation_card(self):
        self.ensure_one()
        base = self.env["federation.peer"]._our_base_url()
        return {
            "name": self.name,
            "kind": self.kind,
            "title": self.error_title or "",
            "exception": self.exception_name or "",
            "message": self.message or "",
            "traceback": self.traceback or "",
            "page": self.page or "",
            "model": self.res_model or "",
            "modules": self.modules or "",
            "odoo_version": self.odoo_version or "",
            "user_agent": self.user_agent or "",
            "lang": self.lang or "",
            "fingerprint": self.fingerprint or "",
            "occurred_at": self.occurred_at.strftime("%Y-%m-%d %H:%M:%S") if self.occurred_at else "",
            "reporter": {"name": self.reporter_name or "", "email": self.reporter_email or ""},
            "url": (f"{base}{self.page}" if self.direction == "sent" and base
                    and (self.page or "").startswith("/") else False),
        }

    @api.model
    def _federation_mirror_vals(self, peer, card):
        reporter = card.get("reporter") if isinstance(card.get("reporter"), dict) else {}
        kind = card.get("kind") if card.get("kind") in dict(KINDS) else "server"

        def text(key, limit):
            value = card.get(key)
            return cap(transport.strip_control(value), limit) if isinstance(value, str) else ""

        return {
            "name": transport.clean_text(card.get("name"), MAX_TITLE) or _("(no summary)"),
            "direction": "received",
            "kind": kind,
            "error_title": transport.clean_text(card.get("title"), MAX_TITLE),
            "exception_name": transport.clean_text(card.get("exception"), MAX_TITLE),
            "message": text("message", MAX_MESSAGE),
            "traceback": text("traceback", MAX_TRACEBACK),
            "page": transport.clean_text(card.get("page"), MAX_PAGE),
            "res_model": transport.clean_text(card.get("model"), 128),
            "modules": text("modules", 2000),
            "odoo_version": transport.clean_text(card.get("odoo_version"), 60),
            "user_agent": transport.clean_text(card.get("user_agent"), 300),
            "lang": transport.clean_text(card.get("lang"), 16),
            "fingerprint": transport.clean_text(card.get("fingerprint"), 40),
            "occurred_at": transport.valid_datetime(card.get("occurred_at"), bounded=True) or fields.Datetime.now(),
            "reporter_name": transport.clean_text(reporter.get("name"), 120),
            "reporter_email": transport.clean_text(reporter.get("email"), 200),
            "delivery_state": "received",
            "delivered_at": fields.Datetime.now(),
            "company_id": peer.company_id.id,
            "federation_peer_id": peer.id,
        }

    @api.model
    def _federation_receive(self, peer, card):
        incident = self.create(self._federation_mirror_vals(peer, card))
        note = incident.message_post(
            body=Markup(_("<p>Instant ticket from %(peer)s, reported by <b>%(who)s</b>: %(what)s</p>")) % {
                "peer": peer.name, "who": incident.reporter_name or _("someone"), "what": incident.name},
            message_type="comment", subtype_xmlid="mail.mt_note")
        partners = incident._federation_notify_partners()
        if partners:
            incident.message_subscribe(partner_ids=partners.ids)
        incident._incident_received(peer, note)
        return incident

    def _incident_received(self, peer, note):
        """The mirror exists; a helpdesk bridge turns it into a ticket here."""
        return

    def _incident_linked(self, link):
        """The mirror's link exists: what the provider sends back once it can."""
        return

    def _federation_apply_card(self, link, card):
        """The same report shared again: refresh what it says, keep what happened to it.

        Only the mirror of a report received from the client takes a card. The
        report a person sent from here is theirs: the provider cannot rewrite it.
        """
        self.ensure_one()
        if link.origin != "remote" or self.direction != "received":
            return False
        vals = self._federation_mirror_vals(link.peer_id, card)
        for key in ("direction", "federation_peer_id", "company_id", "delivery_state", "delivered_at"):
            vals.pop(key, None)
        self._federation_silent().write(vals)
        return True

    def _federation_apply_ticket(self, link, data):
        """The provider's ticket number and stage, back on the report.

        Only on the report sent from here: the client never writes the state of
        the provider's own ticket onto the provider's mirror.
        """
        self.ensure_one()
        if self.direction != "sent" or link.origin != "local":
            return False
        number = transport.clean_text(data.get("number"), 40)
        stage = transport.clean_text(data.get("stage"), 80)
        closed = bool(data.get("closed"))
        if (number, stage, closed) == (self.ticket_ref or "", self.ticket_stage or "", self.ticket_closed):
            return True
        first = not self.ticket_ref
        self._federation_silent().write({"ticket_ref": number, "ticket_stage": stage, "ticket_closed": closed})
        values = {"peer": link.peer_id.name, "number": number or "?", "stage": stage or "?"}
        if first:
            body = Markup(_("<p>%(peer)s opened ticket <b>%(number)s</b> (%(stage)s).</p>")) % values
        elif closed:
            body = Markup(_("<p>At %(peer)s, ticket <b>%(number)s</b> is closed (%(stage)s).</p>")) % values
        else:
            body = Markup(_("<p>At %(peer)s, ticket <b>%(number)s</b> is now at stage « %(stage)s ».</p>")) % values
        note = link._note(body)
        link._inbox_notify(note)
        return True

    def _federation_share_note(self, peer):
        self.ensure_one()
        self.sudo().with_context(federation_inbound=True).message_post(
            body=_("Instant ticket handed to %s: the message and technical details, "
                   "without what looks like personal data.") % peer.name,
            message_type="comment", subtype_xmlid="mail.mt_note")

    # --- ORM wiring the federation base expects in the concrete model ----------------
    @api.model_create_multi
    def create(self, vals_list):
        for vals in vals_list:
            self._federation_check_writer(vals)
        incidents = super().create(vals_list)
        incidents._federation_hook_create()
        return incidents

    def write(self, vals):
        links, before = self._federation_hook_before_write(vals)
        res = super().write(vals)
        self._federation_hook_after_write(vals, links, before)
        return res

    def unlink(self):
        self._federation_hook_unlink()
        return super().unlink()

    # --- From the error dialog -----------------------------------------------------------
    @api.model
    def _modules_in(self, stack):
        """« module version » for every installed module the stack names, in order of appearance."""
        installed = {m.name: m.latest_version for m in self.env["ir.module.module"].sudo().search(
            [("state", "=", "installed")])}
        seen = []
        for path, _func in _PY_FRAME.findall(stack or ""):
            for part in path.split("/"):
                if part in installed and part not in seen:
                    seen.append(part)
                    break
        for name in _JS_MODULE.findall(stack or ""):
            if name in installed and name not in seen:
                seen.append(name)
        return "\n".join(f"{name} {installed[name] or ''}".strip() for name in seen[:20])

    @api.model
    def _fingerprint_of(self, exception_name, message, stack):
        shape = re.sub(r"'[^']*'|\"[^\"]*\"|«[^»]*»", "''", message or "")
        shape = re.sub(r"\d+", "0", shape)[:160]
        return transport.fingerprint(exception_name or "", "|".join(frames(stack)[:4]), shape)

    @api.model
    def _summary_of(self, kind, title, exception_name, message):
        what = (exception_name or "").rsplit(".", 1)[-1] or title or dict(KINDS)[kind]
        first = next((line.strip() for line in (message or "").splitlines() if line.strip()), "")
        return transport.clean_text(f"{what}: {first}" if first else what, MAX_TITLE)

    @api.model
    def _incident_company(self):
        """The company the person is working in: the first of the web client's ``cids``
        cookie when it is one of theirs, else their default company. A report never
        goes to the provider of another of their companies."""
        user = self.env.user
        first = 0
        try:
            cids = request.httprequest.cookies.get("cids") or "" if request else ""
            first = int(re.split(r"[-,]", cids)[0]) if cids else 0
        except (ValueError, RuntimeError, AttributeError):
            first = 0
        return user.company_ids.filtered(lambda c: c.id == first) or user.company_id

    @api.model
    def _report_from_client(self, payload, deliver_now=True):
        """Create the report the error dialog asks for, share it, and try to deliver it now.

        Rendered to the dialog: whether it left, and what to tell the person.
        """
        user = self.env.user
        if not user._is_internal():
            return {"ok": False, "reason": "not_allowed"}
        peer = self.env["federation.peer"].sudo()._incident_providers(self._incident_company())[:1]
        if not peer:
            return {"ok": False, "reason": "no_provider"}
        payload = payload if isinstance(payload, dict) else {}
        kind = payload.get("kind") if payload.get("kind") in dict(KINDS) else "server"
        if kind == "warning" and peer.incident_scope != "all":
            return {"ok": False, "reason": "scope", "provider": peer.name}

        def text(key, limit):
            value = payload.get(key)
            return cap(redact(transport.strip_control(value)), limit) if isinstance(value, str) else ""

        exception_name = transport.clean_text(payload.get("exception_name"), MAX_TITLE)
        title = transport.clean_text(payload.get("title"), MAX_TITLE)
        message = text("message", MAX_MESSAGE)
        stack = text("traceback", MAX_TRACEBACK)
        fingerprint = self._fingerprint_of(exception_name, message, stack)
        Incident = self.sudo()
        now = fields.Datetime.now()
        repeat = Incident.search([
            ("reporter_id", "=", user.id), ("direction", "=", "sent"), ("fingerprint", "=", fingerprint),
            ("create_date", ">=", now - timedelta(minutes=REPEAT_MINUTES))], limit=1)
        if repeat:
            return repeat._client_status(repeated=True)
        if Incident.search_count([("reporter_id", "=", user.id), ("direction", "=", "sent"),
                                  ("create_date", ">=", now - timedelta(hours=1))]) >= RATE_PER_HOUR:
            return {"ok": False, "reason": "rate", "provider": peer.name}
        page = payload.get("page") if isinstance(payload.get("page"), str) else ""
        # The path only: a query string or an anchor can carry a token, a search or a name.
        page = re.split(r"[?#]", page, maxsplit=1)[0]
        # The share note says what was handed over; Odoo's « created » line would only repeat it.
        incident = Incident.with_context(mail_create_nolog=True).create({
            "name": self._summary_of(kind, title, exception_name, message),
            "direction": "sent",
            "kind": kind,
            "error_title": title,
            "exception_name": exception_name,
            "message": message,
            "traceback": stack,
            "page": transport.clean_text(page, MAX_PAGE) if page.startswith("/") else "",
            "res_model": transport.clean_text(payload.get("model"), 128),
            "modules": self._modules_in(stack),
            "odoo_version": release.version,
            "user_agent": transport.clean_text(payload.get("user_agent"), 300),
            "lang": user.lang or "",
            "fingerprint": fingerprint,
            "occurred_at": now,
            "reporter_id": user.id,
            "reporter_name": user.name,
            "reporter_email": user.email or "",
            "company_id": peer.company_id.id or user.company_id.id,
            "federation_peer_id": peer.id,
        })
        incident.message_subscribe(partner_ids=user.partner_id.ids)
        if deliver_now:
            incident._deliver_now()
        return incident._client_status()

    def _deliver_now(self):
        """Hand the report over within the person's click, instead of at the next outbox pass.

        A provider that doesn't answer leaves the entry in the outbox, whose own
        retries take over: the person is told it will leave, not that it failed.
        """
        self.ensure_one()
        link = self._federation_link()
        if not link:
            return False
        entries = self.env["federation.outbox"].sudo().search(
            [("link_id", "=", link.id), ("state", "=", "pending")], order="id")
        for entry in entries:
            try:
                ok, _status = entry._deliver()
            except Exception:  # noqa: BLE001
                _logger.exception("bf_federation_incident: immediate delivery of %s failed", self.id)
                return False
            if not ok:
                return False
        return True

    def _client_status(self, repeated=False):
        self.ensure_one()
        return {
            "ok": True,
            "state": self.delivery_state,
            "incident_id": self.id,
            "provider": self.federation_peer_id.name or "",
            "ticket": self.ticket_ref or "",
            "repeated": repeated,
        }
