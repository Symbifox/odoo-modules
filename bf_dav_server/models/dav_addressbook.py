# Part of bf_dav_server. See LICENSE file for full copyright and licensing details.
import hashlib
import logging
import re

from markupsafe import Markup, escape

from odoo import SUPERUSER_ID, _, api, fields, models, tools
from odoo.exceptions import AccessError, UserError, ValidationError
from odoo.osv import expression

from ..dav import vcard as V
from .calendar_event import href_for_uid, new_uid
from .dav_calendar import SLUG_RE, slugify

# res.partner fields shown in the company address book. A change to any of them
# changes the card, so the sync token moves.
CARD_FIELDS = {"name", "email", "phone", "mobile", "function", "parent_id", "is_company",
               "street", "street2", "city", "zip", "state_id", "country_id", "website",
               "category_id", "image_128", "image_1920", "active", "company_name", "bf_dav_uid", "bf_dav_href",
               "type"}

# Columns of a personal card copied out of its vCard: never written on their own.
CARD_COLUMNS = ("org", "phones", "emails", "phone_keys")
# The last ten digits of a contact's number, without its extension: as ``vcard.phone_digits``
# reads a card's ("839 555-0199 poste 22" is 8395550199).
PARTNER_NUMBER_SQL = ("right(regexp_replace(regexp_replace(coalesce({column}, ''), '[[:alpha:];,].*$', ''), "
                      "'[^0-9]', '', 'g'), 10)")
# Writing one of these changes what a card names elsewhere in Odoo.
CARD_NAMING_FIELDS = {"vcard", "name", "book_id"}
# A search by number needs that many digits: fewer would match every card.
PHONE_SEARCH_MIN_DIGITS = 3
# A number worth a card of its own (a short code has fewer digits).
PHONE_CARD_MIN_DIGITS = 7
# An address and nothing else: "a@b?bcc=..." would hand parameters to the mail program.
EMAIL_LINK_RE = re.compile(r"^[A-Za-z0-9._+\-]+@[A-Za-z0-9](?:[A-Za-z0-9.\-]*[A-Za-z0-9])?$")

_logger = logging.getLogger(__name__)


