from odoo import fields, models


class SecureTransferFile(models.Model):
    _inherit = "secure.transfer.file"

    # Ce que le pont a fait de ce fichier, au moment où il est entré dans un
    # transfert dont le mandat est protégé. Vide : le pont ne l'a pas vu, et
    # `secure.transfer._activate` refuse alors d'envoyer sous un mandat protégé.
    bf_doc_state = fields.Selection(
        [
            ("protected", "Protected with the mandate's password"),
            ("not_required", "Not protected (the document type asks for nothing)"),
            ("encrypted", "Already encrypted (left as it is)"),
            ("signed", "Signed PDF (left as it is)"),
            ("not_pdf", "Not a PDF (left as it is)"),
        ],
        string="Document protection",
        readonly=True,
        copy=False,
    )
    bf_doc_project_id = fields.Many2one(
        "project.project", string="Protected under the mandate", readonly=True, copy=False
    )
    bf_doc_type_id = fields.Many2one(
        "bf.document.protection.type", string="Protected as", readonly=True, copy=False
    )
    # Une empreinte du mot de passe (HMAC sur le secret de la base), jamais le
    # mot de passe : elle dit à l'envoi si le fichier a été chiffré au mot de
    # passe COURANT du mandat.
    bf_doc_password_digest = fields.Char(readonly=True, copy=False, groups="base.group_system")

    _BF_DOC_FIELDS = ("bf_doc_state", "bf_doc_project_id", "bf_doc_type_id", "bf_doc_password_digest")

    def _copy_to(self, transfer):
        """Le jumeau d'un envoi fendu porte les mêmes octets : il porte donc
        aussi ce que le pont en sait."""
        twin = super()._copy_to(transfer)
        src = self.sudo()
        twin.sudo().write(
            {
                name: (src[name].id if src._fields[name].type == "many2one" else src[name])
                for name in self._BF_DOC_FIELDS
            }
        )
        return twin
