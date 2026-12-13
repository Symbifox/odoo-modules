"""Watermark, restrictions and password on a rendered PDF.

pyHanko is imported on use, not at module load: a server without it can still
install the module and print every PDF of an unprotected mandate. A PDF that
must be protected is never handed out in clear: when pyHanko is missing or the
encryption fails, printing stops with an error.
"""

import hashlib
import io
import logging
import mimetypes
import secrets
from contextlib import contextmanager
from contextvars import ContextVar

from odoo.exceptions import UserError

_logger = logging.getLogger(__name__)

# 🔴 Not a context key: /report/pdf/... applies the context the browser sends,
# so any key that skipped the protection would be a way out in clear. A
# ContextVar is reachable from Python code only.
_OPEN = ContextVar("bf_document_protection_rendering_open", default=False)

# Letters and digits that cannot be mistaken for one another when read aloud
# or copied by hand (no 0/o, 1/l/i).
_ALPHABET = "abcdefghjkmnpqrstuvwxyz23456789"


@contextmanager
def rendering_open():
    """Render PDFs without protection inside this block.

    For server code that protects the PDF itself, or needs the clear PDF to
    build another one. Nothing a browser or an RPC call sends can open it.

    Never ``yield`` inside the block: a suspended generator would leave the
    door open for its caller."""
    token = _OPEN.set(True)
    try:
        yield
    finally:
        _OPEN.reset(token)


def rendering_is_open():
    return _OPEN.get()


def new_password():
    """Four groups of four characters (about 78 bits), easy to read out."""
    return "-".join(
        "".join(secrets.choice(_ALPHABET) for _ in range(4)) for _ in range(4)
    )


def lock_available():
    """True when this server can encrypt a PDF."""
    try:
        from pyhanko.pdf_utils.writer import copy_into_new_writer  # noqa: F401
    except ImportError:
        return False
    return True


def _permissions(allow_print, allow_copy, allow_modify):
    from pyhanko.pdf_utils.crypt.permissions import StandardPermissions as P

    perms = (
        P.ALLOW_ASSISTIVE_TECHNOLOGY | P.ALLOW_FORM_FILLING | P.TOLERATE_MISSING_PDF_MAC
    )
    if allow_print:
        perms |= P.ALLOW_PRINTING | P.ALLOW_HIGH_QUALITY_PRINTING
    if allow_copy:
        perms |= P.ALLOW_CONTENT_EXTRACTION
    if allow_modify:
        perms |= (
            P.ALLOW_MODIFICATION_GENERIC
            | P.ALLOW_ANNOTS_FORM_FILLING
            | P.ALLOW_REASSEMBLY
        )
    return perms


def lock_pdf(
    env, content, password, allow_print=True, allow_copy=True, allow_modify=True
):
    """``content`` (PDF bytes) encrypted in AES-256.

    ``password`` is what the reader types; an empty one opens without asking
    but still carries the restrictions. The owner password, which would lift
    them, is random and thrown away."""
    try:
        from pyhanko.pdf_utils.reader import PdfFileReader
        from pyhanko.pdf_utils.writer import copy_into_new_writer
    except ImportError as error:
        raise UserError(
            env._(
                "This PDF must be protected, but the server cannot encrypt "
                "PDFs (the pyHanko library is missing). Ask your administrator."
            )
        ) from error
    try:
        writer = copy_into_new_writer(PdfFileReader(io.BytesIO(content)))
        writer.encrypt(
            secrets.token_urlsafe(32),
            password or "",
            perms=_permissions(allow_print, allow_copy, allow_modify),
        )
        out = io.BytesIO()
        writer.write(out)
    except Exception as error:
        _logger.exception("PDF encryption failed")
        raise UserError(
            env._(
                "This PDF must be protected, but it could not be encrypted. "
                "It was not produced."
            )
        ) from error
    return out.getvalue()