class BfDavAddressbook(models.Model):
    """A CardDAV address book.

    ``company``: the Odoo contacts of the company, shared by internal users,
    read and written as res.partner (sensitive fields left out).
    ``personal``: a user's private book, cards kept as written by the client,
    outside the CRM. A user may keep several, each served as its own
    collection, so a device syncs the ones it ticks.
    """

    _name = "bf.dav.addressbook"
    _description = "CardDAV address book"
    _order = "kind, owner_id, id"

    name = fields.Char(required=True)
    kind = fields.Selection([("company", "Company contacts"), ("personal", "Personal")],
                            required=True, default="personal")
    owner_id = fields.Many2one("res.users", ondelete="cascade", index=True,
                               domain=[("share", "=", False)])
    slug = fields.Char("Short address", required=True, copy=False)
    exclude_tag_ids = fields.Many2many(
        "res.partner.category", string="Excluded tags",
        help="Company book: contacts carrying one of these tags are not served.")
    active = fields.Boolean(default=True)
    card_ids = fields.One2many("bf.dav.card", "book_id")
    share_ids = fields.One2many("bf.dav.addressbook.share", "book_id", string="Shared with",
                                context={"active_test": False})
    is_mine = fields.Boolean(compute="_compute_is_mine")
    card_count = fields.Integer(compute="_compute_card_count")
    birth_token = fields.Integer(
        readonly=True, copy=False,
        help="Journal position when the book was created: an older sync token was given for another "
             "book that lived at the same address, and is refused.")
    dav_url = fields.Char("Address for apps", compute="_compute_dav_url",
                          help="The address of this book alone, for an app that adds books one by one.")

    _sql_constraints = [
        ("owner_slug_uniq", "unique (owner_id, slug)", "Each address book address must be unique."),
    ]

    @api.constrains("slug", "kind", "owner_id")
    def _check_slug(self):
        for book in self:
            if not SLUG_RE.match(book.slug or ""):
                raise ValidationError(_("Invalid address book address: %s", book.slug))
            if book.kind == "personal" and not book.owner_id:
                raise ValidationError(_("A personal address book needs an owner."))
            if book.kind == "personal" and (book.slug.startswith("s-") or book.slug in self._reserved_slugs()):
                # The company book and the books shared with you (s-<id>) live
                # in the same folder: one name, one book.
                raise ValidationError(_("This address is reserved: %s", book.slug))
            if book.kind == "company" and self.search_count([("kind", "=", "company"), ("id", "!=", book.id)]):
                raise ValidationError(_("There is only one company address book."))

    @api.depends("name", "owner_id", "kind")
    @api.depends_context("uid")
    def _compute_display_name(self):
        # Odoo quotes display names in its access errors (debug mode): a book
        # someone may not open is never named to them.
        for book in self:
            book.display_name = book.name if book._bf_dav_visible_to(self.env.user) else \
                _("Address book #%s", book.id)

    def _bf_dav_visible_to(self, user):
        self.ensure_one()
        if self.kind == "company" or self.owner_id == user or user.has_group("base.group_system"):
            return True
        return bool(self.env["bf.dav.addressbook.share"].sudo().search_count([
            ("book_id", "=", self.id), ("grantee_id", "=", user.id), ("active", "=", True)]))

    def _compute_card_count(self):
        Card = self.env["bf.dav.card"].sudo()
        for book in self:
            if book.kind == "company":
                book.card_count = self.env["res.partner"].search_count(book._company_domain())
            else:
                book.card_count = Card.search_count([("book_id", "=", book.id)]) if book.id else 0

    @api.depends_context("uid")
    @api.depends("owner_id", "kind")
    def _compute_is_mine(self):
        for book in self:
            book.is_mine = book.kind == "personal" and book.owner_id == self.env.user

    @api.depends("slug", "kind", "owner_id")
    @api.depends_context("uid")
    def _compute_dav_url(self):
        # The address apps can reach without a redirect (not web.base.url).
        base = self.env["bf.dav.password.wizard"]._bf_dav_public_url()
        me = self.env.user
        for book in self:
            if book.kind == "personal" and book.owner_id and book.owner_id != me and book.id \
                    and book.id in {b.id for b, _lvl in self._bf_dav_shared_for(me)}:
                # A book shared with me lives in MY home, under s-<id>.
                book.dav_url = "%s/dav/addressbooks/%d/s-%d/" % (base, me.id, book.id)
                continue
            owner = book.owner_id if book.kind == "personal" else me
            book.dav_url = ("%s/dav/addressbooks/%d/%s/" % (base, owner.id, book.slug)
                            if owner and book.slug else False)

    @api.model
    def _reserved_slugs(self):
        company = self.sudo().with_context(active_test=False).search([("kind", "=", "company")]).mapped("slug")
        return set(company) | {"company"}

    @api.model
    def _free_slug(self, owner, base, also_taken=()):
        """A slug for a new book of ``owner``, unused by any of their books,
        archived ones included (and by ``also_taken``: books of the same batch)."""
        base = slugify(base or "contacts")
        if base.startswith("s-") or base in self._reserved_slugs():
            base = "%s-1" % base[:60]
        taken = set(self.sudo().with_context(active_test=False).search(
            [("owner_id", "=", owner.id)]).mapped("slug")) | set(also_taken)
        slug, n = base, 1
        while slug in taken:
            n += 1
            slug = "%s-%d" % (base[:60], n)
        return slug

    @api.model_create_multi
    def create(self, vals_list):
        batch = {}
        for vals in vals_list:
            vals.setdefault("kind", "personal")
            if vals["kind"] == "personal" and not vals.get("owner_id"):
                vals["owner_id"] = self.env.user.id
            vals.pop("birth_token", None)
            if not vals.get("slug"):
                owner = self.env["res.users"].browse(vals.get("owner_id"))
                vals["slug"] = (self._free_slug(owner, vals.get("name"), batch.get(owner.id, ())) if owner
                                else slugify(vals.get("name") or "contacts"))
            batch.setdefault(vals.get("owner_id"), set()).add(vals["slug"])
        books = super().create(vals_list)
        Change = self.env["bf.dav.change"]
        for book in books:
            Change._record([book._bf_dav_key()], "", "")
            book.sudo().with_context(bf_dav_birth=True).write({"birth_token": Change._token(book._bf_dav_key())})
        return books

    def write(self, vals):
        if "birth_token" in vals and not (self.env.su and self.env.context.get("bf_dav_birth")):
            vals = {k: v for k, v in vals.items() if k != "birth_token"}
        if {"kind", "owner_id"} & set(vals) and not self.env.su \
                and not self.env.user.has_group("base.group_system"):
            # A user names, archives and fills their books; turning one into
            # the company book or handing it to someone else is an admin's call.
            raise AccessError(_("Only an administrator changes the kind or the owner of an address book."))
        # Archived, restored or handed over: what its cards name elsewhere changes with it.
        scope = self._bf_dav_cards_scope() if {"active", "owner_id"} & set(vals) else None
        res = super().write(vals)
        if scope:
            self.env["bf.dav.card"]._bf_dav_notify_cards_changed(
                scope[0], scope[1] | set(self.sudo().owner_id.ids), scope[2])
        if vals.get("owner_id"):
            # The new owner has the book: a share they held on it is gone.
            self.env["bf.dav.addressbook.share"].sudo().with_context(active_test=False).search(
                [("book_id", "in", self.ids), ("grantee_id", "=", vals["owner_id"])]).unlink()
        for book in self:
            self.env["bf.dav.change"]._record([book._bf_dav_key()], "", "")
        return res

    def unlink(self):
        # The cards of a deleted book go with it in the database, without their
        # own ``unlink``: what they named is told here.
        scope = self._bf_dav_cards_scope()
        res = super().unlink()
        self.env["bf.dav.card"]._bf_dav_notify_cards_changed(*scope)
        return res

    def _bf_dav_cards_scope(self):
        """(book ids, owner ids, phone keys) of every card of these personal
        books, for ``bf.dav.card._bf_dav_cards_changed``."""
        books = self.sudo().filtered(lambda b: b.kind == "personal")
        keys = set()
        if books:
            self.env["bf.dav.card"].flush_model(["book_id", "phone_keys"])
            self.env.cr.execute("SELECT phone_keys FROM bf_dav_card WHERE book_id = ANY(%s) "
                                "AND phone_keys IS NOT NULL", [books.ids])
            for (value,) in self.env.cr.fetchall():
                keys.update(value.split())
        return set(books.ids), set(books.owner_id.ids), keys

    def _bf_dav_key(self):
        self.ensure_one()
        return "ab:company" if self.kind == "company" else "ab:%d" % self.id

    def _company_domain(self):
        self.ensure_one()
        domain = [("active", "=", True), ("type", "in", ("contact", False)),
                  ("bf_dav_uid", "!=", False)]
        if self.exclude_tag_ids:
            domain.append(("category_id", "not in", self.exclude_tag_ids.ids))
        # The partners of portal and public accounts are not contacts.
        domain.append(("user_ids", "not any", [("share", "=", True)]))
        return domain

    @api.model
    def _bf_dav_books_for(self, user):
        books = self.sudo().search([("kind", "=", "company")], limit=1)
        personal = self.sudo().search([("kind", "=", "personal"), ("owner_id", "=", user.id)])
        # The private book is given once. A user who archived theirs does not
        # get a new one behind their back (its slug is still taken).
        if not personal and not self.sudo().with_context(active_test=False).search_count(
                [("kind", "=", "personal"), ("owner_id", "=", user.id)]):
            personal = self.sudo().create({
                "name": self.with_context(lang=user.lang or "en_US").env._("Personal contacts"),
                "kind": "personal", "owner_id": user.id, "slug": "personal",
            })
        return books | personal

    @api.model
    def _bf_dav_shared_for(self, user):
        """(book, level) of the active books shared with ``user``: level is
        ``edit`` (read and write) or ``details`` (read only)."""
        shares = self.env["bf.dav.addressbook.share"].sudo().search([
            ("grantee_id", "=", user.id), ("active", "=", True),
            ("book_id.active", "=", True), ("book_id.kind", "=", "personal"),
            ("book_id.owner_id.active", "=", True), ("book_id.owner_id.share", "=", False)])
        return [(s.book_id, "edit" if s.level == "edit" else "details") for s in shares]

    def action_bf_dav_cards(self):
        self.ensure_one()
        mine = self.owner_id == self.env.user or any(book == self for book, _l in self._bf_dav_shared_for(self.env.user))
        return {
            "type": "ir.actions.act_window",
            "name": self.name,
            # An administrator lists every book and reads the cards of theirs only: say so,
            # rather than show a book that counts cards as an empty one.
            "help": False if mine or self.kind != "personal" else Markup("<p>%s</p>") % _(
                "This address book is not shared with you: its cards are not shown."),
            "res_model": "bf.dav.card",
            "view_mode": "list,kanban,form",
            "views": [(self.env.ref("bf_dav_server.view_bf_dav_card_list").id, "list"),
                      (self.env.ref("bf_dav_server.view_bf_dav_card_kanban").id, "kanban"),
                      (self.env.ref("bf_dav_server.view_bf_dav_card_form").id, "form")],
            "search_view_id": [self.env.ref("bf_dav_server.view_bf_dav_card_search").id, "search"],
            "domain": [("book_id", "=", self.id)],
            "context": {"create": False},
        }

    def _bf_dav_can_edit(self, user):
        """Whether ``user`` writes in this personal book: its owner, or a
        colleague it is shared with for reading and writing."""
        self.ensure_one()
        if self.kind != "personal":
            return False
        if self.owner_id == user:
            return True
        return any(book == self and level == "edit" for book, level in self._bf_dav_shared_for(user))

    def _bf_dav_add_simple_card(self, name, phone):
        """A new card holding a name and a number, born in Odoo.

        For a gesture made elsewhere in Odoo (naming the sender of a text
        message). Nothing is kept from a device here, so there is nothing to
        preserve: the vCard is written whole. Refused to anyone who could not
        write the same card from their phone."""
        self.ensure_one()
        if self.kind != "personal" or not self.active:
            raise UserError(_("A card is added to an active personal address book only."))
        # Whoever asks is judged, not the mode they ask in: a caller gone to
        # superuser mode for another reason still writes only where its user may.
        if self.env.uid != SUPERUSER_ID and not self._bf_dav_can_edit(self.env.user):
            raise AccessError(_("You cannot write in this address book."))
        name = " ".join(re.sub(r"[\x00-\x1f\x7f]", " ", name or "").split())
        # Only what a number is made of, up to its extension (which is not
        # dialled, and would hide the number from the check below): the value
        # goes into the card as is.
        phone = " ".join(re.sub(r"[^0-9+().\- ]", "", V.phone_main(phone or "")).split())
        digits = V.phone_digits(phone)
        if not name or len(digits) < PHONE_CARD_MIN_DIGITS:
            raise UserError(_("A card needs a name and a phone number."))
        Card = self.env["bf.dav.card"].sudo()
        if Card.search_count([("book_id", "=", self.id), ("phone_keys", "like", digits[-10:] + " ")]):
            raise UserError(_("This number is already in this address book."))
        uid = new_uid()
        card = Card.create({
            "book_id": self.id, "uid": uid, "name": name,
            "vcard": V.build_card({"uid": uid, "name": name, "mobile": phone}),
        })
        # Handed back under the caller's own rights, not the ones used to write it.
        return self.env["bf.dav.card"].browse(card.id)

    def action_bf_dav_import(self):
        self.ensure_one()
        return {
            "type": "ir.actions.act_window",
            "name": _("Import contacts"),
            "res_model": "bf.dav.card.import",
            "view_mode": "form",
            "target": "new",
            "context": {"default_book_id": self.id},
        }


