"""Rewrite the links of an outgoing email into tracked short links (/r/<code>).

The rewrite runs in ``ir.mail_server.build_email``, once per sub-email (one per
recipient or group of recipients), on the final body. It edits the href values
in place with a regular expression instead of re-serialising the document: an
email layout (doctype, conditional comments for Outlook, inline styles) must
reach the recipient byte for byte, except for the links.

Precedence of the four levels, the most precise winning:
message > recipient > project > general setting.
Among several recipients of the same sub-email, a single "never" wins.

Only our own emails are rewritten: never an incoming email relayed to a user
(message type ``email``), never a message whose author is not an internal user.
Nor the links that someone else wrote in our emails: a link inside a quoted
message (a reply that quotes an incoming email), or a link that an incoming email
of the same document already contains.
"""

import bisect
import html
import re
from itertools import pairwise
from urllib.parse import parse_qsl, unquote, urlsplit

from markupsafe import Markup

from odoo import api, models, tools

# ----------------------------------------------------------------------
# Finding the href values
# ----------------------------------------------------------------------
# One HTML attribute: a name, then an optional value (double quoted, single quoted
# or bare). No part of it can cross a "<": a scan that starts on "<a" stops at the
# next tag at the latest, which keeps the cost linear on malformed HTML (400 "<a
# href="x" without ">" cost 27 s with the former pattern, built on ".*?" and DOTALL).
_ATTR = r"""[^\s"'<>/=]+(?:\s*=\s*(?:"[^"<]*"|'[^'<]*'|[^\s"'<>=`]+))?"""
# Either an HTML comment (left untouched, including Outlook conditional comments
# "<!--[if mso]>...<![endif]-->": a link inside one is not rewritten), or an <a> tag
# whose own "href" attribute (not data-href, not a href quoted inside a title) has
# a quoted value without line break nor "<>". Group "href" is the raw (escaped) value.
_ANCHOR_HREF = re.compile(
    r"(?P<comment><!--(?s:.*?)(?:-->|\Z))"
    r"|(?P<head><a(?:\s+" + _ATTR + r")*?\s+href\s*=\s*)"
    r"(?P<q>[\"'])(?P<href>(?:(?!(?P=q))[^<>\r\n])*)(?P=q)"
    r"(?P<tail>(?:\s+" + _ATTR + r")*\s*/?>)",
    re.IGNORECASE,
)
# End of the link text: its closing tag, or the next link at the latest.
_ANCHOR_END = re.compile(r"</a\s*>|<a[\s>]", re.IGNORECASE)
_TAG = re.compile(r"<[^<>]*>")
# Any tag (opening or closing) or comment, for the quoted parts. Same attribute
# pattern, same linear cost on malformed HTML.
_ANY_TAG = re.compile(
    r"(?P<comment><!--(?s:.*?)(?:-->|\Z))"
    r"|<(?P<close>/)?(?P<name>[A-Za-z][A-Za-z0-9:-]*)(?P<attrs>(?:\s+" + _ATTR + r")*)\s*/?>",
    re.IGNORECASE,
)
_ONE_ATTR = re.compile(r"""([^\s"'<>/=]+)(?:\s*=\s*(?:"([^"<]*)"|'([^'<]*)'|([^\s"'<>=`]+)))?""")
# Elements that hold a quoted message: <blockquote> (Odoo, mail_quoted_reply,
# Thunderbird, Apple Mail), Odoo's data-o-mail-quote marks, and the containers of
# Gmail, Thunderbird and Outlook (class or id).
_QUOTE_TOKENS = frozenset(("gmail_quote", "moz-cite-prefix", "divrplyfwdmsg"))
_VOID_ELEMENTS = frozenset((
    "area", "base", "br", "col", "embed", "hr", "img", "input", "link", "meta", "source",
    "track", "wbr"))
_IMG_ALT = re.compile(r"""<img\b[^<>]*?\balt\s*=\s*(?:"([^"<>]*)"|'([^'<>]*)')""", re.IGNORECASE)

# ----------------------------------------------------------------------
# Which links: secrets never reach link.tracker
# ----------------------------------------------------------------------
# A rewritten link is stored in link.tracker behind a code, and its destination is
# readable by its sender and the administrators. A link that carries a secret (a
# token in its path or query, a password) must therefore never be rewritten. Three
# nets, from the most precise to the most general: known token routes, secret
# parameter names, and any value that looks like a token.