def stamp_pdf(env, content, lines):
    """``content`` (PDF bytes) with, on every page, a pale diagonal watermark
    and a readable footer line made of ``lines``."""
    from reportlab.lib import colors
    from reportlab.pdfgen import canvas

    from odoo.tools import pdf as otools_pdf

    text = "   ·   ".join(line for line in lines if line)
    try:
        reader = otools_pdf.PdfReader(io.BytesIO(content))
        writer = otools_pdf.PdfWriter()
        for page in reader.pages:
            box = page.mediabox
            width, height = float(box.width), float(box.height)
            buf = io.BytesIO()
            overlay = canvas.Canvas(buf, pagesize=(width, height))
            overlay.saveState()
            overlay.translate(width / 2.0, height / 2.0)
            overlay.rotate(45)
            overlay.setFont("Helvetica-Bold", 13)
            overlay.setFillColor(colors.Color(0.80, 0.10, 0.10, alpha=0.12))
            step = 92
            span = int(max(width, height) / step) + 2
            for i in range(-span, span + 1):
                overlay.drawCentredString(0, i * step, text)
            overlay.restoreState()
            overlay.setFont("Helvetica", 7)
            overlay.setFillColor(colors.Color(0, 0, 0, alpha=0.55))
            overlay.drawString(18, 12, text)
            overlay.showPage()
            overlay.save()
            buf.seek(0)
            page.merge_page(otools_pdf.PdfReader(buf).pages[0])
            # A form widget points back to its page (/P): PyPDF2 would follow
            # it and embed the original page, without watermark, next to the
            # stamped one. The key is optional in a widget.
            for annot in page.get("/Annots") or []:
                annot.get_object().pop("/P", None)
            writer.add_page(page)
        # The form of a filled-in PDF (quotes built from PDF forms): its
        # fields point to the same widgets as the pages just copied. Outlines
        # are not kept (PyPDF2 2.12 cannot clone a root and stamp its pages).
        root = reader.trailer["/Root"]
        if "/AcroForm" in root:
            writer._root_object[otools_pdf.NameObject("/AcroForm")] = root["/AcroForm"]
        out = io.BytesIO()
        writer.write(out)
    except Exception as error:
        _logger.exception("PDF watermark failed")
        raise UserError(
            env._(
                "This PDF must carry a watermark, but it could not be "
                "stamped. It was not produced."
            )
        ) from error
    return out.getvalue()



# How many distinct signatures of one PDF are checked at most: a PDF can
# point a thousand fields at the same signature.
_MAX_SIGNATURES = 3


def _is_pdf_candidate(content, name, mimetype):
    """A PDF by its name, its type or, for a file whose name and type say
    nothing, its header (readers accept it anywhere in the first kilobyte).
    Never an archive, nor a file whose name or type says something else: its
    bytes are never replaced."""
    if not content:
        return False
    if content[:4] == b"PK\x03\x04" or content[257:262] == b"ustar":
        return False
    # The name first: Odoo sets the type of an attachment from its content,
    # so a text file quoting a PDF header gets the PDF type.
    by_name = mimetypes.guess_type(name or "")[0]
    if by_name and by_name not in ("application/pdf", "application/octet-stream"):
        return False
    mimetype = (mimetype or "").split(";")[0].strip().lower()
    if by_name == "application/pdf" or mimetype == "application/pdf":
        return True
    if mimetype not in ("", "application/octet-stream"):
        return False
    return b"%PDF-" in content[:1024]


def _open(content):
    """A pyHanko reader of ``content``, its root parsed, or ``None``."""
    from pyhanko.pdf_utils.reader import PdfFileReader

    try:
        reader = PdfFileReader(io.BytesIO(content), strict=False)
        reader.root  # noqa: B018 (parses the document catalogue)
        return reader
    except Exception:
        return None


def rewritten(content):
    """``content`` rewritten by PyPDF2 (lenient), for the PDFs readers open
    but pyHanko refuses or cannot copy (bytes before the header, a shifted
    xref table or object), or ``None``. The whole document is cloned
    (bookmarks, embedded files, form); page by page when that fails."""
    from odoo.tools import pdf as otools_pdf

    try:
        reader = otools_pdf.PdfReader(io.BytesIO(content), strict=False)
        if reader.is_encrypted:
            return None
        writer = otools_pdf.PdfWriter()
        try:
            writer.clone_document_from_reader(reader)
        except Exception:
            writer = otools_pdf.PdfWriter()
            for page in reader.pages:
                writer.add_page(page)
        out = io.BytesIO()
        writer.write(out)
        return out.getvalue()
    except Exception:
        return None


