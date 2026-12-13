import io
import logging

from odoo import api, models
from odoo.exceptions import UserError

from .bf_document_protection import sealing_state

_logger = logging.getLogger(__name__)


class BfSignSeal(models.AbstractModel):
    _inherit = "bf.sign.seal"

    @api.model
    def seal_pdf(self, pdf_bytes, reason=None, location=None, tsa_url=None):
        """Within the sealing of a protected request: lock the bundle with the
        mandate's password, then seal the locked file when bf_sign seals.

        Raises only when locking fails: bf_sign then keeps the clear bundle,
        which ``_signed_filename`` refuses. A seal that fails over a locked
        file leaves it locked and unsealed, as bf_sign does for a clear one."""
        state = sealing_state()
        if state is None or state["done"]:
            return super().seal_pdf(
                pdf_bytes, reason=reason, location=location, tsa_url=tsa_url
            )
        locked, owner = (
            self.env["bf.document.protection"]
            .sudo()
            ._bf_sign_lock(pdf_bytes, state["plan"])
        )
        sealed = False
        if state["seal"]:
            try:
                locked = self._bf_doc_seal_locked(
                    locked, owner, reason, location, tsa_url
                )
                sealed = True
            # As bf_sign: a seal that fails leaves an unsealed document.
            except Exception as exc:  # noqa: BLE001
                _logger.warning(
                    "bf_document_protection_sign: seal failed over a locked file: %s",
                    exc,
                )
        state.update(done=True, sealed=sealed)
        return locked

    @api.model
    def _bf_doc_seal_locked(
        self, locked, owner, reason=None, location=None, tsa_url=None
    ):
        """``locked`` sealed by an incremental signature, as ``seal_pdf``
        does, the writer authenticated with the owner password."""
        from pyhanko.pdf_utils.incremental_writer import IncrementalPdfFileWriter
        from pyhanko.sign import signers, timestamps

        signer = self._signer()
        if not signer:
            raise UserError(self.env._("No sealing certificate is configured."))
        writer = IncrementalPdfFileWriter(io.BytesIO(locked))
        writer.encrypt(owner)
        meta = signers.PdfSignatureMetadata(
            field_name="BFSeal",
            reason=reason or self.env._("Digitally sealed"),
            location=location or "",
        )
        timestamper = timestamps.HTTPTimeStamper(tsa_url) if tsa_url else None
        return signers.sign_pdf(
            writer, meta, signer=signer, timestamper=timestamper
        ).getvalue()

    @api.model
    def _bf_doc_owner_of(self, pdf_bytes):
        """The owner password of a document this database locked and sealed,
        or ``None`` when ``pdf_bytes`` is not encrypted."""
        from pyhanko.pdf_utils.reader import PdfFileReader

        try:
            reader = PdfFileReader(io.BytesIO(pdf_bytes), strict=False)
            if not reader.encrypted:
                return None
            document_id = reader.document_id[0]
        except Exception:  # noqa: BLE001
            return None
        try:
            return (
                self.env["bf.document.protection"]
                .sudo()
                ._bf_sign_owner_password(document_id)
            )
        except UserError:
            return None

    @api.model
    def verify_pdf(self, pdf_bytes):
        """bf_sign's check, for a locked document too: opened with the owner
        password the server derives (the mandate's password may have been
        renewed since), then the same verdict, its seal intact and valid
        against the sealing certificate."""
        owner = self._bf_doc_owner_of(pdf_bytes)
        if owner is None:
            return super().verify_pdf(pdf_bytes)
        try:
            from asn1crypto import pem
            from asn1crypto import x509 as ax509
            from pyhanko.pdf_utils.reader import PdfFileReader
            from pyhanko.sign.validation import validate_pdf_signature
            from pyhanko_certvalidator import ValidationContext

            from odoo.addons.bf_sign.models.bf_sign_seal import CERT_PARAM, _decrypt

            reader = PdfFileReader(io.BytesIO(pdf_bytes))
            if reader.decrypt(owner).status.name != "OWNER":
                return False
            signatures = reader.embedded_signatures
            if not signatures:
                return False
            cert_pem = _decrypt(self._icp().get_param(CERT_PARAM), self.env)
            roots = []
            if cert_pem:
                _, _, der = pem.unarmor(cert_pem.encode())
                roots = [ax509.Certificate.load(der)]
            context = ValidationContext(trust_roots=roots, allow_fetching=False)
            status = validate_pdf_signature(
                signatures[0], signer_validation_context=context
            )
            return bool(status.intact and status.valid)
        except Exception as exc:  # noqa: BLE001
            _logger.warning(
                "bf_document_protection_sign: seal verification failed: %s", exc
            )
            return False
