"""Locking a signed document without breaking its seal.

With pyHanko 0.35.1, a PDF that is already
signed cannot be encrypted with its signature intact. Rewriting it encrypts
the signed bytes and the signature no longer verifies; appending an encrypted
revision keeps the signed bytes, hence the whole content, readable without
the password. What does hold: encrypting the signed bundle, then sealing the
encrypted file. The seal then covers the bytes that leave, and verifies once
the password is typed. Signers still read and sign the document in clear.
"""

import hashlib
import hmac
import secrets
import io
import logging
from contextlib import contextmanager
from contextvars import ContextVar

from odoo import api, models
from odoo.exceptions import UserError

from odoo.addons.bf_document_protection.models.bf_document_protection_type import (
    MANDATE_MODELS,
)
from odoo.addons.bf_document_protection.models.pdf_tools import _permissions

_logger = logging.getLogger(__name__)

# The reports rendered while a document to sign is being prepared
# (``create_from_record``, « Send for signature »): rendered in clear, and the
# first one recorded on the request. Not a context key: nothing a browser or an
# RPC call sends can set it.
_PREPARING = ContextVar("bf_document_protection_sign_preparing", default=None)

# The request being sealed under protection, and how it went.
_SEALING = ContextVar("bf_document_protection_sign_sealing", default=None)


@contextmanager
def preparing():
    """Prepare a document to sign: reports rendered inside the block come
    out in clear and are listed in the yielded list. Nested blocks share the
    outer list.

    Never ``yield`` inside the block from a generator of your own: the
    reports of its caller would be rendered in clear."""
    seen = _PREPARING.get()
    if seen is not None:
        yield seen
        return
    seen = []
    token = _PREPARING.set(seen)
    try:
        yield seen
    finally:
        _PREPARING.reset(token)


def preparing_reports():
    """The list of reports rendered so far in a ``preparing`` block, or
    ``None`` outside one."""
    return _PREPARING.get()


@contextmanager
def sealing(state):
    token = _SEALING.set(state)
    try:
        yield state
    finally:
        _SEALING.reset(token)


def sealing_state():
    return _SEALING.get()


def is_encrypted(content):
    """True when ``content`` is a PDF that carries an encryption dictionary
    (a password, restrictions or a certificate)."""
    from pyhanko.pdf_utils.reader import PdfFileReader

    try:
        return bool(PdfFileReader(io.BytesIO(content or b""), strict=False).encrypted)
    except Exception:  # noqa: BLE001 — anything unreadable is not encrypted
        return False


#: The secret the owner passwords of locked signed documents derive from. Not
#: ``database.secret``: Odoo draws that one again when a database is
#: duplicated or restored as a copy, and every locked document would then
#: fail its integrity check.
OWNER_SECRET_KEY = "bf_document_protection_sign.owner_secret"


#: A document distributed to a recipient (bf_sign_document signs it): in scope
#: since 18.0.1.0.0 (
#: finding 6), as on the portal of the distributed documents. Named, never
#: depended on: this bridge does not need project_knowledge_matrix.
DISTRIBUTION = "project.document.distribution"


class BfDocumentProtection(models.AbstractModel):
    _inherit = "bf.document.protection"

    @api.model
    def _bf_sign_owner_secret(self, create=False):
        """This module's own secret, drawn once (at installation, or at the
        first locking): ``""`` when there is none and ``create`` is false."""
        Param = self.env["ir.config_parameter"].sudo()
        secret = Param.get_param(OWNER_SECRET_KEY, "")
        if not secret and create:
            secret = secrets.token_hex(32)
            Param.set_param(OWNER_SECRET_KEY, secret)
        return secret

    @api.model
    def _bf_sign_owner_password(self, document_id, create=False):
        """The owner password of a signed document this database locked,
        derived from this module's secret and the document's permanent
        identifier (/ID, first half, kept by every later revision). Never
        stored: the server reopens its own documents to check their seal, even
        once the mandate's password has been renewed."""
        secret = self._bf_sign_owner_secret(create=create)
        if not secret or not document_id:
            raise UserError(
                self.env._(
                    "This signed document must be locked, but there is no secret to "
                    "derive its owner password from. Ask your administrator."
                )
            )
        return hmac.new(
            secret.encode(),
            b"bf_document_protection_sign:owner:" + bytes(document_id),
            hashlib.sha256,
        ).hexdigest()

    @api.model
    def _bf_sign_lock(self, content, plan):
        """``(locked bytes, owner password)``: ``content`` (the signed bundle,
        in clear) encrypted with the mandate's password for the plan's type,
        with its restrictions. No watermark: it would change what the
        signers signed."""
        from pyhanko.pdf_utils.reader import PdfFileReader
        from pyhanko.pdf_utils.writer import copy_into_new_writer

        _projects, doc_type, password = plan
        if doc_type.encrypt and not password:
            raise UserError(
                self.env._(
                    "This signed document must be locked with its mandate's password, "
                    "but the mandate has none. It was not sealed."
                )
            )
        try:
            writer = copy_into_new_writer(PdfFileReader(io.BytesIO(content)))
            owner = self._bf_sign_owner_password(writer.document_id[0], create=True)
            writer.encrypt(
                owner,
                password if doc_type.encrypt else "",
                perms=_permissions(
                    doc_type.allow_print, doc_type.allow_copy, doc_type.allow_modify
                ),
            )
            out = io.BytesIO()
            writer.write(out)
        except UserError:
            raise
        except Exception as error:
            _logger.exception("Signed document encryption failed")
            raise UserError(
                self.env._(
                    "This signed document must be locked, but it could not be "
                    "encrypted. It was not sealed."
                )
            ) from error
        return out.getvalue(), owner

    @api.model
    def _bf_sign_plan(self, source, report=None):
        """``(projects, doc_type, password)`` for the document a signature
        request of ``source`` produces, or ``None`` when it stays as it is.

        In scope, as for the reports (explicit
        list): a request of a project or a task (type « Signed document »,
        else the default type), a request of a distributed document (the
        e-mail attachments' type, as on the portal; its mandate is the
        distribution's project, else its document's), and a request whose
        document is a report a document type lists (that type), under the
        mandate of ``source``. Raises when a protected mandate is left with no
        type, or when a distribution and its document name two mandates, one
        of them protected (fail closed)."""
        if not source:
            return None
        records = source
        if source._name == DISTRIBUTION:
            distribution = source.sudo()
            records = [
                record
                for record in (distribution, distribution.document_id)
                if record and self._mandate_of(record)
            ]
            if not records:
                return None
        Type = (
            self.env["bf.document.protection.type"]
            .sudo()
            .with_context(active_test=True)
        )
        # The type that LISTS the report, not ``_for_report``: a report of a
        # project or a task that no type lists follows the signed documents'
        # type below, not the default type (whose watermark a signed document
        # cannot carry).
        doc_type = (
            Type.search([("report_ids", "in", report.id)], limit=1)
            if report
            else Type.browse()
        )
        if not doc_type and source._name in MANDATE_MODELS:
            doc_type = Type._for_signed_documents()
        if not doc_type and source._name == DISTRIBUTION:
            doc_type = Type._for_mail_attachments()
        if not doc_type and source._name not in MANDATE_MODELS + (DISTRIBUTION,):
            return None
        plan = self._plan(records, doc_type, required=True)
        if not plan:
            return None
        _projects, doc_type, _password = plan
        if not doc_type.encrypt and (
            doc_type.allow_print and doc_type.allow_copy and doc_type.allow_modify
        ):
            # A watermark only: a signed document carries none.
            return None
        return plan
