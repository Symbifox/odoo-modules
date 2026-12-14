"""Une ligne qui devient partagée (ou redevient à un seul) : le nom des fils suit.

Le nom tiré d'un carnet PERSONNEL
s'efface DÈS que des collègues peuvent lire le fil, sans attendre que sa carte
change ; et une ligne redevenue à un seul permet de nommer de nouveau depuis
les carnets. Qui lit un fil se décide sur la ligne (``user_ids``,
``owner_id``), sur le fil (``line_id``, ``is_hidden``, ``owner_id``) et par la
suppression d'une ligne (``line_id`` remis à vide en SQL, sans ``write``).
"""

from odoo import models


class SmsArchiveLine(models.Model):
    _inherit = "sms.archive.line"

    def write(self, vals):
        res = super().write(vals)
        if {"user_ids", "owner_id"} & set(vals):
            self.env["sms.archive.thread"]._bf_sms_dav_readers_changed(
                [("line_id", "in", self.ids)])
        return res

    def unlink(self):
        fils = self.env["sms.archive.thread"].sudo().with_context(active_test=False).search(
            [("line_id", "in", self.ids)])
        res = super().unlink()
        if fils:
            self.env["sms.archive.thread"]._bf_sms_dav_readers_changed(
                [("id", "in", fils.ids)])
        return res
