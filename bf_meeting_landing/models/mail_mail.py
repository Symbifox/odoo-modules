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

import html
import logging
import re
import textwrap

from markupsafe import Markup, escape

from odoo import models, tools
from odoo.addons.bf_meeting.models.linkify import place_without_links

from .landing_access import brand_values, envelop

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
# What a sensitive meeting sends as a link only.
LINK_ONLY_MODELS = ("meeting.agenda", "meeting.record")
# What leaves when even the link-only email cannot be built: no content.
FALLBACK_SUBJECT = "Rencontre protégée / Protected meeting"
FALLBACK_BODY = Markup(
    "<p>Bonjour,</p><p>Du nouveau au sujet d'une rencontre protégée. Son contenu "
    "ne part pas par courriel : demandez-le à l'organisation de la rencontre.</p>"
    "<p>Hello,</p><p>There is news about a protected meeting. Its content is not "
    "sent by email: please ask the organizer.</p>")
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


# --------------------------------------------------------------------------
# Labels: what the guest READS next to the link.
# --------------------------------------------------------------------------
# Once the room becomes the page, « Visio : https://…/rencontre/<43 chars> »
# is a long raw address under a label that no longer says what it opens. The
# templates are left as they are (noupdate, translated, restyled by
# bluefox_branding); the email that leaves is relabelled instead, next to each
# link whose address is the room. The label's own words give the language.
LABELS = {
    # label read in the template -> language
    "visio": "fr", "vidéo": "fr", "vidéoconférence": "fr", "où": "fr",
    "lien de visio": "fr",
    "video call": "en", "video": "en", "video conference": "en",
    "videoconference": "en", "where": "en", "video link": "en",
}
PAGE_LABEL = {"fr": "Page du rendez-vous", "en": "Meeting page"}
# A raw address as link text becomes words that say what the page holds.
PAGE_TEXT = {"fr": "visio et documents de la rencontre",
             "en": "video call and meeting documents"}
# A « Lieu » line that only repeats the room (« Nextcloud Talk — <room> »
# included): gone, the page's line is right there. A real address stays.
_PLACE_LINE = re.compile(
    r"<li\b[^>]*>\s*<(?:strong|b)\b[^>]*>\s*(?:Lieu|Location|Where|Où)[\s\xa0]*:?\s*"
    r"</(?:strong|b)>(?P<li>.*?)</li>"
    r"|<tr\b[^>]*>\s*<td\b[^>]*>\s*(?:Lieu|Location|Where|Où)[\s\xa0]*:?\s*</td>"
    r"\s*<td\b[^>]*>(?P<td>.*?)</td>\s*</tr>",
    re.S | re.I)

_ANCHOR = re.compile(r"<a\b(?P<attrs>[^>]*)>(?P<inner>.*?)</a>", re.S | re.I)
_HREF = re.compile(r"""\bhref\s*=\s*(?:"([^"]*)"|'([^']*)')""", re.I)
_TAGS = re.compile(r"<[^>]+>")
# The label just before the link: « <strong>Visio :</strong> <a … » or, in a
# table, « <td>Vidéo</td><td …> <a … ».
_LABEL_STRONG = re.compile(
    r"(<(?:strong|b)\b[^>]*>)(?P<label>[^<]{1,40})(</(?:strong|b)>)\s*$", re.I)
_LABEL_CELL = re.compile(
    r"(<td\b[^>]*>)(?P<label>[^<]{1,40})(</td>\s*<td\b[^>]*>)\s*$", re.I)


def _href(anchor):
    found = _HREF.search(anchor.group("attrs"))
    return html.unescape((found.group(1) or found.group(2)) if found else "").strip()


def _drop_place(match, links):
    value = match.group("li") if match.group("li") is not None else match.group("td")
    # Other links on the line (« Voir la carte ») are not part of the place.
    bare = _text(_ANCHOR.sub(
        lambda a: a.group(0) if _href(a) in links else "", value))
    if not any(link in bare for link in links):
        return match.group(0)  # a real place, the room is not in it
    return match.group(0) if place_without_links(bare, links) else ""


