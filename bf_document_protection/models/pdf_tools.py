"""Watermark, restrictions and password on a rendered PDF.

pyHanko is imported on use, not at module load: a server without it can still
install the module and print every PDF of an unprotected mandate. A PDF that
must be protected is never handed out in clear: when pyHanko is missing or the
encryption fails, printing stops with an error.
"""

import io
import logging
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