class BfDavCard(models.Model):
    """A card of a personal address book, kept as the client wrote it."""

    _name = "bf.dav.card"
    _description = "CardDAV card"
    _order = "id"
    # Never the contact's name (nor the address an app chose, which may carry
    # it): Odoo quotes display names in its access errors (debug mode).
    _rec_name = "href"

    book_id = fields.Many2one("bf.dav.addressbook", required=True, ondelete="cascade", index=True)
    uid = fields.Char(required=True, index=True)
    href = fields.Char(required=True, index=True)
    name = fields.Char(help="Formatted name, for display in Odoo only.")
    # Never loaded with the rest: a card may weigh hundreds of kilobytes (picture).
    vcard = fields.Text(required=True, prefetch=False)
    etag = fields.Char(compute="_compute_etag", store=True)
    # What the card says, copied out of the vCard each time it is written, so
    # that the screen lists and searches cards without opening their text.
    org = fields.Char("Organization", readonly=True)
    phones = fields.Char(readonly=True)
    emails = fields.Char(readonly=True)
    phone_keys = fields.Char(readonly=True, help="The digits of each number, between spaces: what a search reads.")
    phone_search = fields.Char("Phone number", compute="_compute_phone_search", search="_search_phone_search")
    is_mine = fields.Boolean(related="book_id.is_mine")
    # Read from the vCard when a card is opened.
    title = fields.Char("Job title", compute="_compute_details")
    phones_html = fields.Html("Phone numbers", compute="_compute_details", sanitize=False)
    emails_html = fields.Html("Email addresses", compute="_compute_details", sanitize=False)
    address = fields.Text(compute="_compute_details")
    website = fields.Char(compute="_compute_details")
    birthday = fields.Char(compute="_compute_details")
    note = fields.Text(compute="_compute_details")

    _sql_constraints = [
        ("book_href_uniq", "unique (book_id, href)", "A card address is unique in its book."),
        ("book_uid_uniq", "unique (book_id, uid)", "A card UID is unique in its book."),
    ]

    @api.depends("href")
    def _compute_display_name(self):
        for card in self:
            card.display_name = _("Card #%s", card.id)

    @api.depends("vcard")
    def _compute_etag(self):
        for card in self:
            card.etag = '"%s"' % hashlib.sha1((card.vcard or "").encode("utf-8")).hexdigest()

    # ------------------------------------------------------------------
    # Columns copied out of the vCard
    # ------------------------------------------------------------------

    @api.model
    def _bf_dav_columns(self, vcard_text):
        """The columns a vCard gives. Whatever the card holds, this never
        raises: a card a phone sends is stored even if nothing can be read."""
        try:
            card = V.summary(vcard_text)
        except Exception:  # noqa: BLE001 - neither the card nor its content goes to the log
            _logger.warning("bf_dav_server: a card could not be summarised (%s characters)", len(vcard_text or ""))
            card = V.Summary()
        # A dict: in the order of the card, each number once, whatever their count.
        keys = dict.fromkeys(digits for digits in (V.phone_digits(number) for number, _types in card.tels) if digits)
        return {
            "org": card.org or False,
            "phones": " ; ".join(number for number, _types in card.tels) or False,
            "emails": " ; ".join(address for address, _types in card.emails) or False,
            "phone_keys": " %s " % " ".join(keys) if keys else False,
        }

    @api.model
    def _bf_dav_backfill_columns(self):
        """Fills the columns of the cards stored before they existed.

        In plain SQL: the cards did not change, so neither their date of last
        change nor the sync token of their book may move. Returns the number
        of cards filled."""
        self.flush_model()
        cr = self.env.cr
        cr.execute("SELECT id FROM bf_dav_card WHERE phone_keys IS NULL AND phones IS NULL "
                   "AND emails IS NULL AND org IS NULL ORDER BY id")
        ids = [row[0] for row in cr.fetchall()]
        done = 0
        for start in range(0, len(ids), 200):
            cr.execute("SELECT id, vcard FROM bf_dav_card WHERE id = ANY(%s)", [ids[start:start + 200]])
            for card_id, text in cr.fetchall():
                cols = self._bf_dav_columns(text)
                if not any(cols.values()):
                    continue
                # ``log_exceptions=False``: a query that fails is logged with its
                # values, and these are what the card says.
                cr.execute("UPDATE bf_dav_card SET org = %s, phones = %s, emails = %s, phone_keys = %s "
                           "WHERE id = %s",
                           [cols["org"] or None, cols["phones"] or None, cols["emails"] or None,
                            cols["phone_keys"] or None, card_id], log_exceptions=False)
                done += 1
        self.invalidate_model(list(CARD_COLUMNS))
        return done

    def _compute_phone_search(self):
        for card in self:
            card.phone_search = card.phones

    @api.model
    def _search_phone_search(self, operator, value):
        """A number is found whatever the way it is typed or stored: only its
        digits are compared, without the extension.

        What is typed is a number up to its first letter: "(514) 555-0102
        poste 22" is, as the list shows it; "bureau 555" and an email address
        that holds digits are not, and find no card by them."""
        negative = operator in expression.NEGATIVE_TERM_OPERATORS
        if operator not in ("ilike", "like", "=", "=ilike", "=like", "not ilike", "not like", "!="):
            return expression.FALSE_DOMAIN
        if not value and operator in ("=", "!="):
            # "Is not set" and "is set", as a filter writes them.
            return [("phone_keys", operator, False)]
        digits = V.digits(V.phone_main(value)) if isinstance(value, str) else ""
        if len(digits) < PHONE_SEARCH_MIN_DIGITS:
            return expression.TRUE_DOMAIN if negative else expression.FALSE_DOMAIN
        found = [("phone_keys", "like", digits)]
        if len(digits) > 10:
            # Typed with a country code the card may not carry: its last ten digits count too.
            found = ["|", ("phone_keys", "like", digits), ("phone_keys", "like", digits[-10:])]
        if negative:
            # Odoo's negation of "like" keeps the cards without a number: they do not hold this one.
            return ["!"] + found
        return found

    # ------------------------------------------------------------------
    # The card, opened
    # ------------------------------------------------------------------

    @api.model
    def _bf_dav_type_label(self, types):
        """The kind of a number or of an address, in the user's language."""
        if types & {"CELL", "IPHONE"}:
            return _("Mobile")
        if "FAX" in types:
            return _("Fax")
        if "WORK" in types:
            return _("Work")
        if "HOME" in types:
            return _("Home")
        if "MAIN" in types:
            return _("Main")
        if "PAGER" in types:
            return _("Pager")
        return ""

    def _bf_dav_lines_html(self, entries):
        """``entries``: (label, text, link or False). Everything is escaped:
        a card is written by whoever filled the phone it comes from."""
        lines = []
        for label, text, link in entries:
            shown = Markup('<a href="%s">%s</a>') % (link, text) if link else escape(text)
            lines.append(Markup("%s<span class=\"text-muted ms-2\">%s</span>") % (shown, label) if label else shown)
        return Markup("<br/>").join(lines) if lines else False

    @api.depends("vcard")
    def _compute_details(self):
        for card in self:
            try:
                s = V.summary(card.vcard)
            except Exception:  # noqa: BLE001 - an unreadable card opens empty
                s = V.Summary()
            phones = []
            for number, types in s.tels:
                digits = V.phone_digits(number)
                dial = ("+" if number.lstrip().startswith("+") else "") + digits
                phones.append((self._bf_dav_type_label(types), number,
                               "tel:%s" % dial if len(digits) >= PHONE_SEARCH_MIN_DIGITS else False))
            emails = [(self._bf_dav_type_label(types), address,
                       "mailto:%s" % address if EMAIL_LINK_RE.match(address) else False)
                      for address, types in s.emails]
            card.title = s.title or False
            card.phones_html = self._bf_dav_lines_html(phones)
            card.emails_html = self._bf_dav_lines_html(emails)
            card.address = "\n\n".join(s.addresses) or False
            card.website = next((url for url in s.urls if V.web_url(url)), False)
            card.birthday = s.birthday or False
            card.note = s.note or False

    # ------------------------------------------------------------------
    # To the company contacts, one card at a time
    # ------------------------------------------------------------------

    def _bf_dav_company_twin(self, card):
        """A company contact the user may see that is this card already.

        The same email is the same contact, and so is the same mobile number.
        Any other number may be a switchboard several people share: it makes a
        twin of a contact of the same name only. A card that carries neither an
        email nor a number is its namesake."""
        Partner = self.env["res.partner"]
        name = V.name_key(card.fn)
        emails = [e for e in (tools.email_normalize(value) for value, _t, _r in card.emails) if e]
        twin = Partner.search([("email_normalized", "in", emails)], limit=1) if emails else Partner
        if twin:
            return twin
        mobile = {}  # the last ten digits of each number: whether the card says it is a mobile
        for value, types, _raw in card.tels:
            digits = V.phone_digits(value)
            if len(digits) >= PHONE_CARD_MIN_DIGITS:
                mobile[digits[-10:]] = mobile.get(digits[-10:], False) or bool(set(types) & {"CELL", "IPHONE"})
        if not mobile:
            if emails or not name:
                return Partner
            namesakes = Partner.search([("name", "=ilike", card.fn.replace("\\", "\\\\").replace("%", "\\%")
                                         .replace("_", "\\_"))], limit=50)
            return next((p for p in namesakes.sorted("id") if V.name_key(p.name) == name), Partner)
        Partner.flush_model(["phone", "mobile", "active", "name"])
        keys = sorted(mobile)
        self.env.cr.execute(
            "SELECT id, {phone}, {mobile} FROM res_partner WHERE active AND ({phone} = ANY(%s) OR {mobile} = ANY(%s)) "
            "ORDER BY id LIMIT 200".format(phone=PARTNER_NUMBER_SQL.format(column="phone"),
                                           mobile=PARTNER_NUMBER_SQL.format(column="mobile")),
            [keys, keys])
        rows = self.env.cr.fetchall()
        # Through the ORM: the user's own rules decide which contact they are shown.
        visible = set(Partner.search([("id", "in", [row[0] for row in rows])]).ids)
        for partner_id, phone_key, mobile_key in rows:
            if partner_id not in visible:
                continue
            partner = Partner.browse(partner_id)
            if mobile_key in mobile or mobile.get(phone_key) or (name and V.name_key(partner.name) == name):
                return partner
        return Partner

    def action_bf_dav_copy_to_company(self):
        """Copies this card to the company contacts: the only way from a
        private book to what every colleague sees, one card at a time."""
        self.ensure_one()
        if not self.book_id.is_mine:
            raise AccessError(_("Only the owner of an address book copies its cards to the company contacts."))
        try:
            card = V.parse_card(self.vcard)
        except V.VcardError as err:
            raise UserError(_("This card cannot be read.")) from err
        twin = self._bf_dav_company_twin(card)
        if twin:
            numbered = any(V.phone_digits(value) for value, _t, _r in card.tels) or card.emails
            return self._bf_dav_open_partner(
                twin, _("Already in the company contacts"),
                _("A company contact carries the same email or number: nothing was copied.") if numbered else
                _("A company contact carries the same name, and this card holds nothing else to tell them "
                  "apart: nothing was copied."), "warning")
        # The groups a user sorts their own contacts into stay theirs.
        card.categories = None
        vals = self.env["bf.dav.service"]._partner_vals(card, None)
        vals["is_company"] = card.is_company
        if vals.get("website") and not V.web_url(vals["website"]):
            # What a card calls its site is not always one (javascript:, file:).
            vals["website"] = False
        # The picture goes apart: one that Odoo cannot read must not keep the contact from being made.
        image = vals.pop("image_1920", None)
        # Under the user's own rights: who may not create a contact is refused.
        partner = self.env["res.partner"].create(vals)
        message = _("The card stays in your address book.")
        if image:
            try:
                with self.env.cr.savepoint():
                    partner.write({"image_1920": image})
            except Exception:  # noqa: BLE001 - any picture Odoo refuses (a decompression bomb included)
                message = _("The card stays in your address book. Its picture could not be read and was left out.")
        partner.message_post(body=_("Copied from a personal address book."), subtype_xmlid="mail.mt_note")
        return self._bf_dav_open_partner(partner, _("Copied to the company contacts"), message, "success")

    @api.model
    def _bf_dav_open_partner(self, partner, title, message, kind):
        return {
            "type": "ir.actions.client",
            "tag": "display_notification",
            "params": {
                "title": title, "message": message, "type": kind, "sticky": False,
                "next": {"type": "ir.actions.act_window", "res_model": "res.partner",
                         "res_id": partner.id, "views": [(False, "form")], "target": "current"},
            },
        }

    @api.model_create_multi
    def create(self, vals_list):
        for vals in vals_list:
            vals.setdefault("uid", new_uid())
            vals.setdefault("href", href_for_uid(vals["uid"], ".vcf"))
            vals.update(self._bf_dav_columns(vals.get("vcard")))
        cards = super().create(vals_list)
        cards._bf_dav_journal()
        self._bf_dav_notify_cards_changed(*cards._bf_dav_scope())
        return cards

    def write(self, vals):
        # The columns say what the vCard says, and nothing else.
        vals = {key: value for key, value in vals.items() if key not in CARD_COLUMNS}
        if not vals:
            return True
        if "vcard" in vals:
            vals.update(self._bf_dav_columns(vals["vcard"]))
        # What the cards said before: a number taken off a card matters as much as one put on it.
        scope = self._bf_dav_scope() if CARD_NAMING_FIELDS & set(vals) else None
        before = [(c.book_id._bf_dav_key(), "k%d" % c.id, c.href) for c in self]
        res = super().write(vals)
        self.env["bf.dav.change"]._record_many(before)
        self._bf_dav_journal()
        if scope:
            self._bf_dav_notify_cards_changed(*(old | new for old, new in zip(scope, self._bf_dav_scope())))
        return res

    def unlink(self):
        scope = self._bf_dav_scope()
        rows = [(c.book_id._bf_dav_key(), "k%d" % c.id, c.href) for c in self]
        res = super().unlink()
        self.env["bf.dav.change"]._record_many(rows)
        self._bf_dav_notify_cards_changed(*scope)
        return res

    # ------------------------------------------------------------------
    # Extension point: what a card names elsewhere in Odoo
    # ------------------------------------------------------------------

    def _bf_dav_scope(self):
        """(book ids, owner ids, phone keys) of these cards."""
        cards = self.sudo()
        books = cards.book_id.filtered(lambda b: b.kind == "personal")
        keys = set()
        for card in cards:
            keys.update((card.phone_keys or "").split())
        return set(books.ids), set(books.owner_id.ids), keys

    @api.model
    def _bf_dav_cards_changed(self, book_ids, owner_ids, phone_keys):
        """Extension point, empty here: cards of personal books changed.

        For a module that shows elsewhere what a card says (the name of a text
        message thread). Called after cards were created, rewritten, moved or
        deleted, and after a personal book was archived, restored, handed over
        or deleted; not by the upgrade that fills the columns, which changes no
        card. Not called either when a colleague who owns books is archived
        or deleted, nor when a share is turned off: the cards did not change,
        only who reads them. ``book_ids`` and ``owner_ids`` are sorted lists of ids, read
        before anything was deleted (a deleted book is in the list and gone).
        ``phone_keys`` is the set of the numbers the cards carried before and
        carry now: digits only, without extension, as each card writes them
        (with or without a country code: compare their last ten digits).

        Whatever is done here runs inside the write that triggered it, behind
        a savepoint: raising undoes the listener's own work and nothing else."""

    @api.model
    def _bf_dav_notify_cards_changed(self, book_ids, owner_ids, phone_keys):
        """Calls the extension point without ever failing its caller: what a
        phone writes is kept whatever a listener makes of it."""
        if not book_ids:
            return
        # What the caller wrote reaches the database here, outside the net below: a write that
        # fails must fail its caller (a phone told 204 for a card never stored, a concurrent
        # write that Odoo would retry turned into a 500), not pass for a listener's error.
        self.env.flush_all()
        try:
            with self.env.cr.savepoint():
                self._bf_dav_cards_changed(sorted(book_ids), sorted(owner_ids), set(phone_keys))
        except Exception as err:  # noqa: BLE001 - the type only: an error may quote what a card says
            _logger.warning("bf_dav_server: a listener of card changes failed (%s)", type(err).__name__)

    def _bf_dav_journal(self):
        self.env["bf.dav.change"]._record_many(
            [(c.book_id._bf_dav_key(), "k%d" % c.id, c.href) for c in self])


