# Part of bf_dav_server. See LICENSE file for full copyright and licensing details.
from odoo import _, api, fields, models
from odoo.exceptions import AccessError, ValidationError


class BfDavAddressbookShare(models.Model):
    """A private address book opened to a colleague, in read or read-write.

    The colleague's apps list it in their own home under ``s-<id>``; only the
    owner shares, renames or archives the book."""

    _name = "bf.dav.addressbook.share"
    _description = "Address book shared with a colleague"
    _order = "book_id, id"

    book_id = fields.Many2one("bf.dav.addressbook", string="Address book", required=True,
                              ondelete="cascade", index=True, domain=[("kind", "=", "personal")])
    grantee_id = fields.Many2one("res.users", string="Colleague", required=True, ondelete="cascade",
                                 index=True, domain=[("share", "=", False)])
    level = fields.Selection([("read", "Read"), ("edit", "Read and write")], required=True, default="read")
    active = fields.Boolean(default=True)

    _sql_constraints = [
        ("book_grantee_uniq", "unique (book_id, grantee_id)", "This book is already shared with this person."),
    ]

    @api.constrains("book_id", "grantee_id")
    def _check_grantee(self):
        for share in self:
            if share.book_id.kind != "personal":
                raise ValidationError(_("Only a private address book is shared."))
            if share.grantee_id == share.book_id.owner_id:
                raise ValidationError(_("The book's owner already has it."))
            if share.grantee_id.share:
                raise ValidationError(_("A book is shared with internal users only."))

    def _bf_dav_touch(self):
        # The colleague's collection list changes, and so does the book's
        # token: their apps notice it on the next sync.
        self.env["bf.dav.change"]._record([s.book_id._bf_dav_key() for s in self], "", "")

    def _check_owner_shares(self):
        """Only the owner of a book shares it, an administrator included: a
        share is how a card is read, and since 18.0.1.7.0 an administrator
        reads only the cards shared with them. Superuser mode excepted."""
        if self.env.su:
            return
        if any(share.book_id.sudo().owner_id != self.env.user for share in self):
            raise AccessError(_("Only the owner of an address book shares it."))

    @api.model_create_multi
    def create(self, vals_list):
        shares = super().create(vals_list)
        shares._check_owner_shares()
        shares._bf_dav_touch()
        return shares

    def write(self, vals):
        if "book_id" in vals:
            vals = {k: v for k, v in vals.items() if k != "book_id"}
        self._check_owner_shares()
        res = super().write(vals)
        self._bf_dav_touch()
        return res

    def unlink(self):
        self._check_owner_shares()
        self._bf_dav_touch()
        return super().unlink()