# 1. Routes whose path carries a token or a key. Derived from a sweep of the
#    @http.route of the Symbifox, OCA and Odoo core modules, and of well-known
#    third-party share links (Nextcloud /s/ and /index.php/s/). A prefix excludes
#    the path when at least one segment follows it, on any host, with or without a
#    language prefix. A new module that serves a token in its path adds its prefix
#    here; the token detector below is the safety net for the others.
_TOKEN_ROUTE_PREFIXES = (
    # Symbifox and OCA modules
    "s",                        # bf_securetransfer (+ _sign), Nextcloud shares, survey sessions
    "index.php/s",              # Nextcloud shares
    "call", "index.php/call",   # Nextcloud Talk conversations (token of 8 characters)
    "sign",                     # bf_sign
    "rencontre",                # bf_meeting_landing
    "meeting/agenda",           # bf_meeting
    "appointment/b",            # bf_appointment bookings
    "appointment/poll",         # bf_appointment_poll
    "visite",                   # bf_appointment_visit
    "approbation",              # bf_approval
    "calendar/share",           # bf_calendar_share
    "calendar/meeting/recording",  # bf_calendar_privacy
    "celebration",              # bf_celebrations
    "d",                        # bf_document_request
    "pulse",                    # bf_employee_experience_pulse
    "flux/partage",             # bf_flux_partage
    "helpdesk/csat",            # bf_helpdesk satisfaction (acts on the visit)
    "helpdesk/courriels",       # bf_helpdesk
    "etat",                     # bf_hosting_status
    "bf_media_player",          # bf_media_player_jellyfin
    "nfc",                      # bf_nfc
    "bf/organigramme",          # bf_org_chart
    "photos/s", "photos/i", "photos/r",  # bf_photos
    "q",                        # bf_qr_manager
    "phish",                    # bf_security_awareness
    "progression",              # bf_stepbystep_clients, bf_stepbystep_survey
    "certificat", "certificate",  # bf_survey_certificate
    "bf_survey_live",           # bf_survey_live
    "attente",                  # bf_waiting_room
    "roue",                     # bf_wheel
    "privacy/consent",          # privacy_consent
    "privacy/breach",           # privacy_breach_notice
    # Odoo core
    "survey",                   # survey (start, begin, print, retry, upload...)
    "chat", "meet",             # mail invitations
    "rate",                     # rating (acts on the visit)
    "sms",                      # mass_mailing_sms
    "calendar/join_videocall",  # calendar
    "dashboard/share", "dashboard/data", "dashboard/download",  # spreadsheet_dashboard
    "web/hook",                 # base_automation webhooks
    "hr_attendance",            # hr_attendance kiosk
    "coupon",                   # website_sale_loyalty
    "pos_customer_display",     # point_of_sale
    "mail/track", "mail/tracking",  # tracking pixels
)
# Hosts whose every link is a share (the path is the key): Canva and WeTransfer
# short links.
_TOKEN_HOSTS = ("canva.link", "we.tl")
# A language prefix: /fr, /fr_CA, /es_419, /zh-Hant.
_LANG = r"(?:/[a-z]{2,3}(?:[_-][A-Za-z0-9]{2,4})?)?"
_TOKEN_ROUTE = re.compile(
    r"^" + _LANG + r"/(?:"
    + "|".join(re.escape(prefix) for prefix in _TOKEN_ROUTE_PREFIXES)
    + r")/[^/]",
    re.IGNORECASE,
)

# 2. Parameter names that carry a secret. The name is split into words (camelCase
#    and separators): access_token, accessToken, X-Amz-Signature, api_key...
_SECRET_WORDS = frozenset((
    "token", "jeton", "signature", "sig", "hash", "secret", "password", "passwd", "pwd",
    "pass", "passcode", "key", "cle", "clef", "auth", "otp", "code", "nonce", "session",
    "sid", "jwt", "login", "credential", "credentials", "bearer", "apikey",
))
# The same, glued: apikey, accesstoken, resettoken, authkey, ticket (CAS)...
_SECRET_SUFFIXES = ("token", "secret", "signature", "password", "passwd", "key", "hash")
_SECRET_NAMES = frozenset(("ticket", "serviceticket"))
# Short names are ambiguous (?t=12 is a time, ?a=1 a page): they exclude the link
# only when their value looks like a key, with a lower bar than other values.
_SHORT_SECRET_NAMES = frozenset(("t", "k", "a", "s", "p", "h"))