def _text(fragment):
    return html.unescape(_TAGS.sub("", fragment)).replace("\xa0", " ").strip()


def _label_lang(label):
    key = label.replace("\xa0", " ").strip().rstrip(":").strip().lower()
    return LABELS.get(key)


def _new_label(label, lang):
    """The page's label, with the colon the old one had, spaced the same way."""
    m = re.match(r"^(?P<lead>\s*)(?P<word>.*?)(?P<colon>[\s\xa0]*:)?(?P<tail>\s*)$", label, re.S)
    return m.group("lead") + PAGE_LABEL[lang] + (m.group("colon") or "") + m.group("tail")


def _body_lang(body):
    return "fr" if re.search(r"\b(Bonjour|rencontre|rendez-vous)\b", body, re.I) else "en"


def label_rooms(body, rooms):
    """`body` with the label and raw text of each room link made the page's.

    Runs BEFORE `swap_rooms`, which then points the links at the page. Only a
    link whose address IS the room is touched, with the label right before it;
    any other text stays as written.
    """
    if not body:
        return body
    is_markup = isinstance(body, Markup)
    text = str(body)
    links = {(r or "").strip() for r in rooms}
    links = {r for r in links if r.startswith(("http://", "https://"))}
    if not links:
        return body
    out, pos, found = [], 0, False
    for m in _ANCHOR.finditer(text):
        if _href(m) not in links:
            continue
        found = True
        before = text[pos:m.start()]
        lang = None
        for pattern in (_LABEL_STRONG, _LABEL_CELL):
            label = pattern.search(before)
            if label and _label_lang(_text(label.group("label"))):
                lang = _label_lang(_text(label.group("label")))
                before = (before[:label.start("label")]
                          + str(escape(_new_label(html.unescape(label.group("label")), lang)))
                          + before[label.end("label"):])
                break
        inner = m.group("inner")
        if _text(inner) in links:
            inner = str(escape(PAGE_TEXT[lang or _body_lang(text)]))
        out.append(before)
        out.append(f"<a{m.group('attrs')}>{inner}</a>")
        pos = m.end()
    out.append(text[pos:])
    text = "".join(out)
    if found:  # never drop the only line that leads to the meeting
        text = _PLACE_LINE.sub(lambda m: _drop_place(m, links), text)
    return Markup(text) if is_markup else text


def swap_preview(body, message, rooms, landing):
    """`body` with the inbox preview (hidden text at its top) rebuilt.

    Odoo writes `message.preview`, cut from the KEPT body, before the email's
    content: « … Lieu : Nextcloud Talk — [...] » would be the first thing the
    guest reads in their inbox. Rebuilt from the kept body as it leaves, the way
    `mail.message._compute_preview` builds it. Left alone when the old preview
    is not found exactly once.
    """
    old = (message and message.preview) or ""
    if not body or not old or not message.body:
        return body
    leaving = swap_rooms(label_rooms(message.body, rooms), rooms, landing)
    new = textwrap.shorten(tools.mail.html_to_inner_content(leaving), 190)
    new_text = str(escape(new))
    text = str(body)
    # As written, or with its room already swapped for the page.
    for old_text in (str(escape(old)), swap_rooms(str(escape(old)), rooms, landing)):
        if old_text != new_text and text.count(old_text) == 1:
            text = text.replace(old_text, new_text)
            break
    else:
        return body
    return Markup(text) if isinstance(body, Markup) else text


def _is_ics(name, mimetype):
    return (mimetype or "").startswith("text/calendar") or (
        (name or "").lower().endswith(".ics"))


