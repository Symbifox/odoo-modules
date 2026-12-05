# Part of bf_dav_server. See LICENSE file for full copyright and licensing details.
"""Several address books per user, each its own collection."""
import base64
import uuid

from lxml import etree

from odoo.exceptions import AccessError, UserError, ValidationError
from odoo.tests import tagged

from ..dav import vcard
from .test_dav_server import NS, DavCase

MKCOL = ('<?xml version="1.0" encoding="utf-8"?><d:mkcol xmlns:d="DAV:" '
         'xmlns:card="urn:ietf:params:xml:ns:carddav"><d:set><d:prop><d:resourcetype><d:collection/>'
         '<card:addressbook/></d:resourcetype><d:displayname>%s</d:displayname></d:prop></d:set></d:mkcol>')
PLAIN = ('<?xml version="1.0" encoding="utf-8"?><d:mkcol xmlns:d="DAV:"><d:set><d:prop><d:resourcetype>'
         '<d:collection/></d:resourcetype></d:prop></d:set></d:mkcol>')


def card(uid, name="Someone", extra=""):
    return "BEGIN:VCARD\r\nVERSION:3.0\r\nUID:%s\r\nFN:%s\r\n%sEND:VCARD\r\n" % (uid, name, extra)


@tagged("post_install", "-at_install")
class TestAddressbooks(DavCase):

    def home(self, user=None):
        return "/dav/addressbooks/%d/" % (user or self.user).id

    def mkcol(self, slug, name="Family", user=None, body=None):
        return self.call("MKCOL", self.home(user) + slug + "/",
                         (body or MKCOL % name).encode(), user=user)[0]

    def books_listed(self, user=None):
        status, _h, data = self.call("PROPFIND", self.home(user), b"", user=user, Depth="1")
        self.assertEqual(status, 207)
        root = etree.fromstring(data)
        return {h.text for h in root.iterfind(".//d:response/d:href", NS)}

    def assertRefused(self, fn, *errors):
        """Odoo's assertRaises takes one class; some gestures are refused by
        either of two guards, and either is fine."""
        try:
            with self.env.cr.savepoint():
                fn()
        except errors:
            return
        self.fail("not refused")

    def Book(self):
        return self.env["bf.dav.addressbook"].with_context(active_test=False)

    # -- MKCOL ---------------------------------------------------------------

    def test_mkcol_creates_a_book_listed_on_its_own(self):
        self.assertEqual(self.mkcol("family", "Famille"), 201)
        book = self.Book().search([("owner_id", "=", self.user.id), ("slug", "=", "family")])
        self.assertEqual((book.name, book.kind, book.active), ("Famille", "personal", True))
        listed = self.books_listed()
        self.assertIn(self.home() + "family/", listed)
        self.assertIn(self.home() + "personal/", listed, "the private book given at first is still there")
        self.assertIn(self.home() + "company/", listed)

    def test_card_lands_in_the_book_it_was_put_in(self):
        self.mkcol("suppliers", "Suppliers")
        uid = "s-%s" % uuid.uuid4()
        path = self.home() + "suppliers/%s.vcf" % uid
        self.assertEqual(self.call("PUT", path, card(uid).encode())[0], 201)
        book = self.Book().search([("owner_id", "=", self.user.id), ("slug", "=", "suppliers")])
        self.assertEqual(book.card_ids.mapped("uid"), [uid])
        personal = self.Book().search([("owner_id", "=", self.user.id), ("slug", "=", "personal")])
        self.assertFalse(personal.card_ids.filtered(lambda c: c.uid == uid))
        # Same UID in another book of the same user: allowed (two collections).
        self.assertEqual(self.call("PUT", self.home() + "personal/%s.vcf" % uid, card(uid).encode())[0], 201)

    def test_plain_collection_and_bad_places_are_refused(self):
        self.assertEqual(self.mkcol("plain", body=PLAIN), 403)
        self.assertEqual(self.mkcol("s-12"), 403, "s-<id> is kept for books shared with you")
        self.assertEqual(self.mkcol("company"), 405, "the company book already lives there")
        self.assertEqual(self.mkcol("personal"), 405)
        status = self.call("MKCOL", "/dav/addressbooks/%d/x/" % self.other.id, (MKCOL % "x").encode())[0]
        self.assertEqual(status, 403, "nobody makes a book in someone else's home")
        status = self.call("MKCOL", "/dav/calendars/%d/x/" % self.user.id, (MKCOL % "x").encode())[0]
        self.assertEqual(status, 405)
        self.assertFalse(self.Book().search([("owner_id", "=", self.user.id),
                                             ("slug", "in", ("plain", "s-12", "x"))]))

    def test_missing_book_answers_404(self):
        for method in ("PROPFIND", "REPORT", "DELETE", "GET"):
            self.assertEqual(self.call(method, self.home() + "nothing-here/", b"<x/>")[0], 404, method)

    # -- DELETE ----------------------------------------------------------------

    def test_delete_archives_and_a_new_book_starts_empty(self):
        self.mkcol("trip", "Trip")
        uid = "t-%s" % uuid.uuid4()
        self.call("PUT", self.home() + "trip/%s.vcf" % uid, card(uid).encode())
        old = self.Book().search([("owner_id", "=", self.user.id), ("slug", "=", "trip")])
        self.assertEqual(self.call("DELETE", self.home() + "trip/")[0], 204)
        self.assertFalse(old.active)
        self.assertEqual(old.card_ids.mapped("uid"), [uid], "an archived book keeps its cards")
        self.assertNotIn(self.home() + "trip/", self.books_listed())
        self.assertEqual(self.mkcol("trip", "Trip again"), 201)
        new = self.Book().search([("owner_id", "=", self.user.id), ("slug", "=", "trip"), ("active", "=", True)])
        self.assertTrue(new and new != old)
        self.assertFalse(new.card_ids, "the app asked for a new book: it is empty")
        self.assertNotEqual(old.slug, "trip")

    def test_company_book_cannot_be_deleted(self):
        self.assertEqual(self.call("DELETE", self.home() + "company/")[0], 403)
        self.assertTrue(self.Book().search([("kind", "=", "company")]).active)

    def test_archived_private_book_is_not_given_again(self):
        Book = self.env["bf.dav.addressbook"]
        personal = Book._bf_dav_books_for(self.other).filtered(lambda b: b.kind == "personal")
        self.assertEqual(len(personal), 1)
        self.assertEqual(self.call("DELETE", self.home(self.other) + "personal/", user=self.other)[0], 204)
        # Before 18.0.1.5.0 this created a second "personal" book and broke on its slug.
        books = Book._bf_dav_books_for(self.other)
        self.assertFalse(books.filtered(lambda b: b.kind == "personal"))
        self.assertNotIn(self.home(self.other) + "personal/", self.books_listed(self.other))

    # -- From Odoo -----------------------------------------------------------

    def test_user_creates_and_renames_own_books_only(self):
        self.env["ir.config_parameter"].sudo().set_param("bf_dav_server.public_url", "https://dav.example.com/")
        Book = self.env["bf.dav.addressbook"].with_user(self.other)
        book = Book.create({"name": "Mes fournisseurs"})
        self.assertEqual((book.kind, book.owner_id, book.slug), ("personal", self.other, "mes-fournisseurs"))
        self.assertEqual(Book.create({"name": "Mes fournisseurs"}).slug, "mes-fournisseurs-2")
        self.assertEqual(book.dav_url, "https://dav.example.com/dav/addressbooks/%d/mes-fournisseurs/" % self.other.id,
                         "the address apps reach without a redirect, as the app password wizard gives it")
        book.write({"name": "Fournisseurs"})
        with self.assertRaises(AccessError):
            book.write({"kind": "company"})
        with self.assertRaises(AccessError):
            book.write({"owner_id": self.user.id})
        with self.assertRaises(AccessError):
            Book.create({"name": "Not mine", "owner_id": self.user.id})
        self.assertRefused(lambda: Book.create({"name": "Company 2", "kind": "company"}),
                           AccessError, ValidationError)  # refused by the rule or the one-company check
        mine = self.env["bf.dav.addressbook"]._bf_dav_books_for(self.user).filtered(lambda b: b.kind == "personal")
        with self.assertRaises(AccessError):
            mine.with_user(self.other).write({"name": "Taken over"})
        self.assertFalse(Book.search([("id", "=", mine.id)]), "someone else's private book is not even listed")
        company = Book.search([("kind", "=", "company")])
        self.assertTrue(company, "the company book is readable")
        with self.assertRaises(AccessError):
            company.write({"name": "Renamed"})

    def test_reserved_slug_refused_from_odoo(self):
        with self.assertRaises(ValidationError):
            self.env["bf.dav.addressbook"].create({"name": "x", "owner_id": self.other.id, "slug": "company"})
        book = self.env["bf.dav.addressbook"].with_user(self.other).create({"name": "Company"})
        self.assertEqual(book.slug, "company-1")

    def test_cards_are_read_by_their_owner_only(self):
        uid = "o-%s" % uuid.uuid4()
        self.call("PUT", self.home() + "personal/%s.vcf" % uid, card(uid, "Mine Only").encode())
        Card = self.env["bf.dav.card"]
        self.assertEqual(Card.with_user(self.user).search([("uid", "=", uid)]).name, "Mine Only")
        self.assertFalse(Card.with_user(self.other).search([("uid", "=", uid)]))
        book = Card.search([("uid", "=", uid)]).book_id
        self.assertEqual(book.with_user(self.user).card_count, 1)
        with self.assertRaises(AccessError):
            Card.with_user(self.user).search([("uid", "=", uid)]).write({"name": "x"})

    # -- Import ----------------------------------------------------------------

    def test_split_keeps_each_card_as_written(self):
        a = "BEGIN:VCARD\r\nVERSION:3.0\r\nUID:a\r\nFN:A\r\nNOTE:long line\r\n  folded\r\nEND:VCARD\r\n"
        b = "begin:vcard\nVERSION:4.0\nUID:b\nFN:B\nend:vcard\n"
        cards = vcard.split_cards("junk\r\n" + a + b + "trailing")
        self.assertEqual(cards[0], a)
        self.assertEqual(cards[1], b.replace("\n", "\r\n"))

    def import_file(self, book, text, user=None):
        wiz = self.env["bf.dav.card.import"].with_user(user or self.user).create(
            {"book_id": book.id, "file": base64.b64encode(text.encode()), "filename": "x.vcf"})
        wiz.action_import()
        return wiz

    def test_import_pours_an_export_into_one_book(self):
        book = self.env["bf.dav.addressbook"].with_user(self.user).create({"name": "Archives"})
        known = "k-%s" % uuid.uuid4()
        text = (card(known, "Known", "TEL:+1 555 0100\r\nX-CUSTOM:kept\r\n") + card("dup-" + known, "Twice")
                + card("dup-" + known, "Twice again")
                + "BEGIN:VCARD\r\nVERSION:3.0\r\nFN:No Uid\r\nEND:VCARD\r\n"
                + "BEGIN:VCARD\r\nVERSION:3.0\r\nUID:nameless\r\nEND:VCARD\r\n")
        wiz = self.import_file(book, text)
        self.assertEqual(sorted(book.card_ids.mapped("name")), ["Known", "No Uid", "Twice"])
        self.assertIn("3", wiz.result)
        kept = book.card_ids.filtered(lambda c: c.uid == known)
        self.assertEqual(kept.vcard, card(known, "Known", "TEL:+1 555 0100\r\nX-CUSTOM:kept\r\n"))
        no_uid = book.card_ids.filtered(lambda c: c.name == "No Uid")
        self.assertTrue(no_uid.uid and ("UID:%s" % no_uid.uid) in no_uid.vcard)
        # Served by CardDAV as stored.
        data = self.call("GET", self.home() + "%s/%s" % (book.slug, kept.href))[2]
        self.assertEqual(data.decode(), kept.vcard)
        # A second import adds nothing.
        self.import_file(book, text)
        self.assertEqual(len(book.card_ids), 3)
        self.assertFalse(self.env["res.partner"].search([("bf_dav_uid", "=", known)]),
                         "imported cards never become company contacts")

    def test_import_into_someone_elses_book_is_refused(self):
        theirs = self.env["bf.dav.addressbook"].with_user(self.user).create({"name": "Theirs"})
        self.assertRefused(lambda: self.import_file(theirs, card("x-%s" % uuid.uuid4()), user=self.other),
                           AccessError, UserError)
        self.assertFalse(theirs.card_ids)

    def test_import_moves_the_sync_token(self):
        book = self.env["bf.dav.addressbook"].with_user(self.user).create({"name": "Tokens"})
        path = self.home() + book.slug + "/"
        body = b'<d:propfind xmlns:d="DAV:"><d:prop><d:sync-token/></d:prop></d:propfind>'
        before = self.call("PROPFIND", path, body, Depth="0")[2]
        self.import_file(book, card("tk-%s" % uuid.uuid4()))
        after = self.call("PROPFIND", path, body, Depth="0")[2]
        self.assertNotEqual(before, after)

    # -- Cas limites ---------------------------------------------------------

    def test_uploaded_file_is_private_and_emptied(self):
        book = self.env["bf.dav.addressbook"].with_user(self.user).create({"name": "Private upload"})
        wiz = self.env["bf.dav.card.import"].with_user(self.user).create(
            {"book_id": book.id, "file": base64.b64encode(card("pv-%s" % uuid.uuid4()).encode()), "filename": "x.vcf"})
        Wiz = self.env["bf.dav.card.import"].with_user(self.other)
        self.assertFalse(Wiz.search([("id", "=", wiz.id)]), "a colleague does not list someone else's upload")
        self.assertRefused(lambda: Wiz.browse(wiz.id).read(["file"]), AccessError)
        # Rewriting someone else's wizard towards one's own book is refused too.
        mine = self.env["bf.dav.addressbook"].with_user(self.other).create({"name": "Catch"})
        self.assertRefused(lambda: Wiz.browse(wiz.id).write({"book_id": mine.id}), AccessError)
        self.assertFalse(self.env["ir.attachment"].sudo().search_count(
            [("res_model", "=", "bf.dav.card.import")]), "the file is never an attachment")
        wiz.action_import()
        self.assertFalse(wiz.file, "nothing of the file stays once imported")
        self.assertEqual(len(book.card_ids), 1)
        self.assertFalse(mine.card_ids)

    def test_token_of_an_earlier_book_at_the_same_address_is_refused(self):
        self.mkcol("again", "Again")
        path = self.home() + "again/"
        body = b'<d:propfind xmlns:d="DAV:"><d:prop><d:sync-token/></d:prop></d:propfind>'
        data = self.call("PROPFIND", path, body, Depth="0")[2]
        old = etree.fromstring(data).find(".//d:sync-token", NS).text
        uid = "ag-%s" % uuid.uuid4()
        self.call("PUT", path + "%s.vcf" % uid, card(uid).encode())
        self.call("DELETE", path)
        self.mkcol("again", "Again")
        sync = ('<d:sync-collection xmlns:d="DAV:"><d:sync-token>%s</d:sync-token><d:sync-level>1</d:sync-level>'
                '<d:prop><d:getetag/></d:prop></d:sync-collection>')
        status, _h, data = self.call("REPORT", path, (sync % old).encode())
        self.assertEqual(status, 403)
        self.assertIn(b"valid-sync-token", data)
        new = etree.fromstring(self.call("PROPFIND", path, body, Depth="0")[2]).find(".//d:sync-token", NS).text
        self.assertEqual(self.call("REPORT", path, (sync % new).encode())[0], 207)
        # The company book and books with no earlier life keep their tokens.
        company = self.home() + "company/"
        tok = etree.fromstring(self.call("PROPFIND", company, body, Depth="0")[2]).find(".//d:sync-token", NS).text
        self.assertEqual(self.call("REPORT", company, (sync % tok).encode())[0], 207)

    def test_import_skips_too_large_and_address_clashes(self):
        book = self.env["bf.dav.addressbook"].with_user(self.user).create({"name": "Limits"})
        clash = "cl-%s" % uuid.uuid4()
        # A card already in the book at the address another card's UID would take.
        self.env["bf.dav.card"].sudo().create({"book_id": book.id, "uid": "other-" + clash, "href": clash + ".vcf",
                                               "name": "Other", "vcard": card("other-" + clash)})
        big = card("big-%s" % uuid.uuid4(), "Big", "PHOTO;ENCODING=b;TYPE=JPEG:%s\r\n" % ("A" * (2 * 1024 * 1024)))
        fine = "fi-%s" % uuid.uuid4()
        dup = "du-%s" % uuid.uuid4()
        wiz = self.import_file(book, card(clash) + big + card(fine) + card(dup) + card(dup, "Again"))
        self.assertEqual(sorted(book.card_ids.mapped("uid")), sorted(["other-" + clash, fine, dup]))
        self.assertTrue(wiz.result.startswith("2 "), wiz.result)
        self.assertIn("1 ", wiz.result.split(",")[1], "the address clash counts as already there")
        self.assertIn("1 ", wiz.result.split(",")[2], "a card twice in the file is counted apart")

    def test_uid_goes_after_version(self):
        text = "BEGIN:VCARD\r\nVERSION:4.0\r\nFN:X\r\nEND:VCARD\r\n"
        self.assertEqual(vcard.with_uid(text, "u1"), "BEGIN:VCARD\r\nVERSION:4.0\r\nUID:u1\r\nFN:X\r\nEND:VCARD\r\n")
        self.assertEqual(vcard.with_uid("BEGIN:VCARD\r\nFN:X\r\nVERSION:3.0\r\nEND:VCARD\r\n", "u2"),
                         "BEGIN:VCARD\r\nUID:u2\r\nFN:X\r\nVERSION:3.0\r\nEND:VCARD\r\n")

    def test_batch_of_same_name_gets_distinct_addresses(self):
        books = self.env["bf.dav.addressbook"].with_user(self.other).create([{"name": "Twin"}, {"name": "Twin"}])
        self.assertEqual(sorted(books.mapped("slug")), ["twin", "twin-2"])
        books[0].write({"birth_token": 10 ** 9})
        self.assertNotEqual(books[0].birth_token, 10 ** 9, "the birth position is not set by hand")

    def test_birth_position_not_forged_through_the_context(self):
        book = self.env["bf.dav.addressbook"].with_user(self.other).create({"name": "Forge"})
        born = book.birth_token
        book.with_context(bf_dav_birth=True).write({"birth_token": 10 ** 9})
        self.assertEqual(book.birth_token, born, "a client may send the context key: it is not enough")