# 3. Values that look like a token, whatever their name or place (path segment,
#    query name or value, fragment). Thresholds, chosen so that ordinary links stay
#    rewritable (blog slugs with dashes, /guide/chapitre-x, short numeric ids,
#    /web#id=12&model=..., YouTube ids of 11 characters):
#    - a UUID anywhere;
#    - 16 hexadecimal characters or more (not only digits);
#    - a run of letters and digits of 12 characters or more that changes character
#      class (lower, upper, digit) at least 4 times: random keys do it about 9 times
#      in 15 characters, words and slugs almost never (Nextcloud share tokens are 15
#      characters, mixed case);
#    - a run of 32 letters and digits or more;
#    - a base64url value of 20 characters or more whose class changes make at least
#      45 % of its length (random: about 62 %; title-case slugs: about 30 %).
#    A run made of digits only is an id or a number, never a token.
_UUID = re.compile(r"[0-9a-f]{8}-?[0-9a-f]{4}-?[0-9a-f]{4}-?[0-9a-f]{4}-?[0-9a-f]{12}", re.IGNORECASE)
_HEX = re.compile(r"[0-9a-f]{16,}", re.IGNORECASE)
_ALNUM_RUN = re.compile(r"[A-Za-z0-9]+")
_BASE64URL = re.compile(r"[A-Za-z0-9_\-]{20,}")
_SHORT_KEY = re.compile(r"[A-Za-z0-9_\-]{8,}")
_EXTENSION = re.compile(r"\.[A-Za-z0-9]{1,5}$")
_CAMEL = re.compile(r"(?<=[a-z0-9])(?=[A-Z])")
_NAME_WORDS = re.compile(r"[^a-z0-9]+")

# Paths that act on the visit (unsubscribe, unfollow, sign up, reset a password) or
# that Odoo personalises per recipient.
_EXCLUDED_PATH = re.compile(
    r"(?:^|/)(?:web/reset_password|web/signup|web/login|mail/unfollow|mail/view|mail/mailing"
    r"|unsubscribe\w*|desabonn\w*|opt-?out)(?:/|$)",
    re.IGNORECASE,
)
# Already a short link (/r/<code>, with or without a language prefix).
_SHORT_LINK = re.compile(r"^" + _LANG + r"/r/", re.IGNORECASE)
MAX_LABEL_LENGTH = 40  # same as link_tracker
# Message types that are ours to rewrite. "email" (an incoming email relayed to a
# user who gets notifications by email) is never rewritten.
_OUR_MESSAGE_TYPES = frozenset((
    "comment", "notification", "user_notification", "auto_comment", "email_outgoing"))


def normalize_path(path):
    """The path as the server will route it, for the comparison with the prefixes.

    Browsers turn "\\" into "/" and drop tabs and line breaks; servers decode %xx
    (%2F included), merge "//", resolve "." and "..", and some cut ";params" off a
    segment. Decoded until stable (three rounds at most): a double encoding is
    compared as the server that decodes twice would see it.
    """
    path = re.sub(r"[\t\r\n]", "", path or "").replace("\\", "/")
    for _round in range(3):
        decoded = unquote(path)
        if decoded == path:
            break
        path = decoded
    segments = []
    for segment in path.split("/"):
        segment = segment.split(";", 1)[0]
        if segment in ("", "."):
            continue
        if segment == "..":
            if segments:
                segments.pop()
            continue
        segments.append(segment)
    return "/" + "/".join(segments)


def _class_of(char):
    return "d" if char.isdigit() else ("u" if char.isupper() else "l")


def _class_changes(text):
    return sum(1 for a, b in pairwise(text) if _class_of(a) != _class_of(b))


def looks_like_token(value):
    """True when ``value`` (a path segment, a query name or value) looks like a key."""
    value = _EXTENSION.sub("", unquote(value or ""))
    if len(value) < 12:
        return False
    if _UUID.search(value):
        return True
    for hex_run in _HEX.findall(value):
        if not hex_run.isdigit():
            return True
    for run in _ALNUM_RUN.findall(value):
        if run.isdigit():
            continue
        if len(run) >= 32 or (len(run) >= 12 and _class_changes(run) >= 4):
            return True
    if _BASE64URL.fullmatch(value):
        alnum = "".join(_ALNUM_RUN.findall(value))
        if alnum and _class_changes(alnum) >= 0.45 * len(alnum):
            return True
    return False


