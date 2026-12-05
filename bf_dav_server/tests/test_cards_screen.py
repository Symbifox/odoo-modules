# Part of bf_dav_server. See LICENSE file for full copyright and licensing details.
"""Personal cards on screen. Read and searched in Odoo, written on the
devices; one card at a time may be copied to the company contacts."""
import base64
import importlib.util
import os
import struct
import uuid
import zlib

import psycopg2
from lxml import etree

from odoo import SUPERUSER_ID
from odoo.exceptions import AccessError, UserError
from odoo.modules.module import get_module_path
from odoo.tests import tagged
from odoo.tools.safe_eval import safe_eval

from ..dav import vcard
from .test_dav_server import DavCase


def vcf(uid, name="Rose Lafleur", lines=()):
    body = ["BEGIN:VCARD", "VERSION:3.0", "UID:%s" % uid, "FN:%s" % name, *lines, "END:VCARD"]
    return "\r\n".join(body) + "\r\n"


FULL = (
    "ORG:Atelier Fictif;Ventes",
    "TITLE:Directrice",
    "item1.TEL;type=pref:(514) 555-0101",
    "TEL;TYPE=CELL:+1 418 555-0102",
    "EMAIL;TYPE=WORK:rose@exemple.invalid",
    "EMAIL;TYPE=HOME:rose.maison@exemple.invalid",
    "ADR;TYPE=WORK:;Bureau 2;12 rue des Essais;Sherbrooke;QC;J1H 1H1;Canada",
    "CATEGORIES:FamilleEssai",
    "NOTE:Rencontrée au salon",
    "BDAY:1980-05-12",
)


