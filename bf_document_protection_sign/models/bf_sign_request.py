import base64

from odoo import api, fields, models
from odoo.exceptions import AccessError, UserError

from odoo.addons.bf_document_protection.models.pdf_tools import lock_available

from .bf_document_protection import (
    is_encrypted,
    preparing,
    preparing_reports,
    sealing,
    sealing_state,
)


class NotLocked(UserError):
    """The signed document of a protected mandate could not be locked."""


class BfSignRequest(models.Model):
    _inherit = "bf.sign.request"

    bf_doc_report_id = fields.Many2one(
        "ir.actions.report",
        string="Report signed",
        readonly=True,
        copy=False,
        help="The report rendered as the document to sign, when it is one: a "
        "document type that lists it protects the signed document.",
    )

    bf_doc_protected_sent = fields.Boolean(
        string="Sent under a protected mandate",
        readonly=True,
        copy=False,
        help="Set when the request was sent with its document to be locked: if "
        "its source record disappears before the last signature, nothing is "
        "sealed in clear.",
    )

    # -- what is protected ---------------------------------------------------

    def _bf_doc_source(self):
        """The source record (res_model/res_id), as superuser, or ``None``.
        Not ``_sign_source_record``: that one also asks whether the creator
        could write it, which says nothing of the mandate."""
        self.ensure_one()
        model = self._sign_source_model()
        if model is None:
            return None
        return model.sudo().browse(self.res_id).exists() or None

    def _bf_doc_sign_plan(self):
        """How the signed document is protected, or ``None``."""
        self.ensure_one()
        return self.env["bf.document.protection"]._bf_sign_plan(
            self._bf_doc_source(), self.sudo().bf_doc_report_id
        )

    def _bf_doc_sign_check(self):
        """The plan, once sure it can be applied: refused here, before anyone
        signs, rather than when the last signer has signed (bf_sign would then
        keep a signer « signed » on a document never sealed)."""
        plan = self._bf_doc_sign_plan()
        if not plan:
            if self.sudo().bf_doc_protected_sent and self._bf_doc_source() is None:
                # Its source deleted while it was being signed: its mandate is
                # unknown, its protection is not.
                raise UserError(
                    self.env._(
                        "This document was sent under a protected mandate, but the "
                        "record it was made from no longer exists: it cannot be signed "
                        "nor sealed. Ask the sender."
                    )
                )
            return None
        projects, doc_type, password = plan
        if doc_type.encrypt and password:
            self._bf_doc_check_signers(projects)
        if doc_type.encrypt and not password:
            raise UserError(
                self.env._(
                    "This document belongs to a protected mandate that has no "
                    "password: it cannot be signed. Ask a project manager."
                )
            )
        if not lock_available():
            raise UserError(
                self.env._(
                    "This document belongs to a protected mandate, but the server "
                    "cannot encrypt PDFs (the pyHanko library is missing): it cannot "
                    "be signed. Ask your administrator."
                )
            )
        return plan

    def _bf_doc_check_signers(self, projects):
        """Every signer receives the signed document under the mandate's
        password: only an employee or a contact of the mandate's client may
        sign it. A counterparty or a subcontractor would otherwise
        need the client's password. A signer with no contact, or a mandate
        with no client, cannot be told apart: refused."""
        clients = projects.sudo().partner_id.commercial_partner_id
        outsiders = []
        for signer in self.sudo().signer_ids:
            partner = signer.partner_id
            if partner and partner.user_ids.filtered(lambda u: u._is_internal()):
                continue
            if partner and clients and partner.commercial_partner_id in clients:
                continue
            outsiders.append(signer.name or signer.email or partner.display_name or "?")
        if outsiders:
            raise UserError(
                self.env._(
                    "This document belongs to a protected mandate: each signer receives "
                    "it locked with the password of the mandate's client. Only employees "
                    "and contacts of that client can sign it. Not allowed: %(signers)s.",
                    signers=", ".join(outsiders),
                )
            )

    # -- preparing the document to sign: in clear ------------------------------

    @api.model_create_multi
    def create(self, vals_list):
        if not self.env.is_system():
            vals_list = [
                {k: v for k, v in vals.items() if k != "bf_doc_report_id"}
                for vals in vals_list
            ]
        seen = preparing_reports()
        if seen:
            vals_list = [dict(vals, bf_doc_report_id=seen[0].id) for vals in vals_list]
        return super().create(vals_list)

    def copy(self, default=None):
        """A copy keeps the report it was prepared from: without it, its
        document would be sealed in clear. ``create`` drops the field for anyone but an
        administrator, hence set here as superuser."""
        copies = super().copy(default)
        if "bf_doc_report_id" not in (default or {}):
            for original, copy in zip(self, copies, strict=True):
                report = original.sudo().bf_doc_report_id
                if report:
                    copy.sudo().bf_doc_report_id = report
        return copies

    def write(self, vals):
        if "bf_doc_report_id" in vals and not self.env.is_system():
            raise AccessError(
                self.env._(
                    "The report a signature request was prepared from is not edited."
                )
            )
        return super().write(vals)

    @api.model
    def create_from_record(
        self, record, report_ref=None, document_file=None, *args, **kwargs
    ):
        """The document to sign is rendered in clear (
        2026-12-08: sign in clear, then lock the signed document), and the
        report it came from is kept on the request."""
        with preparing():
            return super().create_from_record(
                record, report_ref, document_file, *args, **kwargs
            )

    # -- sending and signing: refused early when protection cannot hold -------

    def action_send(self):
        for request in self:
            if request._bf_doc_sign_check():
                request.sudo().bf_doc_protected_sent = True
        return super().action_send()

    def register_signer_signature(self, signer, *args, **kwargs):
        """Refused before the signer is marked signed when protection cannot
        hold. When locking fails at sealing, the signature is undone with it:
        bf_sign's signing route reports the error without rolling back, which
        would keep a signer « signed » on a request never sealed. Any other
        refusal is left to bf_sign as it is (an expired link is recorded)."""
        if not self._bf_doc_sign_check():
            return super().register_signer_signature(signer, *args, **kwargs)
        savepoint = self.env.cr.savepoint()
        try:
            result = super().register_signer_signature(signer, *args, **kwargs)
        except NotLocked:
            savepoint.close(rollback=True)
            raise
        except BaseException:
            savepoint.close(rollback=False)
            raise
        savepoint.close(rollback=False)
        return result

    # -- sealing: locked, then sealed -----------------------------------------

    def _finalize(self):
        """Seal a request of a protected mandate as a locked document: the
        signed bundle is encrypted with the mandate's password, then sealed
        (``bf.sign.seal.seal_pdf``), so the seal covers what leaves. Every
        copy (completion e-mails, source record, downloads) is that file; the
        separate certificate is locked too (``ir.attachment.create``).

        When locking fails, nothing of the sealing is kept and the signature
        is refused (``_signed_filename``), rather than a document sealed in
        clear."""
        self.ensure_one()
        if self.state == "signed":
            return super()._finalize()
        plan = self._bf_doc_sign_check()
        if not plan:
            return super()._finalize()
        state = {
            "request": self.id,
            "plan": plan,
            "seal": False,
            "done": False,
            "sealed": False,
        }
        with sealing(state), self.env.cr.savepoint():
            result = super()._finalize()
        if state["done"] and self.sealed != state["sealed"]:
            # bf_sign wrote « sealed » because sealing did not raise; it is
            # true only when a seal was applied over the locked file.
            self.sudo().sealed = state["sealed"]
        return result

    def _seal_enabled(self):
        enabled = super()._seal_enabled()
        state = sealing_state()
        if state is not None and state["request"] in self.ids:
            # The locking runs where the seal is applied: always called, the
            # seal itself only when bf_sign would apply one.
            state["seal"] = enabled
            return True
        return enabled

    def _signed_filename(self):
        state = sealing_state()
        if state is not None and state["request"] in self.ids and not state["done"]:
            raise NotLocked(
                self.env._(
                    "The signed document of a protected mandate could not be locked: "
                    "it was not sealed. Ask the sender to contact their administrator."
                )
            )
        return super()._signed_filename()

    def _signing_preview(self, signer):
        """Once signed, the document a signer reopens is the signed one: when
        it is locked, the clear original with its marks is no longer served."""
        if self.state == "signed" and self.signed_attachment_id:
            signed = base64.b64decode(self.sudo().signed_attachment_id.datas or b"")
            if is_encrypted(signed):
                return signed
        return super()._signing_preview(signer)


class BfSignMixin(models.AbstractModel):
    _inherit = "bf.sign.mixin"

    def action_send_for_signature(self):
        # The document a source renders itself (``_sign_document_file``) is
        # rendered before ``create_from_record``: in clear as well.
        with preparing():
            return super().action_send_for_signature()