def _looks_like_short_key(value):
    """Lower bar, for short parameter names: 8 characters or more, two classes."""
    value = unquote(value or "")
    if not _SHORT_KEY.fullmatch(value) or value.isdigit():
        return False
    return len({_class_of(c) for c in value if c.isalnum()}) >= 2


def is_secret_param(name, value):
    """True when the query parameter ``name=value`` carries a secret."""
    if looks_like_token(name):  # ?<random id> (PrivateBin and the like)
        return True
    words = set(_NAME_WORDS.split(_CAMEL.sub("_", name or "").lower())) - {""}
    if words & _SECRET_WORDS:
        return True
    compact = "".join(_NAME_WORDS.split((name or "").lower()))
    if compact in _SECRET_NAMES or compact.endswith(_SECRET_SUFFIXES):
        return True
    if (name or "").lower() in _SHORT_SECRET_NAMES and _looks_like_short_key(value):
        return True
    return looks_like_token(value)


def _contains_whole_url(text, url):
    """True when ``url`` appears in ``text`` as a whole URL, not as the start of a longer one."""
    start = text.find(url)
    while start != -1:
        end = start + len(url)
        after = text[end:end + 2]
        if not after or not (after[0].isalnum() or after[0] in "/?#&=%~+-_@"
                             or (after[0] in ".,;:!" and after[1:2].isalnum())):
            return True
        start = text.find(url, start + 1)
    return False


