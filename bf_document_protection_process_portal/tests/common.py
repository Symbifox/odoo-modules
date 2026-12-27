"""Shared by the tests of the process map bridges."""

import io
import re


def plain_pdf(text="Body"):
    from reportlab.pdfgen import canvas

    buf = io.BytesIO()
    pdf = canvas.Canvas(buf)
    pdf.drawString(72, 720, text)
    pdf.showPage()
    pdf.save()
    return buf.getvalue()


def is_encrypted(pdf):
    from pyhanko.pdf_utils.reader import PdfFileReader

    return PdfFileReader(io.BytesIO(pdf)).encrypted


def opens_with(pdf, password):
    from pyhanko.pdf_utils.reader import PdfFileReader

    reader = PdfFileReader(io.BytesIO(pdf))
    if not reader.encrypted:
        return False
    return reader.decrypt(password).status.name != "FAILED"


def locked_pdf(password="someone-else-1"):
    from pyhanko.pdf_utils.reader import PdfFileReader
    from pyhanko.pdf_utils.writer import copy_into_new_writer

    writer = copy_into_new_writer(PdfFileReader(io.BytesIO(plain_pdf("Locked"))))
    writer.encrypt("owner-x", password)
    out = io.BytesIO()
    writer.write(out)
    return out.getvalue()


def _pages(reader):
    def walk(node):
        node = node.get_object()
        if node["/Type"] == "/Page":
            yield node
        else:
            for kid in node["/Kids"]:
                yield from walk(kid)

    return list(walk(reader.root["/Pages"]))


def page_count(pdf, password=None):
    from pyhanko.pdf_utils.reader import PdfFileReader

    reader = PdfFileReader(io.BytesIO(pdf))
    if password is not None and reader.encrypted:
        assert reader.decrypt(password).status.name != "FAILED"
    return len(_pages(reader))


def content(pdf, password=None):
    """The decoded content streams of every page, as text: the watermark is
    drawn in Helvetica, its words appear as written (the map's own text, in
    an embedded Lexend subset, does not)."""
    from pyhanko.pdf_utils.generic import ArrayObject
    from pyhanko.pdf_utils.reader import PdfFileReader

    reader = PdfFileReader(io.BytesIO(pdf))
    if password is not None and reader.encrypted:
        assert reader.decrypt(password).status.name != "FAILED"
    chunks = []
    for page in _pages(reader):
        contents = page["/Contents"]
        if isinstance(contents.get_object(), ArrayObject):
            parts = [part.get_object() for part in contents.get_object()]
        else:
            parts = [contents.get_object()]
        chunks.extend(part.data for part in parts)
    text = b"\n".join(chunks).decode("latin-1")
    return re.sub(r"\\([0-7]{3})", lambda m: chr(int(m.group(1), 8)), text)


def perms(pdf):
    """The /P flags of an encrypted PDF (bit 3 print, 4 modify, 5 copy)."""
    from pyhanko.pdf_utils.reader import PdfFileReader

    reader = PdfFileReader(io.BytesIO(pdf))
    return int(reader.trailer["/Encrypt"]["/P"]) & 0xFFFFFFFF


# Opens nowhere: a PDF header and nothing a reader can use.
BROKEN_PDF = b"%PDF-1.7\n" + b"\x00garbage" * 50
