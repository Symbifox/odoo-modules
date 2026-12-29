"""L'assistant d'envoi ouvert depuis une fiche : il la garde et s'en sert.

Ouvert depuis n'importe quelle fiche à fil (``active_model`` et ``active_id``
dans le contexte : un bouton « Envoyer de façon sécurisée », le menu Action
d'un contact), l'assistant :

* garde la fiche comme origine du transfert, qui en rapporte chaque étape au
  fil (voir ``models/secure_transfer_origin.py``) ;
* propose les pièces jointes de la fiche, à cocher. Elles partent en COPIE :
  l'original reste sur la fiche. C'est l'inverse des fichiers téléversés dans
  l'assistant, que ``_drop_attachments`` efface d'Odoo après l'envoi ;
* pré-remplit l'objet d'une référence neutre (« Votre dossier #1234 »). L'objet
  voyage en clair dans le courriel : ni le nom de la fiche ni celui du client
  n'y entrent.

⚠ L'origine et les pièces cochées arrivent du navigateur, et un transitoire
s'écrit par RPC : tout est revérifié à l'envoi, avec les droits de l'usager
(``_origin_check``). Une fiche qu'il ne peut pas lire, ou une pièce qui n'est
pas celle de la fiche, est refusée plutôt qu'envoyée.
"""
from odoo import _, api, fields, models
from odoo.exceptions import UserError

from ..models.secure_transfer_origin import origin_model_ok