class BfMailLinkRewrite(models.AbstractModel):
    _name = "bf.mail.link.rewrite"
    _description = "Rewrite of links in outgoing emails"

    # ------------------------------------------------------------------
    # Which links
    # ------------------------------------------------------------------

    @api.model
    def _is_rewritable(self, url):
        """True when ``url`` may become a tracked short link."""
        if not url:
            return False
        try:
            parts = urlsplit(url)
            parts.port  # noqa: B018 - raises ValueError on a malformed port
        except ValueError:
            return False
        if parts.scheme.lower() not in ("http", "https") or not parts.hostname:
            return False
        # user:password@host: a password in the address itself.
        if "@" in parts.netloc:
            return False
        host = parts.hostname.lower().rstrip(".")
        if any(host == token_host or host.endswith("." + token_host)
               for token_host in _TOKEN_HOSTS):
            return False
        path = normalize_path(parts.path)
        if _EXCLUDED_PATH.search(path) or _SHORT_LINK.match(path) or _TOKEN_ROUTE.match(path):
            return False
        if any(looks_like_token(segment) for segment in path.split("/")):
            return False
        # ";" separates parameters too for some servers (?x=1;access_token=...).
        for name, value in parse_qsl(parts.query.replace(";", "&"), keep_blank_values=True):
            if is_secret_param(name, value):
                return False
        # A secret can also hide in the fragment (#access_token=..., or a bare key
        # as with PrivateBin: #<key>).
        if parts.fragment:
            if "=" in parts.fragment:
                for name, value in parse_qsl(parts.fragment, keep_blank_values=True):
                    if is_secret_param(name, value):
                        return False
            if any(looks_like_token(piece) for piece in re.split(r"[/?&=;]", parts.fragment)):
                return False
        return True

    # ------------------------------------------------------------------
    # Whether to rewrite this email
    # ------------------------------------------------------------------

    @api.model
    def _project_of(self, message):
        model, res_id = message.model, message.res_id
        if not model or not res_id or model not in self.env:
            return self.env["project.project"]
        record = self.env[model].sudo().browse(res_id).exists()
        if not record:
            return self.env["project.project"]
        if model == "project.project":
            return record
        field = record._fields.get("project_id")
        if field and field.type == "many2one" and field.comodel_name == "project.project":
            return record.project_id
        return self.env["project.project"]

    @api.model
    def _should_rewrite(self, message, emails):
        """Most precise level wins: message > recipient > project > general setting."""
        if message.bf_link_rewrite in ("always", "never"):
            return message.bf_link_rewrite == "always"
        if emails:
            prefs = set(self.env["res.partner"].sudo().with_context(active_test=False).search(
                [("email_normalized", "in", list(emails))]).mapped("bf_link_rewrite"))
            if "never" in prefs:
                return False
            if "always" in prefs:
                return True
        project = self._project_of(message)
        if project and project.bf_link_rewrite in ("always", "never"):
            return project.bf_link_rewrite == "always"
        return tools.str2bool(
            self.env["ir.config_parameter"].sudo().get_param("bf_mail_link_rewrite.enabled", "False"))

    @api.model
    def _is_ours(self, message):
        """True for a message we write: never an incoming email nor a stranger's.

        Kept: comments and notifications written by an internal user, and those of
        the system (OdooBot, or no author, as for many templates). Refused: incoming
        emails relayed to users who get their notifications by email, and anything
        written by a portal user, a public user or a contact.
        """
        if message.message_type not in _OUR_MESSAGE_TYPES:
            return False
        author = message.author_id
        if not author:
            # No author: a template or a direct email from the system. A comment
            # without author may come from a visitor: refused.
            return message.message_type != "comment"
        if author == self.env.ref("base.partner_root", raise_if_not_found=False):
            return True
        return bool(author.with_context(active_test=False).user_ids.filtered(lambda u: not u.share))

    @api.model
    def _message_for(self, mail_id):
        """The mail.message of the mail.mail being sent, or an empty recordset.

        ``mail_id`` is the id of the mail.mail, handed over by an internal header
        (see mail.mail._prepare_outgoing_list): the Message-Id is not unique in
        mail_message (a real database has many shared Message-Id).
        """
        Message = self.env["mail.message"].sudo()
        try:
            mail_id = int(mail_id or 0)
        except (TypeError, ValueError):
            return Message
        mail = self.env["mail.mail"].sudo().browse(mail_id).exists() if mail_id else None
        if not mail:
            return Message
        # Mass mailings shorten their own links, with their own trace per recipient.
        if "mailing_id" in mail._fields and mail.mailing_id:
            return Message
        message = mail.mail_message_id
        if not message or not self._is_ours(message):
            return Message
        return message

    # ------------------------------------------------------------------
    # Rewrite
    # ------------------------------------------------------------------

    @api.model
    def _label_of(self, inner_html):
        text = html.unescape(_TAG.sub(" ", inner_html or ""))
        text = " ".join(text.split())
        if not text:
            alt = _IMG_ALT.search(inner_html or "")
            alt_text = alt and (alt.group(1) or alt.group(2) or "").strip()
            if alt_text:
                text = "[media] " + html.unescape(alt_text)
        return text[:MAX_LABEL_LENGTH]

    @api.model
    def _quoted_spans(self, source):
        """Sorted, disjoint (start, end) spans of the quoted parts of ``source``.

        One pass over the tags, a depth counter per tag name: a quoting element ends
        at the closing tag that brings its name back to the depth it opened at, so
        nested blockquotes and nested divs are handled. A quoting element never
        closed runs to the end of the body (a link after it is left alone).
        """
        depth = {}
        open_quotes = {}  # tag name -> [(depth at opening, start)]
        spans = []
        for match in _ANY_TAG.finditer(source):
            if match.group("comment") is not None:
                continue
            name = match.group("name").lower()
            if name in _VOID_ELEMENTS:
                continue
            if match.group("close"):
                level = depth.get(name, 0)
                if not level:
                    continue
                stack = open_quotes.get(name)
                while stack and stack[-1][0] >= level:
                    spans.append((stack.pop()[1], match.end()))
                depth[name] = level - 1
                continue
            depth[name] = depth.get(name, 0) + 1
            if self._is_quote(name, match.group("attrs")):
                open_quotes.setdefault(name, []).append((depth[name], match.start()))
        spans.extend((start, len(source)) for stack in open_quotes.values() for _lvl, start in stack)
        merged = []
        for start, end in sorted(spans):
            if merged and start <= merged[-1][1]:
                merged[-1] = (merged[-1][0], max(end, merged[-1][1]))
            else:
                merged.append((start, end))
        return merged

    @api.model
    def _is_quote(self, name, attrs):
        if name == "blockquote":
            return True
        for attr in _ONE_ATTR.finditer(attrs or ""):
            attr_name = attr.group(1).lower()
            # Not data-o-mail-quote-container: Odoo's sanitizer puts it on the parent of
            # a quote or a signature, often the whole body of our message.
            if attr_name in ("data-o-mail-quote", "data-o-mail-quote-node"):
                return True
            if attr_name in ("class", "id"):
                value = attr.group(2) or attr.group(3) or attr.group(4) or ""
                if _QUOTE_TOKENS.intersection(html.unescape(value).lower().split()):
                    return True
        return False

    @api.model
    def _incoming_urls(self, message, urls):
        """The ``urls`` that an incoming email of the same document already contains.

        Such a link was written by someone outside: quoted or pasted in our reply, it
        must not leave behind our own short link. Incoming: message type ``email``
        whose author is not an internal user. Whole URL only, in the href or the text
        (escaped or not).
        """
        if not urls or not message.model or not message.res_id:
            return set()
        self.env.cr.execute("""
            SELECT m.body FROM mail_message m
             WHERE m.model = %s AND m.res_id = %s AND m.message_type = 'email'
               AND m.body IS NOT NULL
               AND NOT EXISTS (SELECT 1 FROM res_users u
                                WHERE u.partner_id = m.author_id AND NOT u.share)
        """, (message.model, message.res_id))
        bodies = [row[0] for row in self.env.cr.fetchall()]
        found = set()
        for url in urls:
            variants = {url, html.escape(url, quote=False), html.escape(url, quote=True)}
            if any(_contains_whole_url(body, variant) for body in bodies for variant in variants):
                found.add(url)
        return found

    @api.model
    def _rewrite_outgoing(self, mail_id, email_to, body, body_alternative):
        """Return (body, body_alternative), rewritten when this email should be."""
        message = self._message_for(mail_id)
        if not message:
            return body, body_alternative
        emails = set(self.env.context.get("send_validated_to") or [])
        if not emails and email_to:
            emails = set(tools.email_normalize_all(",".join(
                email_to if isinstance(email_to, (list, tuple)) else [email_to])))
        if not self._should_rewrite(message, emails):
            return body, body_alternative
        return self._rewrite_body(message, body, body_alternative)

    @api.model
    def _rewrite_body(self, message, body, body_alternative):
        source = str(body)
        quoted = self._quoted_spans(source)
        quoted_starts = [start for start, _end in quoted]
        found = []  # (match, url, label)
        for match in _ANCHOR_HREF.finditer(source):
            if match.group("comment") is not None:
                continue
            # Inside a quoted message: someone else's link, left as written.
            index = bisect.bisect_right(quoted_starts, match.start()) - 1
            if index >= 0 and match.start() < quoted[index][1]:
                continue
            url = html.unescape(match.group("href")).strip()
            if not self._is_rewritable(url):
                continue
            end = _ANCHOR_END.search(source, match.end())
            label = self._label_of(source[match.end():end.start()] if end else "")
            found.append((match, url, label))
        if found:
            incoming = self._incoming_urls(message, {url for _m, url, _l in found})
            found = [item for item in found if item[1] not in incoming]
        if not found:
            return body, body_alternative

        trackers = self.env["link.tracker"]._bf_get_or_create_for_message(
            message, [(url, label) for _m, url, label in found])
        short_by_span = {}
        short_by_url = {}
        for (match, url, _label), tracker in zip(found, trackers, strict=True):
            short_by_span[match.span()] = tracker.short_url
            short_by_url.setdefault(url, tracker.short_url)

        def replace(match):
            short = short_by_span.get(match.span())
            if not short:
                return match.group(0)
            quote = match.group("q")
            return "".join((match.group("head"), quote, html.escape(short, quote=True),
                            quote, match.group("tail")))

        new_body = _ANCHOR_HREF.sub(replace, source)
        if isinstance(body, Markup):
            new_body = Markup(new_body)
        return new_body, self._rewrite_text(body_alternative, short_by_url)

    @api.model
    def _rewrite_text(self, text, short_by_url):
        """Same substitution in the plain text part, on whole URLs only."""
        if not text or not short_by_url:
            return text
        result = str(text)
        for url in sorted(short_by_url, key=len, reverse=True):
            pattern = re.compile(re.escape(url) + r"(?=$|[\s<>\"'\])])")
            result = pattern.sub(lambda _m, s=short_by_url[url]: s, result)
        return result
