"""Password protection of a rendered PDF (AES-256, PDF 2.0).

pyHanko is imported on use, not at module load: a server without it can still
install the module and print every PDF that carries no password. A PDF that
must be locked is never handed out in clear: when pyHanko is missing or the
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
# so any key that skipped the lock would be a way out in clear. A ContextVar is
# reachable from Python code only.
_OPEN = ContextVar("bf_survey_export_rendering_open", default=False)


@contextmanager
def rendering_open():
    """Render response PDFs in clear inside this block.

    For server code that encrypts the PDF itself (bf_survey_answer_sheet
    files a sheet locked with its own password): it gets the clear PDF it
    expects. Nothing a browser or an RPC call sends can open it.

    Never ``yield`` inside the block: a suspended generator would leave the
    door open for its caller."""
    token = _OPEN.set(True)
    try:
        yield
    finally:
        _OPEN.reset(token)


def rendering_is_open():
    return _OPEN.get()


def lock_available():
    """True when this server can lock a PDF."""
    try:
        from pyhanko.pdf_utils.writer import copy_into_new_writer  # noqa: F401
    except ImportError:
        return False
    return True


def lock_pdf(env, content, password):
    """``content`` (PDF bytes) encrypted so that it opens with ``password``.

    The owner password is random and thrown away: nobody needs it, and the
    password the reader types grants the same rights as an unprotected file
    (print, copy, fill in)."""
    try:
        from pyhanko.pdf_utils.reader import PdfFileReader
        from pyhanko.pdf_utils.writer import copy_into_new_writer
    except ImportError as error:
        raise UserError(
            env._(
                "This PDF must be protected by a password, but the server "
                "cannot encrypt PDFs (the pyHanko library is missing). "
                "Ask your administrator."
            )
        ) from error
    try:
        writer = copy_into_new_writer(PdfFileReader(io.BytesIO(content)))
        writer.encrypt(secrets.token_urlsafe(32), password)
        out = io.BytesIO()
        writer.write(out)
    except Exception as error:
        _logger.exception("PDF encryption failed")
        raise UserError(
            env._(
                "This PDF must be protected by a password, but it could not "
                "be encrypted. It was not produced."
            )
        ) from error
    return out.getvalue()
