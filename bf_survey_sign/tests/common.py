import base64
import io

from PIL import Image, ImageDraw


def png_b64(blank=False, size=(300, 100), color=None, trailing=b""):
    """A PNG like the pad sends: transparent, with a stroke unless blank.

    ``color`` fills the whole image with one opaque color instead, and
    ``trailing`` appends bytes after the end of the PNG.
    """
    img = Image.new("RGBA", size, color or (0, 0, 0, 0))
    if not blank and not color:
        ImageDraw.Draw(img).line([(20, 60), (120, 30), (220, 70)], fill=(17, 24, 31, 255), width=4)
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return base64.b64encode(buf.getvalue() + trailing).decode("ascii")


def jpeg_b64():
    """A real signature, but as a JPEG: only the PNG rule of bf_sign refuses it."""
    img = Image.new("RGB", (120, 40), (255, 255, 255))
    ImageDraw.Draw(img).line([(10, 30), (60, 10), (110, 30)], fill=(17, 24, 31), width=4)
    buf = io.BytesIO()
    img.save(buf, format="JPEG")
    return base64.b64encode(buf.getvalue()).decode("ascii")


def data_uri(b64):
    return "data:image/png;base64," + b64
