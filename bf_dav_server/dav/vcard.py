# Part of bf_dav_server. See LICENSE file for full copyright and licensing details.
"""vCard 3.0/4.0 reading and vCard 3.0 writing, independent of the ORM.

Odoo holds one email, one phone, one mobile and one address per contact.
Everything else a client writes on a card (second email, other numbers,
birthday, notes, social profiles, X-* properties) is kept as raw lines and
handed back unchanged, so a phone that syncs a contact never strips it.
"""

import base64
import re
import unicodedata
from dataclasses import dataclass, field

from .ical import CRLF, fold, unfold

MAX_VCF_BYTES = 2 * 1024 * 1024

# Properties rebuilt from Odoo fields.
MAPPED = {"BEGIN", "END", "VERSION", "UID", "FN", "N", "ORG", "TITLE", "EMAIL", "TEL", "ADR",
          "URL", "CATEGORIES", "PHOTO", "REV", "PRODID", "X-ABSHOWAS", "KIND"}


class VcardError(ValueError):
    def __init__(self, message, condition="valid-address-data"):
        super().__init__(message)
        self.condition = condition


def esc(value):
    value = (value or "").replace("\\", "\\\\").replace(";", "\\;").replace(",", "\\,")
    return value.replace("\r\n", "\\n").replace("\n", "\\n")


def unesc(value):
    out, i = [], 0
    while i < len(value):
        ch = value[i]
        if ch == "\\" and i + 1 < len(value):
            nxt = value[i + 1]
            out.append("\n" if nxt in "nN" else nxt)
            i += 2
            continue
        out.append(ch)
        i += 1
    return "".join(out)


def split_unescaped(value, sep):
    parts, cur, i = [], [], 0
    while i < len(value):
        ch = value[i]
        if ch == "\\" and i + 1 < len(value):
            cur.append(value[i:i + 2])
            i += 2
            continue
        if ch == sep:
            parts.append("".join(cur))
            cur = []
        else:
            cur.append(ch)
        i += 1
    parts.append("".join(cur))
    return parts


@dataclass
class Card:
    uid: str = ""
    fn: str = ""
    n_family: str = ""
    n_given: str = ""
    org: str = None
    title: str = None
    emails: list = field(default_factory=list)      # (value, types)
    tels: list = field(default_factory=list)        # (value, types)
    adr: dict = None                                 # first address
    url: str = None
    categories: list = None
    photo: bytes = None
    photo_present: bool = False
    is_company: bool = False
    extra: list = field(default_factory=list)       # raw lines, unfolded
    version: str = "3.0"


def _split_line(line):
    in_quote = False
    for i, ch in enumerate(line):
        if ch == '"':
            in_quote = not in_quote
        elif ch == ":" and not in_quote:
            return line[:i], line[i + 1:]
    return line, ""


def _params(head):
    parts = head.split(";")
    name = parts[0]
    if "." in name:  # item1.EMAIL grouping
        name = name.split(".", 1)[1]
    params = {}
    for part in parts[1:]:
        if "=" in part:
            k, v = part.split("=", 1)
            params.setdefault(k.strip().upper(), []).extend(
                x.strip().strip('"').upper() for x in v.split(","))
        else:  # vCard 2.1 bare type
            params.setdefault("TYPE", []).append(part.strip().upper())
    return name.upper(), params


def parse_card(text):
    if isinstance(text, bytes):
        if len(text) > MAX_VCF_BYTES:
            raise VcardError("card too large", "max-resource-size")
        try:
            text = text.decode("utf-8")
        except UnicodeDecodeError as exc:
            raise VcardError("card is not UTF-8") from exc
    lines = [ln for ln in unfold(text).split("\n") if ln.strip()]
    if not lines or lines[0].strip().upper() != "BEGIN:VCARD" or lines[-1].strip().upper() != "END:VCARD":
        raise VcardError("not a single vCard")
    if sum(1 for ln in lines if ln.strip().upper() == "BEGIN:VCARD") != 1:
        raise VcardError("several vCards in one resource")
    card = Card()
    for line in lines[1:-1]:
        head, value = _split_line(line)
        name, params = _params(head)
        types = set(params.get("TYPE", []))
        if name == "VERSION":
            card.version = value.strip()
        elif name == "UID":
            card.uid = value.strip()
        elif name == "FN":
            card.fn = unesc(value).strip()
        elif name == "N":
            parts = [unesc(p) for p in split_unescaped(value, ";")] + ["", ""]
            card.n_family, card.n_given = parts[0].strip(), parts[1].strip()
        elif name == "ORG":
            card.org = unesc(split_unescaped(value, ";")[0]).strip()
        elif name == "TITLE":
            card.title = unesc(value).strip()
        elif name == "EMAIL":
            card.emails.append((value.strip().removeprefix("mailto:"), types, line))
        elif name == "TEL":
            card.tels.append((value.strip().removeprefix("tel:"), types, line))
        elif name == "ADR":
            if card.adr is None:
                parts = [unesc(p) for p in split_unescaped(value, ";")] + [""] * 7
                card.adr = {"street2": parts[1].strip(), "street": parts[2].strip(),
                            "city": parts[3].strip(), "state": parts[4].strip(),
                            "zip": parts[5].strip(), "country": parts[6].strip()}
            else:
                card.extra.append(line)
        elif name == "URL":
            if card.url is None:
                card.url = unesc(value).strip()
            else:
                card.extra.append(line)
        elif name == "CATEGORIES":
            card.categories = (card.categories or []) + [
                unesc(c).strip() for c in split_unescaped(value, ",") if unesc(c).strip()]
        elif name == "PHOTO":
            card.photo_present = True
            card.photo = _photo_bytes(value, params)
        elif name == "X-ABSHOWAS":
            card.is_company = value.strip().upper() == "COMPANY"
        elif name == "KIND":
            card.is_company = value.strip().lower() == "org"
        elif name in ("REV", "PRODID", "BEGIN", "END"):
            continue
        else:
            card.extra.append(line)
    if not card.uid:
        raise VcardError("card without UID")
    if not (card.fn or card.n_family or card.n_given or card.org):
        raise VcardError("card without a name")
    return card


