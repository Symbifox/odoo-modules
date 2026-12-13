"""A guard on the bytes Odoo PUTs on Nextcloud, for the length of a block.

🔴 Not a context key: a context travels with RPC calls, and the guard must
only ever be set by server code. A ContextVar is reachable from Python only.
"""

from contextlib import contextmanager
from contextvars import ContextVar

_PUT_GUARD = ContextVar("bf_document_protection_nextcloud_put_guard", default=None)


@contextmanager
def guarding_puts(guard):
    """Inside this block, every ``_webdav_put`` sends ``guard(path, content,
    content_type)`` instead of ``content``. The guard raises to send nothing.

    Never ``yield`` inside the block: a suspended generator would leave the
    guard set for its caller."""
    token = _PUT_GUARD.set(guard)
    try:
        yield
    finally:
        _PUT_GUARD.reset(token)


def put_guard():
    return _PUT_GUARD.get()