def _has_intact_signature(reader):
    """True when one signature of the PDF is intact and cryptographically
    valid (trusted or not). A signature dictionary that does not verify is
    not a reason to leave the PDF in clear.

    ``reader`` must be readable: an encrypted PDF is decrypted first (pyHanko
    lists no signature before), and its values are then proxies that
    ``bytes()`` refuses: the signature is identified by pyHanko's own
    accessors."""
    try:
        from pyhanko.sign.validation import validate_pdf_signature
        from pyhanko.sign.validation.status import SignatureCoverageLevel
        from pyhanko_certvalidator import ValidationContext

        signatures = reader.embedded_signatures
    except Exception:
        return False
    seen = set()
    for signature in signatures:
        try:
            key = (
                tuple(signature.byte_range),
                hashlib.sha256(bytes(signature.pkcs7_content or b"")).digest(),
            )
            if key in seen:
                continue
            seen.add(key)
            if len(seen) > _MAX_SIGNATURES:
                return False
            # Only a signature over the whole file: anything added after
            # signing is not covered by it, and would leave in clear.
            if signature.evaluate_signature_coverage() != SignatureCoverageLevel.ENTIRE_FILE:
                continue
            # Integrity, not trust: the signer's own certificate is the trust
            # root, so no chain is built (an untrusted chain would log a
            # traceback on every e-mail) and nothing is fetched online.
            context = ValidationContext(
                trust_roots=[signature.signer_cert], allow_fetching=False
            )
            status = validate_pdf_signature(
                signature, signer_validation_context=context, skip_diff=True
            )
            if status.intact and status.valid:
                return True
        except Exception:
            continue
    return False


def pdf_state(content, name="", mimetype=""):
    """What an attached file is, for the protection of e-mail attachments, as
    ``(state, content)``:

    - ``"not_pdf"``: left as it is;
    - ``"encrypted"``: opens only with a password or a key (a report
      protected at printing, a PDF someone else locked): left as it is;
    - ``"signed"``: a signature covers the whole file, intact and valid;
      encrypting would break it, left as it is (an owner password only
      included: it was rewritten, and its signature broken, before 2.3.0);
    - ``"pdf"``: to protect, ``content`` being the bytes to lock: decrypted
      when the PDF opened without a password (restrictions only), rewritten
      when only a lenient reader could open it;
    - ``"unreadable"``: a PDF that cannot be read: the caller refuses it.
    """
    if not _is_pdf_candidate(content, name, mimetype):
        return "not_pdf", content
    try:
        from pyhanko.pdf_utils.writer import copy_into_new_writer
    except ImportError:
        # lock_pdf says what is missing.
        return "pdf", content
    reader = _open(content)
    if reader is None:
        content = rewritten(content)
        reader = content and _open(content)
        if reader is None:
            return "unreadable", None
    if reader.encrypted:
        try:
            handler = str(reader.encrypt_dict.get("/Filter"))
        except Exception:
            handler = ""
        if handler != "/Standard":
            # Encrypted for certificates (/Adobe.PubSec): it opens only with
            # a key, like a PDF that needs a password.
            return "encrypted", content
        try:
            result = reader.decrypt("")
            if result.status.name == "FAILED":
                mac = getattr(result, "mac_status", None)
                if mac is not None and mac.name == "FAILED":
                    # The empty password opens it, but its integrity code
                    # (PDF 2.0 MAC) no longer matches: changed since it was
                    # written. pyHanko refuses it, most readers open it
                    # without a password: never in clear by mistake.
                    return "unreadable", None
                return "encrypted", content
            # An owner password only: anyone opens it. Its signature, when
            # one covers the whole file, is kept like an unencrypted one;
            # otherwise it is locked again, with the mandate's password.
            if _has_intact_signature(reader):
                return "signed", content
            out = io.BytesIO()
            copy_into_new_writer(reader).write(out)
            return "pdf", out.getvalue()
        except Exception:
            return "unreadable", None
    if _has_intact_signature(reader):
        return "signed", content
    return "pdf", content