def _photo_bytes(value, params):
    value = value.strip()
    if value.startswith("data:"):
        m = re.match(r"^data:[^;,]*(;base64)?,(.*)$", value, re.S)
        if not m or not m.group(1):
            return None
        value = m.group(2)
    elif "B" not in params.get("ENCODING", []) and "BASE64" not in params.get("ENCODING", []):
        return None  # a URL: not fetched
    try:
        return base64.b64decode(value, validate=False)
    except (ValueError, TypeError):
        return None


@dataclass
class Summary:
    """What a card shows on a screen: see ``summary``."""
    name: str = ""
    org: str = ""
    title: str = ""
    tels: list = field(default_factory=list)        # (value, types)
    emails: list = field(default_factory=list)      # (value, types)
    addresses: list = field(default_factory=list)   # each one as lines of text
    urls: list = field(default_factory=list)
    birthday: str = ""
    note: str = ""


# No card a person keeps holds more numbers, addresses or links than this: beyond
# it, a card is a file built to weigh on whoever lists or opens it.
SUMMARY_MAX_ENTRIES = 50


def digits(text):
    """The digits of ``text`` as ASCII, whatever the script they are written in."""
    out = []
    for char in text or "":
        if "0" <= char <= "9":
            out.append(char)
        elif char.isdigit():
            try:
                out.append(str(unicodedata.digit(char)))
            except ValueError:
                pass
    return "".join(out)


def name_key(value):
    """A name as people compare two of them: without case, accents or spacing."""
    text = unicodedata.normalize("NFKD", value or "")
    return " ".join("".join(char for char in text if not unicodedata.combining(char)).casefold().split())


def phone_main(value):
    """A number as it is written, without what follows the number: the
    parameters of a ``tel:`` address (``;ext=22``), a pause (``,22``), a
    ``#22``, or words (``poste 22``, ``x22``)."""
    return re.split(r"[;,#]|[^\W\d_]", value or "", maxsplit=1)[0]


def phone_digits(value):
    """The digits of a number as a card writes it, without its extension.

    A number written in letters (1-800-FLOWERS) keeps all its digits."""
    main = digits(phone_main(value))
    return main if len(main) >= 7 else digits((value or "").split(";", 1)[0])


def web_url(value):
    """``value`` when it is an address of the web, else "".

    A card says what it wants in ``URL`` (``javascript:``, ``file:``): a screen
    links to the web only. An address without a scheme is one (``example.com``,
    ``example.com:8080/page``)."""
    value = (value or "").strip()
    if re.search(r"[\x00-\x20\x7f]", value):
        # A browser drops tabs and line breaks inside an address: "java<tab>script:" is one.
        return ""
    scheme = re.match(r"^([A-Za-z][A-Za-z0-9+.\-]*):", value)
    if scheme:
        name = scheme.group(1).lower()
        # "example.com:8080/page" is a host and its port, which no scheme name looks like.
        port = "." in name and re.match(r"\d+(?:[/?#]|$)", value[scheme.end():])
        if name not in ("http", "https") and not port:
            return ""
    return value