class MailMail(models.Model):
    _inherit = "mail.mail"

    def _prepare_outgoing_list(self, *args, **kwargs):
        emails = super()._prepare_outgoing_list(*args, **kwargs)
        if not self.res_id or self.model not in EVENT_PATH:
            return emails  # every other email of the instance: nothing to do
        if self.model in LINK_ONLY_MODELS:
            # Apart from the room swap and FAILING CLOSED: content and PDF must never leave because
            # something raised on the way.
            self._bf_landing_guard_sensitive(emails)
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
        if not room.startswith(("http://", "https://")):
            return  # a sensitive meeting without a room: no room to swap
        for email in emails:
            body = email.get("body")
            if body:
                swapped = swap_rooms(label_rooms(body, {room}), {room}, landing)
                swapped = swap_preview(swapped, self.mail_message_id, {room}, landing)
                if swapped != body:
                    email["body"] = swapped
                    email["body_alternative"] = tools.html2plaintext(swapped)
            if email.get("attachments"):
                email["attachments"] = [
                    (name, _bf_swap_ics(raw, room, landing)
                     if _is_ics(name, mimetype) else raw, mimetype)
                    for name, raw, mimetype in email["attachments"]
                ]


    # ------------------------------------------------------------
    # Sensitive meetings
    # ------------------------------------------------------------

    def _bf_landing_sensitive_event(self):
        """The CURRENT event of this agenda or report if it is sensitive, else
        False. Current: a series edit leaves the agenda on the archived
        occurrence, and the box is ticked on its successor."""
        if self.model not in self.env:
            return False
        record = self.env[self.model].sudo().browse(self.res_id).exists()
        event = record.calendar_event_id if record else False
        if not event:
            return False
        current = event._bf_landing_current()
        return current if current.bf_sensitive else False

    def _bf_landing_guard_sensitive(self, emails):
        try:
            with self.env.cr.savepoint():
                event = self._bf_landing_sensitive_event()
        except Exception:
            # Unknown: treated as sensitive. An error here means something is
            # broken, and a stripped email is the cheaper mistake.
            _logger.exception("bf_meeting_landing: sensitivity of mail %s unknown", self.id)
            event = True
        if event:
            self._bf_landing_link_only(emails, event)

    def _bf_landing_link_only(self, emails, event):
        """Every email of a sensitive meeting's agenda or report, to anyone who
        is not an internal user, leaves as a link to the page.

        Its body, its attachments (the PDF) and its subject are replaced: the
        guest reads the content on the page, after the code. The copy Odoo
        keeps stays whole, and so does what an internal user receives (they
        read the same document in Odoo). Whatever fails, the copy still leaves
        stripped (`FALLBACK`), never whole.
        """
        record = self.env[self.model].sudo().browse(self.res_id)
        for email in emails:
            try:
                if self._bf_landing_to_internal(email):
                    continue
            except Exception:
                _logger.exception("bf_meeting_landing: recipient of mail %s unread", self.id)
            body, subject = FALLBACK_BODY, FALLBACK_SUBJECT
            if event is True:  # sensitivity unknown: the bare notice
                email.update(body=body, body_alternative=tools.html2plaintext(body),
                             attachments=[], subject=subject)
                continue
            try:
                with self.env.cr.savepoint():
                    landing = event._bf_landing_url()
                    values = self._bf_landing_link_only_values(record, event, landing)
                    content = self.env["ir.qweb"].sudo()._render(
                        "bf_meeting_landing.mail_link_only", values)
                    body = envelop(self.env, values["brand_company"], content,
                                   values["_en"])
                    subject = values["subject"]
            except Exception:
                _logger.exception("bf_meeting_landing: mail %s left with the bare notice",
                                  self.id)
                body, subject = FALLBACK_BODY, FALLBACK_SUBJECT
            email["body"] = body
            email["body_alternative"] = tools.html2plaintext(body)
            email["attachments"] = []
            email["subject"] = subject

    def _bf_landing_to_internal(self, email):
        """True when every address of this outgoing email is an internal user's."""
        partner = email.get("partner_id")
        if partner:
            return bool(partner.sudo().user_ids.filtered(lambda u: not u.share))
        addresses = [tools.email_normalize(a) for a in
                     (email.get("email_to") or []) + (email.get("email_cc") or [])]
        if not addresses or not all(addresses):
            return False
        Users = self.env["res.users"].sudo()
        return all(Users.search_count([("share", "=", False),
                                       ("email_normalized", "=", a)], limit=1)
                   for a in addresses)

    def _bf_landing_link_only_values(self, record, event, landing):
        lang = (getattr(record, "lang", False) or event.user_id.lang or "fr_CA")
        en = not lang.startswith("fr")
        preview = event._bf_landing_preview()
        company = (record.company_id if "company_id" in record._fields else False) \
            or event.user_id.company_id or self.env.company
        moment = event._bf_landing_when(lang, company)
        when = ", ".join(x for x in (moment["day"], moment["time"]) if x)
        kind = "agenda" if record._name == "meeting.agenda" else "report"
        label = ({"agenda": "Agenda", "report": "Meeting report"} if en else
                 {"agenda": "Ordre du jour", "report": "Compte rendu"})[kind]
        shown = event.name if preview == "title" and event.name else when
        subject = f"{label} : {shown}" if not en else f"{label}: {shown}"
        if preview == "brand":
            subject = label
        return {
            "_en": en,
            "kind": kind,
            "no_page": not landing,
            "when": when if preview != "brand" else "",
            "title": event.name if preview == "title" else "",
            "organizer": event.user_id.partner_id.name if preview != "brand" else "",
            **brand_values(company),
            "brand_company": company,
            "landing": landing,
            "subject": subject,
        }

    def _postprocess_sent_message(self, success_pids, failure_reason=False,
                                  failure_type=None):
        """Note the tab documents that really left."""
        for mail in self:
            if failure_type and not success_pids:
                continue
            if mail.model not in LINK_ONLY_MODELS or not mail.res_id:
                continue
            try:
                with self.env.cr.savepoint():
                    mail._bf_landing_note_documents(success_pids)
            except Exception:
                _logger.exception("bf_meeting_landing: documents of mail %s not noted",
                                  mail.id)
        return super()._postprocess_sent_message(
            success_pids, failure_reason=failure_reason, failure_type=failure_type)

    def _bf_landing_note_documents(self, success_pids):
        if self.model not in self.env:
            return
        record = self.env[self.model].sudo().browse(self.res_id).exists()
        event = record.calendar_event_id.sudo() if record else False
        if not record or not event:
            return
        if self._bf_landing_sensitive_event():
            return  # the documents did not leave: the body was replaced
        if not self._bf_landing_is_a_send() or not self._bf_landing_reached_outside(
                success_pids):
            return
        self.env["bf.meeting.landing.sent.document"]._record_from_body(
            record, self.body_html)

    def _bf_landing_is_a_send(self):
        """The agenda or report itself, not any email of its thread:
        a chat notification or a note could carry a
        document's address typed by anyone.

        - direct send (`template.send_mail`): an `email_outgoing` message;
        - composer: a public comment by an internal user, addressed to
          recipients, carrying the PDF.
        """
        message = self.mail_message_id
        if not message:
            return False
        if message.message_type == "email_outgoing":
            return True
        return bool(
            message.message_type == "comment"
            and message.partner_ids and message.attachment_ids
            and message.author_id.user_ids.filtered(lambda u: not u.share))

    def _bf_landing_reached_outside(self, success_pids):
        """True when the email reached someone who is not an internal user."""
        # The queue hands res.partner RECORDS (the outgoing dict's
        # `partner_id`), not ids: both are accepted.
        ids = [getattr(p, "id", p) for p in (success_pids or []) if p]
        partners = self.env["res.partner"].sudo().browse(ids)
        if partners.filtered(lambda p: not p.user_ids.filtered(lambda u: not u.share)):
            return True
        if self.email_to:
            return not self._bf_landing_to_internal(
                {"email_to": tools.email_split(self.email_to), "email_cc": []})
        return False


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
