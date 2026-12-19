from odoo import api, fields, models
from odoo.exceptions import UserError
from odoo.tools import email_normalize

MANDATE_SOURCES = ("project.project", "project.task")


class SecureSendWizard(models.TransientModel):
    _inherit = "secure.transfer.send.wizard"

    bf_doc_project_id = fields.Many2one(
        "project.project",
        string="Mandate",
        help="The project this transfer is sent for. When its documents are "
        "protected, the PDFs leave encrypted with its password.",
    )
    # Le mandat de la fiche d'où l'assistant a été ouvert : vider le champ
    # Mandat ne doit pas faire partir en clair l'envoi d'un mandat protégé.
    bf_doc_origin_project_id = fields.Many2one("project.project", readonly=True)
    bf_doc_protected = fields.Boolean(compute="_compute_bf_doc_protected")

    @api.depends("bf_doc_project_id")
    def _compute_bf_doc_protected(self):
        for wizard in self:
            wizard.bf_doc_protected = bool(wizard.sudo().bf_doc_project_id.bf_doc_protected)

    @api.model
    def default_get(self, fields_list):
        res = super().default_get(fields_list)
        ctx = self.env.context
        if ctx.get("active_model") in MANDATE_SOURCES and ctx.get("active_id"):
            record = self.env[ctx["active_model"]].browse(ctx["active_id"]).exists()
            if record:
                mandate = self.env["bf.document.protection"]._mandate_of(record)
                if mandate:
                    res.setdefault("bf_doc_project_id", mandate.id)
                    res["bf_doc_origin_project_id"] = mandate.id
                partner = record.partner_id or mandate.partner_id
                if partner and email_normalize(partner.email or ""):
                    res.setdefault("partner_ids", [(6, 0, partner.ids)])
        return res

    def _bf_doc_attachment_mandates(self):
        """Les mandats des fiches auxquelles les fichiers choisis sont
        attachés (un fichier téléversé dans l'assistant n'en a aucun). Les
        pièces cochées de la fiche d'origine en sont : une pièce d'une tâche
        d'un autre mandat protégé ne part pas sous le mot de passe de
        celui-ci."""
        mandates = self.env["project.project"].sudo()
        Protection = self.env["bf.document.protection"]
        chosen = self.attachment_ids | self.origin_attachment_ids
        for attachment in chosen.sudo():
            if attachment.res_model in MANDATE_SOURCES and attachment.res_id:
                record = self.env[attachment.res_model].sudo().browse(attachment.res_id).exists()
                if record:
                    mandates |= Protection._mandate_of(record)
        return mandates

    def _bf_doc_check(self):
        """La règle du module, appliquée à l'envoi : dans le doute, refuser
        plutôt que livrer en clair."""
        self.ensure_one()
        mandate = self.bf_doc_project_id
        if mandate:
            # Le champ se choisit dans la liste de l'usager ; par RPC, il se
            # remplit de n'importe quel id. Les droits de l'usager décident.
            mandate.check_access("read")
        mandate = mandate.sudo()
        origin = self.sudo().bf_doc_origin_project_id
        # Ni vidé, ni remplacé : un autre mandat (protégé ou non) ferait
        # partir les PDF de celui-ci sous un autre mot de passe, ou en clair.
        if origin.bf_doc_protected and mandate != origin:
            raise UserError(
                self.env._(
                    "This send comes from the protected mandate “%s”: choose "
                    "its mandate, so that its PDFs leave protected.",
                    origin.display_name,
                )
            )
        others = self._bf_doc_attachment_mandates() - mandate
        if others and (mandate.bf_doc_protected or any(others.mapped("bf_doc_protected"))):
            raise UserError(
                self.env._(
                    "These files do not all belong to the mandate of this send. "
                    "Send them one mandate at a time."
                )
            )

    def action_send(self):
        self._bf_doc_check()
        return super().action_send()

    def _transfer_vals(self, vals):
        vals = super()._transfer_vals(vals)
        vals["bf_doc_project_id"] = self.bf_doc_project_id.id or False
        return vals