class ResPartner(models.Model):
    _inherit = "res.partner"

    bf_dav_uid = fields.Char("vCard UID", copy=False, index=True)
    bf_dav_href = fields.Char("CardDAV resource name", copy=False)

    @api.model_create_multi
    def create(self, vals_list):
        for vals in vals_list:
            if not vals.get("bf_dav_uid"):
                vals["bf_dav_uid"] = new_uid()
            if not vals.get("bf_dav_href"):
                vals["bf_dav_href"] = href_for_uid(vals["bf_dav_uid"], ".vcf")
        partners = super().create(vals_list)
        partners._bf_dav_journal()
        return partners

    def write(self, vals):
        touched = bool(CARD_FIELDS & set(vals))
        before = self._bf_dav_rows() if touched else []
        res = super().write(vals)
        if touched:
            self.env["bf.dav.change"]._record_many(before)
            self._bf_dav_journal()
            # The company name is printed on its people's cards.
            if {"name", "is_company"} & set(vals):
                self.child_ids._bf_dav_journal()
        return res

    def unlink(self):
        rows = self._bf_dav_rows()
        res = super().unlink()
        self.env["bf.dav.change"]._record_many(rows)
        return res

    def _bf_dav_rows(self):
        return [("ab:company", "p%d" % p.id, p.bf_dav_href) for p in self if p.bf_dav_href]

    def _bf_dav_journal(self):
        if self.env.context.get("bf_dav_no_journal"):
            return
        self.env["bf.dav.change"]._record_many(self._bf_dav_rows())
