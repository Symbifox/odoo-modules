import base64

from odoo import models
from odoo.exceptions import UserError

# Fields of an attachment that make it the proof it is.
PROOF_FIELDS = {
    "datas", "raw", "db_datas", "store_fname", "checksum", "file_size", "url",
    "type", "res_model", "res_id", "res_field", "name", "mimetype", "company_id",
    "public",
}
# What a storage migration (force_storage) rewrites with the same content.
STORAGE_FIELDS = {"raw", "datas", "mimetype"}


class BfInsuranceProofMixin(models.AbstractModel):
    """Attachments kept as proof on a record (a certificate received, the
    end-of-contract attestation of a subcontract). They are attached to the
    record, so whoever can read it can read them, and once the record is
    frozen nobody but the system rewrites or deletes them."""

    _name = "bf.insurance.proof.mixin"
    _description = "Insurance proof documents"

    _proof_fields = ()

    def _adopt_proofs(self):
        for rec in self:
            for fname in rec._proof_fields:
                atts = rec[fname].sudo().filtered(
                    lambda a: not a.res_id
                    and a.res_model in (False, rec._name)
                    and (self.env.su or a.create_uid.id == self.env.uid)
                )
                if atts:
                    atts.write({"res_model": rec._name, "res_id": rec.id})

    def _check_proof_links(self):
        """A proof is a file given for THIS record: a file attached to another
        record, or someone else's loose file, cannot be linked as proof here."""
        if self.env.su:
            return
        for rec in self:
            for fname in rec._proof_fields:
                foreign = rec[fname].sudo().filtered(
                    lambda a: (a.res_model, a.res_id) != (rec._name, rec.id)
                )
                if foreign:
                    raise UserError(
                        self.env._(
                            "%s is attached to another record: upload the file here instead.",
                            foreign[0].name,
                        )
                    )


class IrAttachment(models.Model):
    _inherit = "ir.attachment"

    def _bf_insurance_check_proof(self):
        if self.env.su or not self.ids:
            return
        cr = self.env.cr
        cr.execute(
            """
            SELECT r.attachment_id
              FROM bf_insurance_certificate_attachment_rel r
              JOIN bf_insurance_certificate c ON c.id = r.certificate_id
             WHERE c.state = 'checked' AND r.attachment_id IN %(ids)s
            UNION
            SELECT r.attachment_id
              FROM bf_insurance_subcontract_attachment_rel r
              JOIN bf_insurance_subcontract s ON s.id = r.subcontract_id
             WHERE s.state = 'closed' AND r.attachment_id IN %(ids)s
            UNION
            SELECT r.attachment_id
              FROM bf_insurance_certificate_issued_attachment_rel r
              JOIN bf_insurance_certificate_issued i ON i.id = r.certificate_id
             WHERE i.state != 'draft' AND r.attachment_id IN %(ids)s
            """,
            {"ids": tuple(self.ids)},
        )
        if cr.fetchall():
            raise UserError(
                self.env._(
                    "This document is the proof kept on a certificate checked or "
                    "given, or on a closed subcontract: it cannot be changed or deleted."
                )
            )

    def _bf_insurance_same_content(self, vals):
        """A storage migration rewrites the same bytes: not a change of proof."""
        if not set(vals) <= STORAGE_FIELDS or not ({"raw", "datas"} & set(vals)):
            return False
        raw = vals.get("raw")
        if raw is None:
            raw = base64.b64decode(vals.get("datas") or b"")
        if isinstance(raw, str):
            raw = raw.encode()
        checksum = self._compute_checksum(raw)
        return all(
            att.checksum == checksum and vals.get("mimetype", att.mimetype) == att.mimetype
            for att in self.sudo()
        )

    def write(self, vals):
        if PROOF_FIELDS.intersection(vals) and not self._bf_insurance_same_content(vals):
            self._bf_insurance_check_proof()
        return super().write(vals)

    def unlink(self):
        self._bf_insurance_check_proof()
        return super().unlink()
