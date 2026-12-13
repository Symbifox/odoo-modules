"""Shared by the Nextcloud bridges of bf_document_protection."""

import datetime
import io


def plain_pdf(text="Body"):
    from reportlab.pdfgen import canvas

    buf = io.BytesIO()
    pdf = canvas.Canvas(buf)
    pdf.drawString(72, 720, text)
    pdf.showPage()
    pdf.save()
    return buf.getvalue()


def opens_with(pdf, password):
    from pyhanko.pdf_utils.reader import PdfFileReader

    reader = PdfFileReader(io.BytesIO(pdf))
    if not reader.encrypted:
        return False
    return reader.decrypt(password).status.name != "FAILED"


def is_encrypted(pdf):
    from pyhanko.pdf_utils.reader import PdfFileReader

    return PdfFileReader(io.BytesIO(pdf)).encrypted


def locked_pdf(password="someone-else-1"):
    """A PDF someone else locked: it opens only with their password."""
    from pyhanko.pdf_utils.reader import PdfFileReader
    from pyhanko.pdf_utils.writer import copy_into_new_writer

    writer = copy_into_new_writer(PdfFileReader(io.BytesIO(plain_pdf("Locked"))))
    writer.encrypt("owner-x", password)
    out = io.BytesIO()
    writer.write(out)
    return out.getvalue()


def owner_restricted_pdf(owner="owner-x"):
    """A PDF anyone opens, restricted by an owner password only."""
    from pyhanko.pdf_utils.reader import PdfFileReader
    from pyhanko.pdf_utils.writer import copy_into_new_writer

    writer = copy_into_new_writer(PdfFileReader(io.BytesIO(plain_pdf("Restricted"))))
    writer.encrypt(owner, "")
    out = io.BytesIO()
    writer.write(out)
    return out.getvalue()


def signed_pdf(base=None, owner=None):
    """A PDF carrying one signature, by a throwaway self-signed certificate:
    ``base`` signed, authenticated with ``owner`` when it is restricted."""
    from asn1crypto import keys as akeys
    from asn1crypto import x509 as ax509
    from cryptography import x509
    from cryptography.hazmat.primitives import hashes, serialization
    from cryptography.hazmat.primitives.asymmetric import ec
    from cryptography.x509.oid import NameOID
    from pyhanko.pdf_utils.incremental_writer import IncrementalPdfFileWriter
    from pyhanko.sign import signers

    key = ec.generate_private_key(ec.SECP256R1())
    name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "Test")])
    now = datetime.datetime.now(datetime.timezone.utc)
    cert = (
        x509.CertificateBuilder()
        .subject_name(name)
        .issuer_name(name)
        .public_key(key.public_key())
        .serial_number(1)
        .not_valid_before(now)
        .not_valid_after(now + datetime.timedelta(days=1))
        .sign(key, hashes.SHA256())
    )
    signer = signers.SimpleSigner(
        signing_cert=ax509.Certificate.load(cert.public_bytes(serialization.Encoding.DER)),
        signing_key=akeys.PrivateKeyInfo.load(
            key.private_bytes(
                serialization.Encoding.DER,
                serialization.PrivateFormat.PKCS8,
                serialization.NoEncryption(),
            )
        ),
        cert_registry=None,
    )
    incremental = IncrementalPdfFileWriter(io.BytesIO(base or plain_pdf("Signed")))
    if owner:
        incremental.encrypt(owner)
    out = signers.sign_pdf(
        incremental,
        signers.PdfSignatureMetadata(field_name="Sig1"),
        signer=signer,
        bytes_reserved=8192,
    )
    return out.getvalue()


# Opens nowhere: a PDF header and nothing a reader can use.
BROKEN_PDF = b"%PDF-1.7\n" + b"\x00garbage" * 50


# The note the bridges leave, in English or in French (the user's language).
NOTE_MARKS = ("Nextcloud without protection", "Nextcloud sans protection")


def notes(record, text):
    """The protection notes of ``record`` whose body holds ``text`` (not the
    other messages of its chatter, which may name the same file)."""
    return record.message_ids.filtered(
        lambda m: text in (m.body or "") and any(mark in (m.body or "") for mark in NOTE_MARKS)
    )
