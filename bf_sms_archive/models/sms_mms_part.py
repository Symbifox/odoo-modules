import logging

from odoo import _, api, fields, models
from odoo.exceptions import AccessError

from .sms_societe import refuser_la_societe

_logger = logging.getLogger(__name__)


class SmsArchiveMmsPart(models.Model):
    _name = "sms.archive.mms.part"
    _description = "MMS attachment"
    _order = "sequence, id"

    message_id = fields.Many2one(
        comodel_name="sms.archive.message",
        string="Message",
        required=True,
        ondelete="cascade",
        index=True,
    )
    sequence = fields.Integer(
        string="Sequence",
        default=0,
    )
    content_type = fields.Char(
        string="MIME type",
    )
    filename = fields.Char(
        string="Filename",
    )
    attachment_id = fields.Many2one(
        comodel_name="ir.attachment",
        string="File",
        ondelete="cascade",
    )
    text_content = fields.Text(
        string="Text content",
        help="For text/plain parts",
    )
    owner_id = fields.Many2one(
        related="message_id.owner_id",
        store=True,
        index=True,
        string="Owner",
    )
    # La société : celle du message (règle multi-sociétés).
    company_id = fields.Many2one(
        related="message_id.company_id",
        store=True,
        index=True,
        string="Company",
    )

    is_image = fields.Boolean(
        compute="_compute_is_image",
        store=True,
    )

    @api.model_create_multi
    def create(self, vals_list):
        """Hors superutilisateur, une pièce ne s'ajoute qu'à SES
        messages (l'import de sa propre sauvegarde). La règle de création ouvre
        les messages de la ligne partagée : B glissait une image dans un MMS de
        A. L'écriture, elle, est retirée de l'ACL des usagers.

        La société suit le message ; elle ne se donne pas."""
        refuser_la_societe(self, vals_list)
        if not self.env.su:
            ids = {vals.get("message_id") for vals in vals_list}
            messages = self.env["sms.archive.message"].sudo().browse(
                [i for i in ids if i]).exists()
            if len(messages) != len(ids) or messages.owner_id != self.env.user:
                raise AccessError(_("An MMS part can only be added to "
                                    "your own messages."))
        return super().create(vals_list)

    def write(self, vals):
        # La société suit le message, même pour un gestionnaire
        # (seul à avoir l'écriture des pièces) ; elle se change sur la ligne.
        refuser_la_societe(self, [vals])
        return super().write(vals)

    @api.depends("content_type")
    def _compute_is_image(self):
        for part in self:
            part.is_image = (part.content_type or "").startswith("image/")

    @api.model
    def _ingest_parts(self, message_id, parts):
        """Create MMS parts (and binary attachments) for a message.

        ``parts`` is a list of dicts: {content_type, filename?, data_b64?, text?, sequence?}.
        - text/plain parts may use ``text`` instead of ``data_b64``.
        - Binary parts (image/video/audio) use ``data_b64`` and create an ir.attachment.
        Failures on individual parts are logged but do not abort the whole batch.
        """
        Attachment = self.env["ir.attachment"].sudo()
        created = 0
        for idx, part_data in enumerate(parts or []):
            try:
                content_type = (part_data.get("content_type") or "").strip()
                filename = part_data.get("filename") or f"part-{idx}"
                sequence = part_data.get("sequence", idx)
                text_blob = part_data.get("text")
                data_b64 = part_data.get("data_b64")

                if content_type.startswith("text/") and text_blob is not None and not data_b64:
                    # Text part: store inline, no attachment
                    self.sudo().create({
                        "message_id": message_id,
                        "content_type": content_type,
                        "filename": filename,
                        "text_content": text_blob,
                        "sequence": sequence,
                    })
                    created += 1
                    continue

                if not data_b64:
                    _logger.warning("MMS part %s missing data_b64 (ct=%s)", idx, content_type)
                    continue

                att = Attachment.create({
                    "name": filename,
                    "type": "binary",
                    "datas": data_b64,
                    "mimetype": content_type or "application/octet-stream",
                    "res_model": "sms.archive.mms.part",
                    "res_id": 0,
                })
                part = self.sudo().create({
                    "message_id": message_id,
                    "content_type": content_type,
                    "filename": filename,
                    "attachment_id": att.id,
                    "sequence": sequence,
                })
                att.write({"res_id": part.id})
                created += 1
            except Exception:
                _logger.warning(
                    "Failed to ingest MMS part %s for message %s",
                    part_data.get("filename"), message_id, exc_info=True,
                )
        return created
