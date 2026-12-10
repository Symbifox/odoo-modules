"""What only the module's own code may write.

The status of an agreement moves through its action buttons, and where a
clause comes from (catalogue text, version, required) is set by loading the
agreement type. A context key alone would not protect either: any client can
send one over RPC. The key below carries a Python object, which no client
can send.
"""

_TOKEN = object()
_KEY = "bf_agreement_internal"


def internal(records):
    """The same records, allowed to write what only the module writes."""
    return records.with_context(**{_KEY: _TOKEN})


def is_internal(records):
    """True only for the module's own code."""
    return records.env.context.get(_KEY) is _TOKEN