class SecureSendWizard(models.TransientModel):
    _inherit = "secure.transfer.send.wizard"

    origin_model = fields.Char(string="Origin model", readonly=True)
    # Un entier, pas un `Many2oneReference` : le domaine des pièces à cocher
    # le lit dans le navigateur, où une référence vaut un objet
    # ({resId, displayName}) et fait lever la recherche (`int()` d'un dict).
    origin_res_id = fields.Integer(string="Origin record ID", readonly=True)
    origin_label = fields.Char(string="Sent from", compute="_compute_origin_label")
    origin_attachment_ids = fields.Many2many(
        "ir.attachment",
        "st_send_wizard_origin_attachment_rel",
        "wizard_id",
        "attachment_id",
        string="Files of the record",
        domain="[('res_model', '=', origin_model), ('res_id', '=', origin_res_id), "
               "('res_field', '=', False), ('type', '=', 'binary')]",
        help="Files already attached to the record. A copy leaves with the "
             "transfer; the file stays on the record.",
    )
    origin_attachment_count = fields.Integer(compute="_compute_origin_label")

    @api.depends("origin_model", "origin_res_id")
    def _compute_origin_label(self):
        Attachment = self.env["ir.attachment"]
        for wizard in self:
            record = wizard._origin_record()
            if not record:
                wizard.origin_label = False
                wizard.origin_attachment_count = 0
                continue
            # Le nom de la fiche seulement : celui du modèle (`ir.model`) n'est
            # pas toujours traduit (« Task » en fr_CA).
            wizard.origin_label = record.display_name
            wizard.origin_attachment_count = Attachment.search_count(
                wizard._origin_attachment_domain())

    # ------------------------------------------------------------------ origin
    def _origin_attachment_domain(self):
        self.ensure_one()
        return [
            ("res_model", "=", self.origin_model),
            ("res_id", "=", self.origin_res_id),
            ("res_field", "=", False),
            ("type", "=", "binary"),
        ]

    @api.model
    def _origin_can_post(self, record):
        """Le droit d'écrire au fil de ``record``, comme Odoo l'exige pour y
        poster (`_mail_post_access`, « write » par défaut ; « read » pour une
        tâche). Sans lui, l'envoi part comme avant, sans origine : un usager
        qui lit un contact sans pouvoir le modifier peut encore lui envoyer."""
        mode = getattr(type(record), "_mail_post_access", "write")
        return record.has_access(mode)

    @api.model
    def _origin_from_context(self):
        """La fiche d'où l'assistant est ouvert, lisible par l'usager, ou
        None. Une sélection de plusieurs fiches n'a pas d'origine unique."""
        ctx = self.env.context
        model, res_id = ctx.get("active_model"), ctx.get("active_id")
        ids = ctx.get("active_ids") or []
        if not res_id or len(ids) > 1 or not origin_model_ok(self.env, model):
            return None
        record = self.env[model].browse(res_id).exists()
        if not record or not record.has_access("read") \
                or not self._origin_can_post(record):
            return None
        return record

    def _origin_record(self):
        """La fiche d'origine, avec les droits de l'usager, ou None."""
        self.ensure_one()
        if not self.origin_res_id or not origin_model_ok(self.env, self.origin_model):
            return None
        record = self.env[self.origin_model].browse(self.origin_res_id).exists()
        if not record or not record.has_access("read"):
            return None
        return record

    @api.model
    def _origin_reference(self, record):
        """La référence neutre de ``record`` pour l'objet du courriel, ou
        False. Un module qui numérote ses fiches la remplace par son numéro.

        Un contact n'est pas un dossier : l'envoi depuis un contact garde un
        objet vide, comme avant."""
        if record._name == "res.partner":
            return False
        return f"#{record.id}"

    @api.model
    def default_get(self, fields_list):
        res = super().default_get(fields_list)
        record = self._origin_from_context()
        if record:
            res["origin_model"] = record._name
            res["origin_res_id"] = record.id
            reference = self._origin_reference(record)
            if reference and not res.get("subject"):
                res["subject"] = _("Your file %s", reference)
        return res

    def _origin_check(self):
        """À l'envoi, avec les droits de l'usager : la fiche existe, il peut
        la lire, et chaque pièce cochée est bien l'une des siennes."""
        self.ensure_one()
        attachments = self.origin_attachment_ids
        if not self.origin_model and not self.origin_res_id:
            if attachments:
                raise UserError(_(
                    "These files do not belong to the record of this send."))
            return
        if not origin_model_ok(self.env, self.origin_model):
            raise UserError(_("This send cannot be attached to that kind of record."))
        record = self.env[self.origin_model].browse(self.origin_res_id).exists()
        if not record:
            raise UserError(_("The record this send comes from no longer exists."))
        record.check_access("read")
        record.check_access(getattr(type(record), "_mail_post_access", "write"))
        for attachment in attachments:
            # `check`, pas `check_access` : en Odoo 18, le second ne vérifie
            # rien sur une pièce jointe ; le premier lit les
            # droits sur la fiche à laquelle elle est attachée.
            attachment.check("read")
            if (attachment.res_model, attachment.res_id) != (record._name, record.id) \
                    or attachment.res_field:
                raise UserError(_(
                    "The file “%s” does not belong to the record of this send.",
                    attachment.name))

    def _compose(self, keep_draft=False):
        self._origin_check()
        return super()._compose(keep_draft=keep_draft)

    def _has_files(self):
        return super()._has_files() or bool(self.origin_attachment_ids)

    def _file_fields(self):
        return super()._file_fields() + ["origin_attachment_ids"]

    def _collect_attachments(self):
        """Les fichiers de l'assistant, puis les pièces cochées de la fiche :
        les mêmes contrôles de taille, sur le TOTAL des deux."""
        out = super()._collect_attachments()
        attachments = self.origin_attachment_ids
        if not attachments:
            return out
        ceiling = self.env["secure.transfer"]._backend_max_upload_bytes()
        total = sum(att.file_size or 0 for att in self.attachment_ids | attachments)
        if total > ceiling:
            raise UserError(_(
                "The attached files total %(total).1f MB; this screen "
                "accepts %(max)s at most. For a larger send, use the "
                "public send page (direct upload to storage).",
                total=total / (1024 * 1024), max=ceiling // (1024 * 1024)))
        for att in attachments:
            data = att.raw or b""
            if not data:
                raise UserError(_(
                    "The file \"%s\" is empty or unreadable.", att.name or "?"))
            out.append((att.name or "fichier", data))
        if sum(len(d) for _n, d in out) > ceiling:
            raise UserError(_(
                "The attached files exceed this screen's %s MB limit.",
                ceiling // (1024 * 1024)))
        return out

    def _transfer_vals(self, vals):
        vals = super()._transfer_vals(vals)
        if self.origin_model and self.origin_res_id:
            vals["origin_model"] = self.origin_model
            vals["origin_res_id"] = self.origin_res_id
        return vals