@tagged("post_install", "-at_install")
class TestSharedAddressbooks(DavCase):
    """A private book opened to a colleague."""

    def setUp(self):
        super().setUp()
        self.third = self.env["res.users"].with_context(no_reset_password=True).create({
            "name": "Dav Third", "login": "dav.third@example.com",
            "groups_id": [(6, 0, [self.env.ref("base.group_user").id])]})
        self.book = self.env["bf.dav.addressbook"].with_user(self.user).create({"name": "Loisirs"})
        self.uid1 = "g-%s" % uuid.uuid4()
        self.call("PUT", "/dav/addressbooks/%d/loisirs/%s.vcf" % (self.user.id, self.uid1), card(self.uid1).encode())

    def share(self, level="read", grantee=None):
        return self.env["bf.dav.addressbook.share"].with_user(self.user).create(
            {"book_id": self.book.id, "grantee_id": (grantee or self.other).id, "level": level})

    def shared_path(self, name="", user=None):
        return "/dav/addressbooks/%d/s-%d/%s" % ((user or self.other).id, self.book.id, name)

    def listed(self, user):
        data = self.call("PROPFIND", "/dav/addressbooks/%d/" % user.id, b"", user=user, Depth="1")[2]
        return {h.text for h in etree.fromstring(data).iterfind(".//d:response/d:href", NS)}

    def test_not_shared_is_invisible(self):
        self.assertNotIn(self.shared_path(), self.listed(self.other))
        self.assertEqual(self.call("GET", self.shared_path(self.uid1 + ".vcf"), user=self.other)[0], 404)
        self.assertFalse(self.env["bf.dav.addressbook"].with_user(self.other).search([("id", "=", self.book.id)]))

    def test_read_share_serves_but_refuses_writes(self):
        self.share("read")
        self.assertIn(self.shared_path(), self.listed(self.other))
        status, _h, data = self.call("GET", self.shared_path(self.uid1 + ".vcf"), user=self.other)
        self.assertEqual(status, 200)
        self.assertEqual(data.decode(), card(self.uid1))
        name = etree.fromstring(self.call("PROPFIND", self.shared_path(), b"", user=self.other, Depth="0")[2]
                                ).find(".//d:displayname", NS).text
        self.assertEqual(name, "Loisirs (Dav Owner)")
        new = "n-%s" % uuid.uuid4()
        self.assertEqual(self.call("PUT", self.shared_path(new + ".vcf"), card(new).encode(), user=self.other)[0], 403)
        self.assertEqual(self.call("DELETE", self.shared_path(self.uid1 + ".vcf"), user=self.other)[0], 403)
        self.assertEqual(len(self.book.card_ids), 1)
        # Readable in Odoo too, but not changeable.
        Card = self.env["bf.dav.card"].with_user(self.other)
        self.assertEqual(Card.search([("book_id", "=", self.book.id)]).uid, self.uid1)
        self.assertRaises(AccessError, self.book.with_user(self.other).write, {"name": "Mine now"})
        self.assertFalse(self.book.with_user(self.other).is_mine)
        self.assertTrue(self.book.with_user(self.other).dav_url.endswith("/s-%d/" % self.book.id))

    def test_edit_share_writes_into_the_owners_book(self):
        self.share("edit")
        new = "e-%s" % uuid.uuid4()
        self.assertEqual(self.call("PUT", self.shared_path(new + ".vcf"), card(new).encode(), user=self.other)[0], 201)
        self.assertIn(new, self.book.card_ids.mapped("uid"))
        own = self.call("GET", "/dav/addressbooks/%d/loisirs/%s.vcf" % (self.user.id, new))
        self.assertEqual(own[0], 200, "the owner's devices see the colleague's card")
        self.assertEqual(self.call("DELETE", self.shared_path(new + ".vcf"), user=self.other)[0], 204)
        # Never the book itself: no deletion, no renaming.
        self.assertEqual(self.call("DELETE", self.shared_path(), user=self.other)[0], 403)
        self.assertTrue(self.book.active)
        patch = (b'<d:propertyupdate xmlns:d="DAV:"><d:set><d:prop><d:displayname>Hijack</d:displayname>'
                 b'</d:prop></d:set></d:propertyupdate>')
        self.call("PROPPATCH", self.shared_path(), patch, user=self.other)
        self.assertEqual(self.book.name, "Loisirs")

    def test_only_the_owner_shares(self):
        Share = self.env["bf.dav.addressbook.share"]
        self.assertRefused(lambda: Share.with_user(self.other).create(
            {"book_id": self.book.id, "grantee_id": self.third.id, "level": "edit"}), AccessError)
        share = self.share("read")
        self.assertRefused(lambda: share.with_user(self.other).write({"level": "edit"}), AccessError)
        self.assertRefused(lambda: share.with_user(self.third).read(["level"]), AccessError)
        self.assertEqual(share.with_user(self.other).read(["level"])[0]["level"], "read",
                         "the colleague sees what they were given")
        company = self.env["bf.dav.addressbook"].search([("kind", "=", "company")])
        self.assertRefused(lambda: Share.create({"book_id": company.id, "grantee_id": self.other.id}), ValidationError)
        self.assertRefused(lambda: Share.create({"book_id": self.book.id, "grantee_id": self.user.id}), ValidationError)

    def test_revoking_takes_the_book_away(self):
        share = self.share("edit")
        self.assertIn(self.shared_path(), self.listed(self.other))
        share.write({"active": False})
        self.assertNotIn(self.shared_path(), self.listed(self.other))
        self.assertEqual(self.call("GET", self.shared_path(self.uid1 + ".vcf"), user=self.other)[0], 404)
        share.write({"active": True})
        self.book.with_user(self.user).write({"active": False})
        self.assertNotIn(self.shared_path(), self.listed(self.other), "an archived book is not served to anyone")

    def test_share_moves_the_token(self):
        body = b'<d:propfind xmlns:d="DAV:"><d:prop><d:sync-token/></d:prop></d:propfind>'
        before = self.call("PROPFIND", "/dav/addressbooks/%d/loisirs/" % self.user.id, body, Depth="0")[2]
        self.share("read")
        after = self.call("PROPFIND", "/dav/addressbooks/%d/loisirs/" % self.user.id, body, Depth="0")[2]
        self.assertNotEqual(before, after)

    # -- Cas limites du partage ---------------------------------------------

    def test_refused_records_are_not_named(self):
        # Odoo quotes display names in its access errors (debug mode).
        # Whatever the language of who reads: the number of the record, never its name.
        as_other = self.env(user=self.other.id, su=True)
        shown = self.book.with_env(as_other).display_name
        self.assertIn(str(self.book.id), shown)
        self.assertNotIn("Loisirs", shown)
        card_rec = self.book.card_ids[:1]
        self.assertNotIn("Someone", card_rec.with_env(as_other).display_name)
        self.assertIn(str(card_rec.id), card_rec.display_name)
        self.assertNotIn("Someone", card_rec.display_name)
        self.share("read")
        self.book.invalidate_recordset(["display_name"])
        self.assertEqual(self.book.with_env(self.env(user=self.other.id, su=True)).display_name, "Loisirs")

    def test_archived_book_is_unreadable_to_the_colleague(self):
        self.share("read")
        self.book.with_user(self.user).write({"active": False})
        Book = self.env["bf.dav.addressbook"].with_user(self.other).with_context(active_test=False)
        self.assertFalse(Book.search([("id", "=", self.book.id)]))
        self.assertFalse(self.env["bf.dav.card"].with_user(self.other).search([("book_id", "=", self.book.id)]))
        self.assertTrue(self.env["bf.dav.card"].with_user(self.user).search([("book_id", "=", self.book.id)]),
                        "the owner still reads it")

    def test_archived_owner_shares_nothing(self):
        self.share("edit")
        self.user.write({"active": False})
        self.assertNotIn(self.shared_path(), self.listed(self.other))
        self.assertEqual(self.call("GET", self.shared_path(self.uid1 + ".vcf"), user=self.other)[0], 404)
        self.assertFalse(self.env["bf.dav.card"].with_user(self.other).search([("book_id", "=", self.book.id)]))

    def test_admin_sees_the_owners_address(self):
        admin = self.env.ref("base.user_admin")
        url = self.book.with_user(admin).dav_url
        self.assertTrue(url.endswith("/dav/addressbooks/%d/loisirs/" % self.user.id), url)

    def test_new_owner_loses_their_share(self):
        share = self.share("edit")
        self.book.with_user(self.env.ref("base.user_admin")).write({"owner_id": self.other.id})
        self.assertFalse(share.exists())
        hits = [h for h in self.listed(self.other) if h.endswith("/loisirs/") or "/s-%d/" % self.book.id in h]
        self.assertEqual(len(hits), 1, hits)

    def assertRefused(self, fn, *errors):
        try:
            with self.env.cr.savepoint():
                fn()
        except errors:
            return
        self.fail("not refused")