@tagged("post_install", "-at_install")
class TestCardsScreen(DavCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.admin = cls.env["res.users"].create({
            "name": "Dav Admin", "login": "dav.admin@example.com", "email": "dav.admin@example.com",
            "groups_id": [(6, 0, [cls.env.ref("base.group_user").id, cls.env.ref("base.group_system").id])]})
        # A colleague who may create contacts: what is refused to them is not refused for that.
        cls.maker = cls.env["res.users"].create({
            "name": "Dav Maker", "login": "dav.maker@example.com", "email": "dav.maker@example.com",
            "groups_id": [(6, 0, [cls.env.ref("base.group_user").id,
                                  cls.env.ref("base.group_partner_manager").id])]})

    def book(self, user, name="Archives"):
        return self.env["bf.dav.addressbook"].with_user(user).create({"name": name})

    def put(self, book, uid, body, user=None):
        owner = book.sudo().owner_id
        path = "/dav/addressbooks/%d/%s/%s.vcf" % (owner.id, book.sudo().slug, uid)
        return self.call("PUT", path, body.encode(), user=user or owner)[0]

    def card_in(self, book, name="Rose Lafleur", lines=FULL):
        uid = "c-%s" % uuid.uuid4()
        self.assertEqual(self.put(book, uid, vcf(uid, name, lines)), 201)
        return self.env["bf.dav.card"].sudo().search([("book_id", "=", book.id), ("uid", "=", uid)])

    def share(self, book, grantee, level="read"):
        return self.env["bf.dav.addressbook.share"].with_user(book.sudo().owner_id).create(
            {"book_id": book.id, "grantee_id": grantee.id, "level": level})

    def screen(self, user):
        """The cards the Contacts > Personal address books screen lists for ``user``."""
        action = self.env["ir.actions.act_window"]._for_xml_id("bf_dav_server.action_bf_dav_card_mine")
        domain = safe_eval(action["domain"], {"uid": user.id})
        return self.env["bf.dav.card"].with_user(user).search(domain)

    def token(self, book):
        return self.env["bf.dav.change"]._token(book.sudo()._bf_dav_key())

    # -- columns ---------------------------------------------------------------

    def test_columns_follow_the_card_a_device_writes(self):
        book = self.book(self.user)
        card = self.card_in(book)
        self.assertEqual(card.org, "Atelier Fictif")
        self.assertEqual(card.phones, "(514) 555-0101 ; +1 418 555-0102")
        self.assertEqual(card.emails, "rose@exemple.invalid ; rose.maison@exemple.invalid")
        self.assertEqual(card.phone_keys, " 5145550101 14185550102 ")
        # The device removes the numbers and the organization: the columns follow.
        self.assertEqual(self.put(book, card.uid, vcf(card.uid, "Rose L.", ("EMAIL:r@exemple.invalid",))), 204)
        card.invalidate_recordset()
        self.assertEqual((card.name, card.org, card.phones, card.phone_keys, card.emails),
                         ("Rose L.", False, False, False, "r@exemple.invalid"))

    def test_columns_follow_an_import(self):
        book = self.book(self.user)
        uid = "i-%s" % uuid.uuid4()
        self.env["bf.dav.card.import"].with_user(self.user)._bf_dav_import(book, vcf(uid, lines=FULL))
        card = self.env["bf.dav.card"].sudo().search([("book_id", "=", book.id), ("uid", "=", uid)])
        self.assertEqual((card.org, card.phone_keys), ("Atelier Fictif", " 5145550101 14185550102 "))

    def test_columns_are_never_written_apart_from_the_card(self):
        book = self.book(self.user)
        card = self.card_in(book)
        before = self.token(book)
        card.sudo().write({"phones": "000", "phone_keys": " 000 ", "org": "Autre", "emails": "x@y.invalid"})
        card.invalidate_recordset()
        self.assertEqual((card.org, card.phones), ("Atelier Fictif", "(514) 555-0101 ; +1 418 555-0102"))
        self.assertEqual(self.token(book), before, "a write that changes nothing moves no sync token")
        # Slipped in with another field: the field is written, the columns are not.
        card.sudo().write({"org": "Autre", "phone_keys": " 000 ", "name": "Rose L."})
        card.invalidate_recordset()
        self.assertEqual((card.name, card.org, card.phone_keys), ("Rose L.", "Atelier Fictif", " 5145550101 14185550102 "))

    def test_columns_cannot_be_handed_to_a_new_card(self):
        book = self.book(self.user)
        Card = self.env["bf.dav.card"].sudo()
        self.env["ir.default"].set("bf.dav.card", "phone_keys", " 999 ")
        self.env["ir.default"].set("bf.dav.card", "org", "Par Defaut")
        made = Card.with_context(default_org="Contexte", default_phones="000", default_phone_keys=" 000 ").create([
            {"book_id": book.id, "uid": "g1-%s" % uuid.uuid4(), "name": "Nue", "vcard": vcf("g1", "Nue")},
            {"book_id": book.id, "uid": "g2-%s" % uuid.uuid4(), "name": "Forcee", "vcard": vcf("g2", "Forcee"),
             "org": "Forcee", "phones": "111", "emails": "f@exemple.invalid", "phone_keys": " 111 "},
            {"book_id": book.id, "uid": "g3-%s" % uuid.uuid4(), "name": "Vraie",
             "vcard": vcf("g3", "Vraie", ("TEL:514 555-0178",)), "phone_keys": " 111 "}])
        made.invalidate_recordset()
        self.assertEqual([(c.org, c.phones, c.emails, c.phone_keys) for c in made],
                         [(False, False, False, False), (False, False, False, False),
                          (False, "514 555-0178", False, " 5145550178 ")])

    def test_an_unreadable_card_is_stored_with_empty_columns(self):
        book = self.book(self.user)
        card = self.env["bf.dav.card"].sudo().create(
            {"book_id": book.id, "uid": "odd-%s" % uuid.uuid4(), "name": "Odd", "vcard": "not a vCard at all"})
        self.assertEqual((card.org, card.phones, card.emails, card.phone_keys), (False, False, False, False))
        self.assertFalse(card.with_user(self.user).phones_html)

    def test_a_reader_that_fails_never_fails_a_phone(self):
        """The reader is written not to raise, and nothing found makes it. Should it one day, the
        card a phone sends is stored all the same, and the log does not quote it."""
        book = self.book(self.user)

        def broken(text):
            raise ValueError("Rose Lafleur (514) 555-0101")

        self.patch(vcard, "summary", broken)
        with self.assertLogs("odoo.addons.bf_dav_server.models.dav_addressbook", level="WARNING") as logs:
            card = self.card_in(book)  # asserts that the phone was answered 201
        self.assertEqual((card.name, card.phone_keys), ("Rose Lafleur", False))
        self.assertFalse(card.with_user(self.user).phones_html, "and it opens, empty")
        self.assertNotIn("Rose", " ".join(logs.output))
        self.assertNotIn("555", " ".join(logs.output))

    def test_a_card_built_to_weigh_is_cut_short(self):
        book = self.book(self.user)
        card = self.card_in(book, "Lourde", ["TEL:514 555-%04d" % n for n in range(3000)]
                            + ["EMAIL:l%d@exemple.invalid" % n for n in range(3000)])
        self.assertEqual((len(card.phone_keys.split()), len(card.phones.split(" ; ")), len(card.emails.split(" ; "))),
                         (50, 50, 50))
        self.assertEqual(card.with_user(self.user).phones_html.count("<a "), 50)

    def test_listing_cards_does_not_load_their_text(self):
        book = self.book(self.user)
        card = self.card_in(book)
        self.env.invalidate_all()
        cards = self.env["bf.dav.card"].with_user(self.user).search([("book_id", "=", book.id)])
        self.assertEqual(cards.mapped("name"), ["Rose Lafleur"])
        self.assertFalse(self.env.cache.contains(cards[0], cards._fields["vcard"]),
                         "a list must not pull the vCard (pictures) of every card")
        # Whatever the language of the user: its number, and never the person.
        shown = card.with_user(self.user).display_name
        self.assertIn(str(card.id), shown)
        for word in ("Rose", "Lafleur", card.uid, card.href):
            self.assertNotIn(word, shown, "a card is never named after the person: access errors quote display names")

    # -- search ----------------------------------------------------------------

    def find(self, user, domain):
        return self.env["bf.dav.card"].with_user(user).search(domain)

    def test_a_number_is_found_however_it_is_typed(self):
        book = self.book(self.user)
        card = self.card_in(book)
        for typed in ("514 555-0101", "(514)5550101", "5550101", "+1 (514) 555-0101", "418.555.0102",
                      "1-418-555-0102"):
            self.assertEqual(self.find(self.user, [("phone_search", "ilike", typed)]), card, typed)
        for typed in ("514 555-0199", "55", "", "Rose", "5_5%", False):
            self.assertFalse(self.find(self.user, [("phone_search", "ilike", typed)]), repr(typed))
        self.assertFalse(self.find(self.user, [("phone_search", "child_of", "514")]),
                         "an operator the search does not know matches nothing, never everything")

    def test_a_number_is_found_as_the_list_shows_it(self):
        book = self.book(self.user)
        card = self.card_in(book, "Hector Beaupre", ("TEL;TYPE=WORK:(514) 555-0102 poste 22",))
        for typed in ("(514) 555-0102 poste 22", "514 555-0102 x22", "514-555-0102;ext=22"):
            self.assertEqual(self.find(self.user, [("phone_search", "ilike", typed)]), card, typed)

    def test_words_that_hold_digits_are_not_a_number(self):
        book = self.book(self.user)
        self.card_in(book, "Paul Quidam", ("TEL:450 555-0155", "EMAIL:paul@exemple.invalid"))
        for typed in ("bureau 555", "jean5501@exemple.invalid", "local 0155", "x555"):
            self.assertFalse(self.find(self.user, [("phone_search", "ilike", typed)]), typed)

    def test_a_number_may_be_ruled_out(self):
        book = self.book(self.user)
        rose = self.card_in(book)
        paul = self.card_in(book, "Paul Quidam", ("TEL:450 555-0155",))
        none = self.card_in(book, "Zoe Sans-Numero", ("EMAIL:zoe@exemple.invalid",))
        mine = [("book_id", "=", book.id)]
        self.assertEqual(self.find(self.user, mine + [("phone_search", "not ilike", "450 555")]), rose | none,
                         "a card without a number does not hold this one either")
        self.assertEqual(self.find(self.user, mine + [("phone_search", "!=", "+1 (514) 555-0101")]), paul | none)
        self.assertEqual(self.find(self.user, mine + [("phone_search", "not ilike", "bureau")]), rose | paul | none)
        self.assertEqual(self.find(self.user, mine + [("phone_search", "=", False)]), none)
        self.assertEqual(self.find(self.user, mine + [("phone_search", "!=", False)]), rose | paul)

    def test_an_extension_is_not_part_of_the_number(self):
        book = self.book(self.user)
        card = self.card_in(book, "Hector Beaupre", (
            "TEL;TYPE=WORK:(514) 555-0102 poste 22", "TEL:450-555-0103 x7", "TEL:1-800-ESSAIS-1",
            "TEL;TYPE=HOME:514.555.0102", "TEL:514 555 0104 #22"))
        self.assertEqual(card.phone_keys, " 5145550102 4505550103 18001 5145550104 ",
                         "a number written twice is one number")
        self.assertEqual(self.find(self.user, [("phone_search", "ilike", "514 555 0102")]), card)
        html = card.with_user(self.user).phones_html
        self.assertIn('<a href="tel:5145550102">(514) 555-0102 poste 22</a>', html,
                      "the link dials the number, not the number followed by its extension")
        self.assertEqual(vcard.phone_digits("tel:+1-418-555-0102;ext=22"), "14185550102")

    def test_one_box_searches_name_organization_email_and_number(self):
        book = self.book(self.user)
        card = self.card_in(book)
        other = self.card_in(book, "Paul Quidam", ("TEL:450 555-0155", "EMAIL:paul@exemple.invalid"))
        arch = etree.fromstring(self.env.ref("bf_dav_server.view_bf_dav_card_search").arch)
        box = arch.find("field[@name='name']").get("filter_domain")
        for typed, found in (("lafleur", card), ("atelier fic", card), ("rose.maison@", card),
                             ("555-0102", card), ("quidam", other), ("450 555", other),
                             ("exemple.invalid", card | other), ("personne", self.env["bf.dav.card"])):
            self.assertEqual(self.find(self.user, safe_eval(box, {"self": typed})), found, typed)

    def test_a_colleague_finds_nothing_in_a_book_not_shared_with_them(self):
        book = self.book(self.user)
        card = self.card_in(book)
        for domain in ([("phone_search", "ilike", "5145550101")], [("emails", "ilike", "rose@")],
                       [("org", "ilike", "Atelier")], [("phone_keys", "like", "5145550101")]):
            self.assertFalse(self.find(self.other, domain), domain)
        self.share(book, self.other)
        self.assertEqual(self.find(self.other, [("phone_search", "ilike", "5145550101")]), card)

    # -- the screen ------------------------------------------------------------

    def test_screen_lists_my_books_and_those_shared_with_me(self):
        mine = self.card_in(self.book(self.user, "Mine"))
        theirs_book = self.book(self.other, "Theirs")
        theirs = self.card_in(theirs_book, "Paul Quidam", ("TEL:450 555-0155",))
        self.assertEqual(self.screen(self.user), mine)
        self.assertEqual(self.screen(self.other), theirs)
        self.share(theirs_book, self.user)
        self.assertEqual(self.screen(self.user), mine | theirs)

    def test_an_administrator_reads_the_cards_shared_with_them_and_no_other(self):
        """Since 18.0.1.7.0. Before it, a rule gave administrators every card: with the cards on
        screen, that was each colleague's private numbers and notes one click away."""
        private_book = self.book(self.user, "Private")
        private = self.card_in(private_book)
        shared_book = self.book(self.other, "Shared with the admin")
        shared = self.card_in(shared_book, "Paul Quidam", ("TEL:450 555-0155",))
        self.share(shared_book, self.admin)
        Card = self.env["bf.dav.card"].with_user(self.admin)
        self.assertEqual(self.screen(self.admin), shared)
        self.assertEqual(Card.search([("book_id", "in", (private_book | shared_book).ids)]), shared)
        self.assertFalse(Card.search([("phone_search", "ilike", "514 555-0101")]))
        self.assertEqual(Card.browse(shared.id).phones, "450 555-0155")
        # By its address (/odoo/action-.../<id>), by the API: refused, and the refusal names nothing.
        for fields_read in (["name"], ["phones", "emails", "org"], ["phones_html", "note"], ["vcard"]):
            with self.assertRaises(AccessError) as refused:
                Card.browse(private.id).read(fields_read)
            self.assertNotIn("Rose", str(refused.exception))
        for attempt in (lambda: Card.browse(private.id).write({"name": "Mine now"}),
                        lambda: Card.browse(private.id).unlink(),
                        lambda: Card.create({"book_id": private_book.id, "name": "Slipped in", "vcard": vcf("s", "S")}),
                        lambda: Card.browse(private.id).action_bf_dav_copy_to_company()):
            with self.assertRaises(AccessError):
                attempt()
        # The books stay theirs to list (name, owner, number of cards), and the button of a book
        # that is not shared with them opens a list that says why it is empty.
        as_admin = private_book.with_user(self.admin)
        self.assertEqual((as_admin.name, as_admin.owner_id, as_admin.card_count), ("Private", self.user, 1))
        action = as_admin.action_bf_dav_cards()
        self.assertFalse(Card.search(action["domain"]))
        self.assertTrue(action["help"])
        self.assertFalse(shared_book.with_user(self.admin).action_bf_dav_cards()["help"])
        self.assertFalse(private_book.with_user(self.user).action_bf_dav_cards()["help"])

    def test_an_administrator_cannot_share_themselves_a_book_nor_write_a_read_share(self):
        book = self.book(self.other, "A colleague's")
        card = self.card_in(book, "Paul Quidam", ("TEL:450 555-0155",))
        Share = self.env["bf.dav.addressbook.share"]
        for attempt in (lambda: Share.with_user(self.admin).create({"book_id": book.id, "grantee_id": self.admin.id}),
                        lambda: book.with_user(self.admin).write({"share_ids": [(0, 0, {"grantee_id": self.admin.id})]})):
            with self.assertRaises(AccessError), self.env.cr.savepoint():
                attempt()
        self.assertFalse(card.with_user(self.admin).search([("id", "=", card.id)]))
        # Shared with them for reading: read, never written nor deleted.
        share = self.share(book, self.admin)
        self.assertEqual(card.with_user(self.admin).phones, "450 555-0155")
        with self.assertRaises(AccessError), self.env.cr.savepoint():
            share.with_user(self.admin).write({"level": "edit"})
        for attempt in (lambda: card.with_user(self.admin).write({"name": "Changed"}),
                        lambda: card.with_user(self.admin).unlink()):
            with self.assertRaises(AccessError), self.env.cr.savepoint():
                attempt()
        # Read and write, as the owner chose: written, as from a phone.
        share.with_user(self.other).write({"level": "edit"})
        card.with_user(self.admin).write({"name": "Paul T."})
        self.assertEqual(card.name, "Paul T.")
        # The owner, and superuser mode, still share.
        Share.sudo().search([("book_id", "=", book.id)]).sudo().unlink()
        Share.with_user(self.other).create({"book_id": book.id, "grantee_id": self.admin.id})

    def test_screen_in_superuser_mode_lists_no_one_elses_cards(self):
        """An administrator may go to superuser mode, where no rule holds: the screen's own domain
        is then all that keeps a colleague's cards off the list."""
        book = self.book(self.other, "A colleague's")
        card = self.card_in(book, "Paul Quidam", ("TEL:450 555-0155",))
        root = self.env.ref("base.user_root")
        self.assertIn(card, self.env["bf.dav.card"].with_user(root).search([]), "no rule holds there")
        self.assertFalse(self.screen(root))
        share = self.share(book, root)
        self.assertEqual(self.screen(root), card)
        share.with_user(self.other).write({"active": False})
        self.assertFalse(self.screen(root), "a share turned off is a share no more")
        share.with_user(self.other).write({"active": True})
        book.with_user(self.other).write({"active": False})
        self.assertFalse(self.screen(root), "nor is the share of an archived book")
        book.with_user(self.other).write({"active": True})
        self.assertEqual(self.screen(root), card)
        self.other.write({"active": False})
        self.env.invalidate_all()
        self.assertFalse(self.screen(root), "nor the share of a colleague who left")

    def test_screen_forgets_a_share_turned_off(self):
        book = self.book(self.other, "Shared for a while")
        card = self.card_in(book, "Paul Quidam", ("TEL:450 555-0155",))
        for grantee in (self.user, self.admin):
            share = self.share(book, grantee)
            self.assertEqual(self.screen(grantee), card)
            share.with_user(self.other).write({"active": False})
            self.assertFalse(self.screen(grantee))
            with self.assertRaises(AccessError):
                card.with_user(grantee).read(["phones"])

    def test_screen_forgets_the_book_of_a_colleague_who_left(self):
        book = self.book(self.other, "Shared before leaving")
        card = self.card_in(book, "Paul Quidam", ("TEL:450 555-0155",))
        self.share(book, self.admin)
        self.share(book, self.user)
        self.assertEqual((self.screen(self.admin), self.screen(self.user)), (card, card))
        self.other.write({"active": False})
        self.env.invalidate_all()
        for grantee in (self.user, self.admin):
            self.assertFalse(self.screen(grantee))
            with self.assertRaises(AccessError):
                card.with_user(grantee).read(["phones"])

    def test_screen_hides_the_cards_of_an_archived_book(self):
        book = self.book(self.user)
        card = self.card_in(book)
        self.assertEqual(self.screen(self.user), card)
        book.with_user(self.user).write({"active": False})
        self.assertFalse(self.screen(self.user))

    def test_menu_is_open_to_every_employee(self):
        visible = self.env["ir.ui.menu"].with_user(self.other)._visible_menu_ids()
        for xmlid in ("menu_bf_dav_personal", "menu_bf_dav_personal_cards", "menu_bf_dav_personal_books"):
            self.assertIn(self.env.ref("bf_dav_server." + xmlid).id, visible, xmlid)

    def test_book_button_opens_the_full_screen_on_that_book(self):
        book = self.book(self.user)
        card = self.card_in(book)
        self.card_in(self.book(self.user, "Another"), "Paul Quidam", ("TEL:450 555-0155",))
        action = book.with_user(self.user).action_bf_dav_cards()
        self.assertEqual([kind for _id, kind in action["views"]], ["list", "kanban", "form"])
        self.assertEqual(self.find(self.user, action["domain"]), card)
        self.assertFalse(action["context"].get("create", True))

    # -- the card, opened ------------------------------------------------------

    def test_opened_card_shows_everything_it_holds(self):
        card = self.card_in(self.book(self.user)).with_user(self.user)
        self.assertEqual(card.title, "Directrice")
        self.assertIn('<a href="tel:5145550101">(514) 555-0101</a>', card.phones_html)
        self.assertIn('<a href="tel:+14185550102">+1 418 555-0102</a>', card.phones_html)
        self.assertIn("Mobile", card.phones_html)
        self.assertIn('<a href="mailto:rose@exemple.invalid">rose@exemple.invalid</a>', card.emails_html)
        self.assertIn("rose.maison@exemple.invalid", card.emails_html)
        self.assertEqual(card.address, "12 rue des Essais\nBureau 2\nSherbrooke QC J1H 1H1\nCanada")
        self.assertEqual((card.birthday, card.note), ("1980-05-12", "Rencontrée au salon"))

    def test_opened_card_escapes_what_the_card_says(self):
        book = self.book(self.user)
        hostile = ('TEL;TYPE=CELL:514 555-0101"><script>alert(1)</script>',
                   'EMAIL:"><img src=x onerror=alert(2)>@exemple.invalid',
                   "EMAIL:ok@exemple.invalid")
        card = self.env["bf.dav.card"].sudo().create({
            "book_id": book.id, "uid": "h-%s" % uuid.uuid4(), "name": "<b>Hostile</b>",
            "vcard": vcf("h", "<b>Hostile</b>", hostile)}).with_user(self.user)
        for html in (card.phones_html, card.emails_html):
            self.assertNotIn("<script", html)
            self.assertNotIn("<img", html)
        self.assertIn("&lt;script&gt;", card.phones_html)
        self.assertIn('href="tel:5145550101"', card.phones_html, "the link carries digits only")
        self.assertIn("&lt;img", card.emails_html)
        self.assertEqual(card.emails_html.count("<a "), 1, "only an address that looks like one becomes a link")

    def test_opened_card_links_to_an_address_and_to_the_web_only(self):
        book = self.book(self.user)
        card = self.card_in(book, "Liens", (
            "EMAIL:rose@exemple.invalid?bcc=tiers%40exemple.invalid&attach=/etc/passwd&subject=x",
            "EMAIL:paul+essai@exemple.invalid",
            "URL:javascript:alert(1)", "URL:https://atelier.exemple.invalid")).with_user(self.user)
        self.assertEqual(card.emails_html.count("<a "), 1, "an address that carries parameters is shown, not linked")
        self.assertIn('href="mailto:paul+essai@exemple.invalid"', card.emails_html)
        self.assertEqual(card.website, "https://atelier.exemple.invalid")
        for value, kept in (("javascript:alert(1)", ""), ("java\tscript:alert(1)", ""), ("javascript:1/alert(1)", ""),
                            ("file:///etc/passwd", ""), ("data:text/html,x", ""),
                            ("https://atelier.exemple.invalid", "https://atelier.exemple.invalid"),
                            ("atelier.exemple.invalid", "atelier.exemple.invalid"),
                            ("atelier.exemple.invalid:8080/page", "atelier.exemple.invalid:8080/page")):
            self.assertEqual(vcard.web_url(value), kept, value)

    # -- to the company contacts -----------------------------------------------

    def partners(self):
        return self.env["res.partner"].with_context(active_test=False).search_count([])

    def unseen(self):
        """(area code, mailbox) no contact of the database carries yet. The copy looks for a twin
        among every company contact: a test never assumes what the database already holds."""
        self.env["res.partner"].flush_model(["phone", "mobile", "email"])
        for _attempt in range(200):
            area, box = "%03d" % (200 + uuid.uuid4().int % 800), "essai-%s" % uuid.uuid4().hex[:10]
            # The test numbers are all <area> 555-01xx: compared as the copy compares, digits only.
            self.env.cr.execute(
                "SELECT 1 FROM res_partner WHERE regexp_replace(coalesce(phone, '') || '/' || "
                "coalesce(mobile, ''), '[^0-9/]', '', 'g') LIKE %s OR email ILIKE %s LIMIT 1",
                ["%" + area + "55501%", "%" + box + "%"])
            if not self.env.cr.fetchone():
                return area, box
        self.fail("no number left that the database does not already hold")

    def test_copy_to_company_creates_one_contact_and_keeps_the_card(self):
        book = self.book(self.user)
        area, box = self.unseen()
        lines = [line.replace("514", area).replace("418", area).replace("rose@", box + "@") for line in FULL]
        card = self.card_in(book, lines=lines)
        etag, text, before, token = card.etag, card.vcard, self.partners(), self.token(book)
        # In English for this one call: the note below is found by what it says.
        action = card.with_user(self.user).with_context(lang="en_US").action_bf_dav_copy_to_company()
        self.assertEqual(self.partners(), before + 1)
        partner = self.env["res.partner"].browse(action["params"]["next"]["res_id"])
        self.assertEqual((partner.name, partner.email, partner.function, partner.company_name),
                         ("Rose Lafleur", box + "@exemple.invalid", "Directrice", "Atelier Fictif"))
        self.assertEqual((partner.mobile, partner.phone), ("+1 %s 555-0102" % area, "(%s) 555-0101" % area))
        self.assertEqual((partner.street, partner.city, partner.zip), ("12 rue des Essais", "Sherbrooke", "J1H 1H1"))
        self.assertEqual(partner.create_uid, self.user, "created under the user's own rights")
        # What stays private: the user's own groups, the note, the birthday.
        self.assertFalse(partner.category_id)
        self.assertFalse(self.env["res.partner.category"].search_count([("name", "=", "FamilleEssai")]))
        self.assertFalse(partner.comment)
        note = partner.message_ids.filtered(lambda m: "personal address book" in (m.body or ""))
        self.assertEqual(len(note), 1)
        self.assertEqual(note.subtype_id, self.env.ref("mail.mt_note"))
        # The card did not move.
        card.invalidate_recordset()
        self.assertEqual((card.etag, card.vcard, self.token(book)), (etag, text, token))
        # A second click finds the contact instead of making a twin.
        again = card.with_user(self.user).action_bf_dav_copy_to_company()
        self.assertEqual(self.partners(), before + 1)
        self.assertEqual((again["params"]["type"], again["params"]["next"]["res_id"]), ("warning", partner.id))

    def test_copy_finds_a_twin_by_its_number(self):
        area, _box = self.unseen()
        twin = self.env["res.partner"].create({"name": "Déjà Là", "phone": "%s.555.0199" % area})
        card = self.card_in(self.book(self.user), "Deja La", ("TEL;TYPE=WORK:+1 (%s) 555-0199" % area,))
        before = self.partners()
        action = card.with_user(self.user).action_bf_dav_copy_to_company()
        self.assertEqual(self.partners(), before)
        self.assertEqual(action["params"]["next"]["res_id"], twin.id)

    def test_copy_finds_a_twin_by_its_email(self):
        _area, box = self.unseen()
        twin = self.env["res.partner"].create({"name": "Déjà Là", "email": "%s@Exemple.invalid" % box.upper()})
        card = self.card_in(self.book(self.user), "Deja La", ("EMAIL:autre-%s@exemple.invalid" % box,
                                                              "EMAIL;TYPE=HOME:%s@exemple.invalid" % box))
        before = self.partners()
        action = card.with_user(self.user).action_bf_dav_copy_to_company()
        self.assertEqual(self.partners(), before)
        self.assertEqual(action["params"]["next"]["res_id"], twin.id)

    def test_copy_is_the_owners_gesture(self):
        area, box = self.unseen()
        book = self.book(self.user)
        card = self.card_in(book, lines=("TEL:%s 555-0101" % area, "EMAIL:%s@exemple.invalid" % box))
        share = self.share(book, self.maker)
        self.assertTrue(self.env["res.partner"].with_user(self.maker).has_access("create"),
                        "this colleague may create a contact: what follows is refused for the book alone")
        before = self.partners()
        for level in ("read", "edit"):
            share.with_user(self.user).write({"level": level})
            with self.assertRaises(AccessError):
                card.with_user(self.maker).action_bf_dav_copy_to_company()
        self.assertEqual(self.partners(), before)
        # The same card, by its owner: copied. The card was not what stood in the way.
        self.assertEqual(card.with_user(self.user).action_bf_dav_copy_to_company()["params"]["type"], "success")

    def test_copy_does_not_reveal_a_contact_the_user_cannot_see(self):
        area, box = self.unseen()
        elsewhere = self.env["res.company"].create({"name": "Elsewhere %s" % box})
        hidden = self.env["res.partner"].create({
            "name": "Hidden", "mobile": "%s 555-0192" % area, "email": "%s@exemple.invalid" % box,
            "company_id": elsewhere.id})
        self.assertFalse(self.env["res.partner"].with_user(self.user).search([("id", "=", hidden.id)]),
                         "the user does not see this contact")
        book = self.book(self.user)
        for lines in (("TEL;TYPE=CELL:%s 555-0192" % area,), ("EMAIL:%s@exemple.invalid" % box,)):
            action = self.card_in(book, "Hidden", lines).with_user(self.user).action_bf_dav_copy_to_company()
            self.assertEqual(action["params"]["type"], "success", "copied: nothing says a hidden contact exists")
            self.assertNotEqual(action["params"]["next"]["res_id"], hidden.id)

    def test_copy_compares_numbers_without_their_extension(self):
        area, _box = self.unseen()
        twin = self.env["res.partner"].create({"name": "Déjà Là", "phone": "%s 555-0199 poste 22" % area})
        card = self.card_in(self.book(self.user), "Deja La", ("TEL;TYPE=WORK:%s 555-0199" % area,))
        before = self.partners()
        action = card.with_user(self.user).action_bf_dav_copy_to_company()
        self.assertEqual((self.partners(), action["params"]["next"]["res_id"]), (before, twin.id))

    def test_copy_finds_a_mobile_number_under_another_name(self):
        """A mobile is one person's: the contact that holds it is the card, whatever it is called.
        It is a mobile when the contact keeps it as one, or when the card says so."""
        book = self.book(self.user)
        for field_name, kind in (("mobile", "WORK"), ("phone", "CELL")):
            area, _box = self.unseen()
            twin = self.env["res.partner"].create({"name": "Sous Un Autre Nom", field_name: "%s 555-0194" % area})
            card = self.card_in(book, "Rose %s" % area, ("TEL;TYPE=%s:+1 %s 555-0194" % (kind, area),))
            before = self.partners()
            action = card.with_user(self.user).action_bf_dav_copy_to_company()
            self.assertEqual((self.partners(), action["params"]["next"]["res_id"]), (before, twin.id), field_name)

    def test_copy_is_not_stopped_by_a_switchboard_several_people_share(self):
        area, _box = self.unseen()
        company = self.env["res.partner"].create({
            "name": "Atelier %s" % area, "is_company": True, "phone": "%s 555-0198" % area})
        card = self.card_in(self.book(self.user), "Jean Standard", ("TEL;TYPE=WORK:%s 555-0198 poste 31" % area,))
        before = self.partners()
        action = card.with_user(self.user).action_bf_dav_copy_to_company()
        self.assertEqual((action["params"]["type"], self.partners()), ("success", before + 1),
                         "the company's own number does not make Jean the company")
        jean = self.env["res.partner"].browse(action["params"]["next"]["res_id"])
        self.assertEqual(jean.name, "Jean Standard")
        # Clicked again: Jean is found (the same name at the same number), not copied twice.
        again = card.with_user(self.user).action_bf_dav_copy_to_company()
        self.assertEqual((again["params"]["type"], again["params"]["next"]["res_id"], self.partners()),
                         ("warning", jean.id, before + 1))
        self.assertNotEqual(jean, company)

    def test_copy_of_a_card_that_holds_a_name_only_is_not_repeated(self):
        card = self.card_in(self.book(self.user), "Seule %s" % uuid.uuid4().hex[:10], ())
        before = self.partners()
        first = card.with_user(self.user).action_bf_dav_copy_to_company()
        again = card.with_user(self.user).with_context(lang="en_US").action_bf_dav_copy_to_company()
        self.assertIn("same name", again["params"]["message"], "the user is told what made them one")
        self.assertEqual((first["params"]["type"], again["params"]["type"], self.partners()),
                         ("success", "warning", before + 1))
        self.assertEqual(again["params"]["next"]["res_id"], first["params"]["next"]["res_id"])

    def test_copy_leaves_out_a_picture_odoo_cannot_read(self):
        area, _box = self.unseen()
        book = self.book(self.user)
        junk = base64.b64encode(b"this is not a picture at all, essai").decode()
        pixel = ("iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mNk+M9QDwADhgGAWjR9awAAAABJRU5ErkJg"
                 "gg==")
        told = {}
        for name, number, photo in (("Photo Cassee", "0197", junk), ("Photo Saine", "0196", pixel)):
            card = self.card_in(book, name, ("TEL;TYPE=CELL:%s 555-%s" % (area, number),
                                             "PHOTO;ENCODING=b;TYPE=PNG:" + photo))
            action = card.with_user(self.user).action_bf_dav_copy_to_company()
            self.assertEqual(action["params"]["type"], "success", name)
            partner = self.env["res.partner"].browse(action["params"]["next"]["res_id"])
            self.assertEqual(partner.name, name)
            told[name] = (bool(partner.image_1920), action["params"]["message"])
        self.assertEqual((told["Photo Cassee"][0], told["Photo Saine"][0]), (False, True))
        self.assertNotEqual(told["Photo Cassee"][1], told["Photo Saine"][1], "the user is told the picture stayed behind")

    def test_copy_leaves_out_a_picture_built_to_weigh(self):
        """A 50-byte PNG that says it is 20 000 pixels square: Odoo refuses it as a decompression
        bomb, which is neither a UserError nor a ValueError."""
        def chunk(kind, data):
            return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data))
        bomb = (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", 20000, 20000, 8, 2, 0, 0, 0))
                + chunk(b"IDAT", zlib.compress(b"\x00")) + chunk(b"IEND", b""))
        area, _box = self.unseen()
        card = self.card_in(self.book(self.user), "Photo Bombe", (
            "TEL;TYPE=CELL:%s 555-0193" % area, "PHOTO;ENCODING=b;TYPE=PNG:" + base64.b64encode(bomb).decode()))
        before = self.partners()
        action = card.with_user(self.user).action_bf_dav_copy_to_company()
        self.assertEqual((action["params"]["type"], self.partners()), ("success", before + 1))
        self.assertFalse(self.env["res.partner"].browse(action["params"]["next"]["res_id"]).image_1920)

    def test_copy_takes_a_site_of_the_web_only(self):
        book = self.book(self.user)
        for url, kept in (("javascript:alert(1)", False),
                          ("https://atelier.exemple.invalid", "https://atelier.exemple.invalid")):
            area, _box = self.unseen()
            card = self.card_in(book, "Site %s" % area, ("TEL;TYPE=CELL:%s 555-0195" % area, "URL:" + url))
            action = card.with_user(self.user).action_bf_dav_copy_to_company()
            partner = self.env["res.partner"].browse(action["params"]["next"]["res_id"])
            self.assertEqual(partner.website or False, kept, url)

    def test_copy_button_is_shown_to_who_may_create_a_contact(self):
        view = self.env.ref("bf_dav_server.view_bf_dav_card_form")
        shown = lambda user: "action_bf_dav_copy_to_company" in self.env["bf.dav.card"].with_user(  # noqa: E731
            user).get_view(view.id, "form")["arch"]
        self.assertEqual((shown(self.maker), shown(self.other)), (True, False))

    def test_copy_needs_the_right_to_create_a_contact(self):
        # ``other`` reads contacts but may not create one.
        area, box = self.unseen()
        card = self.card_in(self.book(self.other), lines=("TEL:%s 555-0101" % area,
                                                         "EMAIL:%s@exemple.invalid" % box))
        before = self.partners()
        with self.assertRaises(AccessError):
            card.with_user(self.other).action_bf_dav_copy_to_company()
        self.assertEqual(self.partners(), before)

    # -- a card born in Odoo (naming the sender of a text message) ---------------

    def test_simple_card_is_a_real_card_the_devices_receive(self):
        book = self.book(self.user)
        before = self.token(book)
        card = book.with_user(self.user)._bf_dav_add_simple_card("  Rose   Lafleur ", "+1 514 555-0142")
        self.assertEqual((card.book_id, card.name, card.phones, card.phone_keys),
                         (book, "Rose Lafleur", "+1 514 555-0142", " 15145550142 "))
        parsed = vcard.parse_card(card.vcard)
        self.assertEqual((parsed.fn, [value for value, _t, _r in parsed.tels]), ("Rose Lafleur", ["+1 514 555-0142"]))
        self.assertGreater(self.token(book), before, "the book's sync token moves: devices fetch the card")
        status, _h, body = self.call(
            "GET", "/dav/addressbooks/%d/%s/%s" % (self.user.id, book.slug, card.href))
        self.assertEqual(status, 200)
        self.assertIn(b"TEL;TYPE=CELL:+1 514 555-0142", body)
        with self.assertRaises(UserError):
            book.with_user(self.user)._bf_dav_add_simple_card("Rose encore", "514-555-0142")

    def test_simple_card_takes_nothing_but_a_name_and_a_number(self):
        book = self.book(self.user)
        card = book.with_user(self.user)._bf_dav_add_simple_card(
            "Rose\r\nNOTE:glissee", "514 555-0143\r\nNOTE:glissee\r\nEMAIL:x@y.invalid")
        lines = card.vcard.split("\r\n")
        self.assertFalse([ln for ln in lines if ln.startswith(("NOTE", "EMAIL"))], lines)
        self.assertEqual(card.phone_keys, " 5145550143 ")
        self.assertFalse(card.env.su, "handed back under the caller's rights, not those used to write it")
        for name, phone in (("", "514 555-0144"), ("Rose", "12"), ("Rose", ""), (False, False), ("\x00", "514 555-0144")):
            with self.assertRaises(UserError):
                book.with_user(self.user)._bf_dav_add_simple_card(name, phone)
        # An extension is not dialled: the number is kept without it, and found again as the same.
        card = book.with_user(self.user)._bf_dav_add_simple_card("Paul\x00 Poste", "(514) 555-0170 poste 4")
        self.assertEqual((card.name, card.phones, card.phone_keys), ("Paul Poste", "(514) 555-0170", " 5145550170 "))
        with self.assertRaises(UserError):
            book.with_user(self.user)._bf_dav_add_simple_card("Autre", "514.555.0170 x9")

    def test_simple_card_is_refused_to_who_cannot_write_the_book(self):
        book = self.book(self.user)
        count = lambda: self.env["bf.dav.card"].sudo().search_count([("book_id", "=", book.id)])  # noqa: E731
        with self.assertRaises(AccessError):
            book.with_user(self.other)._bf_dav_add_simple_card("Rose", "514 555-0145")
        with self.assertRaises(AccessError):
            # Superuser mode does not change who asks: a caller gone there for another reason
            # still writes only where its user may.
            book.with_user(self.other).sudo()._bf_dav_add_simple_card("Rose", "514 555-0145")
        share = self.share(book, self.other)
        with self.assertRaises(AccessError):
            book.with_user(self.other)._bf_dav_add_simple_card("Rose", "514 555-0145")
        self.assertEqual(count(), 0)
        share.with_user(self.user).write({"level": "edit"})
        book.with_user(self.other)._bf_dav_add_simple_card("Rose", "514 555-0145")
        self.assertEqual(count(), 1)
        # The system itself (a scheduled job) writes where it is told to.
        book.with_user(SUPERUSER_ID)._bf_dav_add_simple_card("Par le système", "514 555-0147")
        self.assertEqual(count(), 2)
        book.with_user(self.user).write({"active": False})
        with self.assertRaises(UserError):
            book.with_user(self.user)._bf_dav_add_simple_card("Paul", "514 555-0146")
        company = self.env["bf.dav.addressbook"].sudo().search([("kind", "=", "company")], limit=1)
        with self.assertRaises(UserError):
            company.with_user(self.user)._bf_dav_add_simple_card("Paul", "514 555-0146")

    # -- the cards stored before 18.0.1.7.0 ------------------------------------

    def test_backfill_that_fails_does_not_write_the_card_to_the_log(self):
        book = self.book(self.user)
        card = self.card_in(book, "Rose Lafleur", ("ORG:Organisme Interdit Essai", "TEL:514 555-0177"))
        self.env.flush_all()
        self.env.cr.execute("UPDATE bf_dav_card SET org = NULL, phones = NULL, emails = NULL, phone_keys = NULL "
                            "WHERE id = %s", [card.id])
        # A constraint of this test's own, gone with its transaction: the UPDATE of the backfill
        # fails in the database, where a failed query is logged with its values.
        self.env.cr.execute("ALTER TABLE bf_dav_card ADD CONSTRAINT bf_dav_card_essai_interdit "
                            "CHECK (org IS NULL OR org <> 'Organisme Interdit Essai')")
        with self.assertNoLogs("odoo.sql_db", level="ERROR"), self.assertRaises(psycopg2.Error):
            with self.env.cr.savepoint():
                self.env["bf.dav.card"]._bf_dav_backfill_columns()

    def test_upgrade_goes_on_when_the_backfill_fails_and_says_how_to_redo_it(self):
        path = os.path.join(get_module_path("bf_dav_server"), "migrations", "18.0.1.7.0", "post-migrate.py")
        spec = importlib.util.spec_from_file_location("bf_dav_server_post_migrate_18_0_1_7_0", path)
        script = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(script)
        self.card_in(self.book(self.user))
        with self.assertLogs(script._logger.name, level="INFO") as logs:
            script.migrate(self.env.cr, "18.0.1.6.0")
        self.assertIn("given their search columns", " ".join(logs.output))

        def broken(model):
            raise ValueError("Rose Lafleur (514) 555-0101")

        self.patch(self.env.registry["bf.dav.card"], "_bf_dav_backfill_columns", broken)
        with self.assertLogs(script._logger.name, level="ERROR") as logs:
            script.migrate(self.env.cr, "18.0.1.6.0")  # goes on: never a reason to refuse the upgrade
        said = " ".join(logs.output)
        self.assertIn("ValueError", said)
        self.assertIn("_bf_dav_backfill_columns()", said, "the log says how to fill the columns by hand")
        self.assertNotIn("Rose", said)
        self.assertNotIn("555", said)

    # -- what a card names elsewhere in Odoo (extension point) -------------------

    def listen(self, effect=None):
        """Stands where a module would override the extension point: records what it is told,
        then runs ``effect``."""
        calls = []

        def listener(model, book_ids, owner_ids, phone_keys):
            calls.append((book_ids, owner_ids, phone_keys))
            if effect:
                effect(model)

        self.patch(self.env.registry["bf.dav.card"], "_bf_dav_cards_changed", listener)
        return calls

    def told(self, calls):
        """Everything the listener was told since the last look: (books, owners, numbers)."""
        books, owners, keys = set(), set(), set()
        for book_ids, owner_ids, phone_keys in calls:
            books.update(book_ids)
            owners.update(owner_ids)
            keys.update(phone_keys)
        del calls[:]
        return books, owners, keys

    def test_listener_is_told_which_numbers_changed(self):
        book = self.book(self.user)
        calls = self.listen()
        card = self.card_in(book)
        self.assertEqual(self.told(calls), ({book.id}, {self.user.id}, {"5145550101", "14185550102"}))
        uid = card.uid
        # A phone rewrites the card with another number: the one taken off is told with the new one.
        self.assertIn(self.put(book, uid, vcf(uid, "Rose Lafleur", ("TEL:450 555-0177",))), (200, 204))
        self.assertEqual(self.told(calls), ({book.id}, {self.user.id}, {"5145550101", "14185550102", "4505550177"}))
        # Renamed only: the number is told again, since the name it gives changed.
        self.assertIn(self.put(book, uid, vcf(uid, "Rose L.", ("TEL:450 555-0177",))), (200, 204))
        self.assertEqual(self.told(calls), ({book.id}, {self.user.id}, {"4505550177"}))
        # Neither the columns written apart nor the upgrade's backfill change a card.
        card.sudo().write({"phones": "anything"})
        self.env["bf.dav.card"]._bf_dav_backfill_columns()
        self.assertFalse(calls)
        # A card born in Odoo is told like any other.
        book.with_user(self.user)._bf_dav_add_simple_card("Paul Quidam", "819 555-0188")
        self.assertEqual(self.told(calls), ({book.id}, {self.user.id}, {"8195550188"}))
        # A phone sends the name with the text. Whoever writes one without the other is told too.
        card.sudo().write({"vcard": vcf(uid, "Rose L.", ("TEL:450 555-0199",))})
        self.assertEqual(self.told(calls), ({book.id}, {self.user.id}, {"4505550177", "4505550199"}))
        card.sudo().write({"name": "Rose"})
        self.assertEqual(self.told(calls), ({book.id}, {self.user.id}, {"4505550199"}))
        path = "/dav/addressbooks/%d/%s/%s" % (self.user.id, book.slug, card.href)
        self.assertEqual(self.call("DELETE", path)[0], 204)
        self.assertEqual(self.told(calls), ({book.id}, {self.user.id}, {"4505550199"}))

    def test_listener_is_told_when_a_book_leaves_or_returns(self):
        book = self.book(self.user)
        self.card_in(book)
        self.card_in(book, "Paul Quidam", ("TEL:450 555-0155",))
        calls = self.listen()
        everything = ({book.id}, {self.user.id}, {"5145550101", "14185550102", "4505550155"})
        book.with_user(self.user).write({"active": False})
        self.assertEqual(self.told(calls), everything)
        book.with_user(self.user).write({"active": True})
        self.assertEqual(self.told(calls), everything)
        book.with_user(self.user).write({"name": "Renamed"})
        self.assertFalse(calls, "a book renamed names nothing differently")
        # Handed over by an administrator: both owners are told.
        book.with_user(self.admin).write({"owner_id": self.other.id})
        self.assertEqual(self.told(calls), ({book.id}, {self.user.id, self.other.id}, everything[2]))
        # Deleted: its cards go with it in the database, without their own unlink.
        book_id = book.id
        book.with_user(self.admin).unlink()
        self.assertEqual(self.told(calls), ({book_id}, {self.other.id}, everything[2]))
        self.assertFalse(self.env["bf.dav.card"].sudo().search_count([("book_id", "=", book_id)]))
        # The company book has no card of its own: nothing to tell.
        self.env["bf.dav.addressbook"].sudo().search([("kind", "=", "company")], limit=1).write({"name": "Company"})
        self.assertFalse(calls)

    def test_a_write_that_fails_fails_the_phone(self):
        """The net around the listener is not a net around the write: a card the database refuses
        is refused to the phone, which then keeps it and tries again, rather than told 204 for a
        card that was never stored."""
        book = self.book(self.user)
        card = self.card_in(book, "Rose Lafleur", ("TEL:514 555-0101",))
        etag = card.etag
        refused = vcf(card.uid, "Rose Lafleur", ("TEL:514 555-0199", "NOTE:with\x00nul"))
        with self.assertRaises(ValueError), self.env.cr.savepoint():
            self.put(book, card.uid, refused)
        self.env.invalidate_all()
        self.assertEqual((card.etag, card.phone_keys), (etag, " 5145550101 "))

    def test_a_failing_listener_never_fails_a_phone(self):
        book = self.book(self.user)
        before, token = self.partners(), self.token(book)

        def effect(model):
            model.env["res.partner"].sudo().create({"name": "Written by the listener"})
            raise ValueError("Rose Lafleur (514) 555-0101")

        calls = self.listen(effect)
        with self.assertLogs("odoo.addons.bf_dav_server.models.dav_addressbook", level="WARNING") as logs:
            card = self.card_in(book)  # asserts that the phone was answered 201
        self.assertTrue(calls, "the listener ran, and failed")
        self.assertEqual(card.phone_keys, " 5145550101 14185550102 ", "the card is stored all the same")
        self.assertGreater(self.token(book), token, "and the other devices will fetch it")
        self.assertEqual(self.partners(), before, "what the listener wrote before failing is undone")
        said = " ".join(logs.output)
        self.assertIn("ValueError", said)
        self.assertNotIn("Rose", said)
        self.assertNotIn("555", said, "an error may quote a card: the log names its type only")

    def test_backfill_fills_old_cards_and_leaves_them_untouched(self):
        book = self.book(self.user)
        card = self.card_in(book)
        blank = self.env["bf.dav.card"].sudo().create(
            {"book_id": book.id, "uid": "b-%s" % uuid.uuid4(), "name": "Blank", "vcard": vcf("b", "Blank")})
        self.env.flush_all()
        self.env.cr.execute(
            "UPDATE bf_dav_card SET org = NULL, phones = NULL, emails = NULL, phone_keys = NULL, "
            "write_date = '2020-01-01 00:00:00' WHERE id IN %s", [(card.id, blank.id)])
        self.env.invalidate_all()
        self.assertFalse(card.phones)
        etag, token = card.etag, self.token(book)
        self.assertEqual(self.env["bf.dav.card"]._bf_dav_backfill_columns(), 1,
                         "one card had something to copy out; the blank one stays blank")
        # Read back from the database, not from the cache the lines above filled: the backfill
        # writes in SQL, and a date it moved would otherwise go unseen.
        self.env.invalidate_all()
        self.assertEqual((card.org, card.phones, card.phone_keys),
                         ("Atelier Fictif", "(514) 555-0101 ; +1 418 555-0102", " 5145550101 14185550102 "))
        self.assertEqual(str(card.write_date), "2020-01-01 00:00:00", "the card did not change: its date stays")
        self.assertEqual((card.etag, self.token(book)), (etag, token), "nor does its book's sync token move")
        self.assertEqual(self.env["bf.dav.card"]._bf_dav_backfill_columns(), 0)
