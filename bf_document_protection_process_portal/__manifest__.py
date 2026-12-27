{
    "name": "BF Document Protection - Process map portal",
    # 18.0.1.0.0: The files of a protected mandate's
    #   process map steps leave the client portal (bf_process_portal) locked
    #   by the « Process map » type, like the map itself.
    "version": "18.0.1.0.0",
    "category": "Productivity",
    "summary": "Step files of a protected mandate's process map leave the "
    "client portal locked",
    "description": """
Document protection: process map portal
=======================================

The client portal of process maps (bf_process_portal) hands out the map as a
PDF, already locked by bf_document_protection_process, and the files
attached to its steps. This bridge locks those files the same way: a PDF of
a protected mandate leaves with its password, by the profile of the
« Process map » type; a file that is not a PDF, or a PDF already locked or
signed over the whole file, leaves as it is; a PDF that cannot be locked is
not served.
""",
    "author": "Les services de consultation Blue Fox, Inc.",
    "website": "https://symbifox.com",
    "license": "LGPL-3",
    "depends": ["bf_document_protection_process", "bf_process_portal"],
    "data": [],
    "installable": True,
    "application": False,
    "auto_install": True,
}
