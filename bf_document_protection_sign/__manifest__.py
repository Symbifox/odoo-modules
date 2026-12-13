{
    "name": "BF Document Protection - Electronic signature",
    # 18.0.1.0.0: The document a request of a protected
    #   mandate produces leaves locked with the mandate's password, and its
    #   PAdES seal stays valid: signers sign the clear document, the signed
    #   bundle is encrypted, then sealed (a PDF already signed cannot be
    #   encrypted without breaking its signature: measured, see README).
    "version": "18.0.1.0.0",
    "category": "Productivity",
    "summary": "Signed documents of a protected mandate leave locked with its "
    "password, their seal still valid",
    "description": """
Document protection: electronic signature
=========================================

bf_sign seals what its signers signed; bf_document_protection locks the PDFs
of a protected mandate. Locking a PDF that is already signed breaks its
signature, so this bridge changes the order instead:

- signers read and sign the document **in clear**, as before;
- once everyone has signed, the signed bundle (the document with the
  signers' marks, and the completion certificate when it is bound in) is
  **encrypted with the mandate's password**, then **sealed** (PAdES): the
  seal covers the encrypted file and verifies in a PDF reader once the
  password is typed;
- the completion certificate kept as its own file is locked too;
- every copy that leaves is therefore locked: completion e-mails, the copy
  posted to the source record, the signer's download, the document a signer
  reopens once it is signed;
- which requests: those of a project or a task of a protected mandate, and
  those whose document is a report listed in a protected document type
  (quote, minutes…), under the mandate of their source record. The document
  type **Signed document** (password, no watermark) says how for the first;
  the type that lists the report for the second; a distributed document
  (bf_sign_document) follows the e-mail attachments' type;
- the verification page and the integrity check still work: the server
  reopens its own locked documents with an owner password derived from a
  secret of the module (drawn at installation, kept when the database is
  duplicated), never stored;
- when the protection cannot be applied, the request is not sent and the
  signature is refused, rather than sealing a document in clear.
""",
    "author": "Les services de consultation Blue Fox, Inc.",
    "website": "https://symbifox.com",
    "license": "Other proprietary",
    "depends": ["bf_document_protection", "bf_sign"],
    "post_init_hook": "post_init_hook",
    "data": [
        "data/bf_document_protection_type_data.xml",
        "views/bf_document_protection_type_views.xml",
    ],
    "installable": True,
    "application": False,
    "auto_install": True,
}
