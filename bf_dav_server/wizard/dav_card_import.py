# Part of bf_dav_server. See LICENSE file for full copyright and licensing details.
import base64
import hashlib

from odoo import _, api, fields, models
from odoo.exceptions import UserError

from ..dav import vcard as V
from ..models.calendar_event import href_for_uid


class BfDavCardImport(models.TransientModel):
    """Pours a .vcf export (Nextcloud, Google, Apple, a phone) into one of the
    user's own address books. Cards are kept as exported: they are not
    contacts of the company and nobody else reads them.

    The uploaded file is private to its uploader (record rule) and emptied as
    soon as it is imported: it would otherwise sit in the database, contacts
    and photos included, until the transient records are vacuumed."""

    _name = "bf.dav.card.import"
    _description = "Import contacts into an address book"

    book_id = fields.Many2one(
        "bf.dav.addressbook", string="Address book", required=True, ondelete="cascade",
        domain="[('kind', '=', 'personal'), ('owner_id', '=', uid)]")
    file = fields.Binary("vCard file (.vcf)", attachment=False)
    filename = fields.Char()
    result = fields.Text(readonly=True)

    def action_import(self):
        self.ensure_one()
        if not self.file:
            raise UserError(_("Choose a vCard file (.vcf) to import."))
        raw = base64.b64decode(self.file)
        try:
            text = raw.decode("utf-8-sig")
        except UnicodeDecodeError as exc:
            raise UserError(_("The file is not UTF-8 text: export it again as vCard.")) from exc
        result = self._bf_dav_import(self.book_id, text)
        # Nothing of the file stays behind once its cards are in the book.
        self.write({"file": False, "filename": False, "result": result})
        return {
            "type": "ir.actions.act_window",
            "res_model": self._name,
            "res_id": self.id,
            "view_mode": "form",
            "target": "new",
            "name": _("Import contacts"),
        }

    @api.model
    def _bf_dav_import(self, book, text):
        """Pours ``text`` (a .vcf export) into ``book``, which must be one of
        the current user's own books. Stores nothing but the cards."""
        if book.kind != "personal" or book.owner_id != self.env.user:
            raise UserError(_("Contacts are imported into one of your own address books only."))
        blocks = V.split_cards(text)
        if not blocks:
            raise UserError(_("No vCard found in this file."))
        Card = self.env["bf.dav.card"].sudo()
        existing = Card.search_read([("book_id", "=", book.id)], ["uid", "href"])
        uids = {c["uid"] for c in existing}
        hrefs = {c["href"] for c in existing}
        seen = set()
        vals_list, already, twice, refused = [], 0, 0, 0
        for block in blocks:
            if len(block.encode("utf-8")) > V.MAX_VCF_BYTES:
                # A card the server would refuse from an app is not imported either.
                refused += 1
                continue
            try:
                card = V.parse_card(block)
            except V.VcardError as err:
                if str(err) != "card without UID":
                    refused += 1
                    continue
                # Drawn from the card itself: importing the same file again
                # finds it instead of adding it a second time.
                digest = hashlib.sha1(block.encode("utf-8")).hexdigest()
                block = V.with_uid(block, "bf-import-%s" % digest)
                try:
                    card = V.parse_card(block)
                except V.VcardError:
                    refused += 1
                    continue
            href = href_for_uid(card.uid, ".vcf")
            if card.uid in seen:
                twice += 1
                continue
            seen.add(card.uid)
            if card.uid in uids or href in hrefs:
                already += 1
                continue
            hrefs.add(href)
            vals_list.append({"book_id": book.id, "uid": card.uid, "href": href,
                              "name": V.display_name(card), "vcard": block})
        Card.create(vals_list)
        return _("%(new)s added, %(already)s already in the book, %(twice)s repeated in the file, "
                 "%(refused)s unreadable (no name, too large, or not a vCard).",
                 new=len(vals_list), already=already, twice=twice, refused=refused)

    @api.model
    def _bf_dav_import_text(self, book, text):
        """Same import from a script (the Nextcloud books), as the book's
        owner, without storing the text anywhere."""
        return self.with_user(book.owner_id)._bf_dav_import(book.with_user(book.owner_id), text)