def summary(text):
    """The readable content of a stored card, for a screen and for search.

    Unlike ``parse_card`` it never raises: a card that reached the store is
    shown with whatever can be read from it, and a card that cannot be read at
    all gives an empty summary. Every number, email and address is kept (up
    to ``SUMMARY_MAX_ENTRIES`` of each), where ``parse_card`` keeps what fits an
    Odoo contact."""
    out = Summary()
    if isinstance(text, bytes):
        text = text.decode("utf-8", "replace")
    family = given = ""
    for line in unfold(text or "").split("\n"):
        if not line.strip():
            continue
        head, value = _split_line(line)
        name, params = _params(head)
        types = set(params.get("TYPE", []))
        if name == "FN":
            out.name = out.name or unesc(value).strip()
        elif name == "N":
            parts = [unesc(p) for p in split_unescaped(value, ";")] + ["", ""]
            family, given = parts[0].strip(), parts[1].strip()
        elif name == "ORG":
            out.org = out.org or unesc(split_unescaped(value, ";")[0]).strip()
        elif name == "TITLE":
            out.title = out.title or unesc(value).strip()
        elif name == "TEL":
            number = re.sub(r"^tel:", "", value.strip(), flags=re.I)
            if number and len(out.tels) < SUMMARY_MAX_ENTRIES:
                out.tels.append((number, types))
        elif name == "EMAIL":
            address = re.sub(r"^mailto:", "", value.strip(), flags=re.I)
            if address and len(out.emails) < SUMMARY_MAX_ENTRIES:
                out.emails.append((address, types))
        elif name == "ADR":
            parts = [unesc(p).strip() for p in split_unescaped(value, ";")] + [""] * 7
            lines = [parts[2], parts[1], " ".join(p for p in (parts[3], parts[4], parts[5]) if p), parts[6]]
            lines = [ln for ln in lines if ln]
            if lines and len(out.addresses) < SUMMARY_MAX_ENTRIES:
                out.addresses.append("\n".join(lines))
        elif name == "URL":
            if unesc(value).strip() and len(out.urls) < SUMMARY_MAX_ENTRIES:
                out.urls.append(unesc(value).strip())
        elif name == "BDAY":
            out.birthday = out.birthday or value.strip()
        elif name == "NOTE":
            out.note = out.note or unesc(value).strip()
    if not out.name:
        out.name = " ".join(p for p in (given, family) if p) or out.org
    return out


def display_name(card):
    if card.fn:
        return card.fn
    name = " ".join(p for p in (card.n_given, card.n_family) if p)
    return name or card.org or ""


def build_card(data, extra=()):
    """``data``: dict with uid, name, is_company, org, title, email, phone,
    mobile, adr (dict), url, categories, photo (base64 str), rev (datetime)."""
    lines = ["BEGIN:VCARD", "VERSION:3.0", "PRODID:-//Symbifox//bf_dav_server//EN",
             "UID:%s" % data["uid"]]
    name = data.get("name") or ""
    lines.append("FN:%s" % esc(name))
    if data.get("is_company"):
        lines.append("N:;;;;")
        lines.append("ORG:%s" % esc(name))
        lines.append("X-ABShowAs:COMPANY")
    else:
        given, _sep, family = name.rpartition(" ")
        if not given:
            given, family = family, ""
        lines.append("N:%s;%s;;;" % (esc(family), esc(given)))
        if data.get("org"):
            lines.append("ORG:%s" % esc(data["org"]))
    if data.get("title"):
        lines.append("TITLE:%s" % esc(data["title"]))
    if data.get("email"):
        lines.append("EMAIL;TYPE=INTERNET,WORK:%s" % data["email"])
    if data.get("phone"):
        lines.append("TEL;TYPE=WORK,VOICE:%s" % data["phone"])
    if data.get("mobile"):
        lines.append("TEL;TYPE=CELL:%s" % data["mobile"])
    adr = data.get("adr") or {}
    if any(adr.values()):
        lines.append("ADR;TYPE=WORK:;%s;%s;%s;%s;%s;%s" % tuple(
            esc(adr.get(k) or "") for k in ("street2", "street", "city", "state", "zip", "country")))
    if data.get("url"):
        lines.append("URL:%s" % data["url"])
    if data.get("categories"):
        lines.append("CATEGORIES:%s" % ",".join(esc(c) for c in data["categories"]))
    if data.get("photo"):
        kind = "PNG" if data["photo"].startswith("iVBOR") else "JPEG"
        lines.append("PHOTO;ENCODING=b;TYPE=%s:%s" % (kind, data["photo"]))
    if data.get("rev"):
        lines.append("REV:%s" % data["rev"].strftime("%Y%m%dT%H%M%SZ"))
    lines += list(extra)
    lines.append("END:VCARD")
    return CRLF.join(fold(ln) for ln in lines) + CRLF


_BEGIN = re.compile(r"^BEGIN:VCARD[ \t]*$", re.I)
_END = re.compile(r"^END:VCARD[ \t]*$", re.I)


def split_cards(text):
    """The vCards of an export (.vcf holding many cards), each as written.

    Lines are cut on the raw text, before unfolding, so a card is stored
    exactly as the export had it (line ending normalised to CRLF, as a CardDAV
    client sends it). Text outside BEGIN/END is dropped.
    """
    cards, current = [], None
    for line in text.replace("\r\n", "\n").replace("\r", "\n").split("\n"):
        if current is None:
            if _BEGIN.match(line):
                current = [line]
            continue
        current.append(line)
        if _END.match(line):
            cards.append(CRLF.join(current) + CRLF)
            current = None
    return cards


def with_uid(card_text, uid):
    """The card with a UID line added (a card exported without one cannot be
    addressed by CardDAV): after VERSION when it comes right after BEGIN, as
    vCard 4.0 requires, else right after BEGIN."""
    lines = card_text.split(CRLF)
    at = 2 if len(lines) > 1 and lines[1].strip().upper().startswith("VERSION:") else 1
    lines.insert(at, "UID:%s" % uid)
    return CRLF.join(lines)
