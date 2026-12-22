# -*- coding: utf-8 -*-
from odoo import fields, models


class BfZohoLink(models.Model):
    _inherit = "bf.zoho.link"

    app = fields.Selection(selection_add=[("books", "Zoho Books")], ondelete={"books": "cascade"})


class BfZohoImport(models.Model):
    _inherit = "bf.zoho.import"

    app = fields.Selection(selection_add=[("books", "Zoho Books")], ondelete={"books": "cascade"})
    books_post = fields.Boolean(
        string="Post entries",
        help="Off (recommended): invoices, bills, payments and entries are created as drafts, and "
             "whoever keeps the books confirms them. On: the documents Zoho Books has issued are "
             "posted and payments are matched to their invoices; drafts and documents awaiting "
             "approval in Zoho Books stay drafts.")

    def _groupes_requis(self):
        if self.app == "books":
            # Plan comptable, journaux, pièces : le rôle de conseiller.
            return ["account.group_account_manager"]
        return super()._groupes_requis()

    def _champs_apercu(self):
        return super()._champs_apercu() | {"books_post"}

    def _engine_class(self):
        if self.app == "books":
            from ..services.books import BooksEngine
            return BooksEngine
        return super()._engine_class()
