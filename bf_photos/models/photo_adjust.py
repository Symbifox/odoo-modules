"""The arithmetic of "Adjust" (18.0.10.0.0): one place, pure Python, no Odoo.

The viewer previews the adjustments live in the browser; the retouch script renders the file
from the original with ImageMagick. Both must give the same picture, so both take their
numbers here: the retouch script loads this file by its path, and the viewer has a line for
line copy in ``static/src/photo_adjust.js`` (the banc walkthrough compares the two, pixel
for pixel).

Order of the operations, on the original turned upright:
1. a quarter turn (``rotate``: 0, 90, 180, 270, clockwise);
2. a straightening of ``straighten`` degrees (clockwise), zoomed in just enough that no
   corner of the frame is left empty: the frame keeps its size;
3. the crop, as fractions of that frame;
4. on sRGB values: a tone curve (exposure, shadows, highlights, contrast), then a colour
   matrix (saturation, hue, temperature): ImageMagick's ``-clut`` and ``-color-matrix`` in
   the retouch, the same table and matrix on the canvas pixels in the viewer.
"""
import math

# name: (lowest, highest, neutral)
RANGES = {
    "rotate": (0, 270, 0),
    "straighten": (-10.0, 10.0, 0.0),
    "exposure": (-2.0, 2.0, 0.0),        # EV: a gain of 2 ** exposure
    "contrast": (-100.0, 100.0, 0.0),
    "shadows": (0.0, 100.0, 0.0),        # lift the shadows
    "highlights": (0.0, 100.0, 0.0),     # hold back the highlights
    "saturation": (-100.0, 100.0, 0.0),
    "temperature": (-100.0, 100.0, 0.0),  # warmer (+) or cooler (-)
    "hue": (-180.0, 180.0, 0.0),         # degrees
}
GEOMETRY = ("rotate", "straighten")
TONES = ("exposure", "contrast", "shadows", "highlights", "saturation", "temperature", "hue")
QUARTERS = (0, 90, 180, 270)
# Rec. 709 luma, as in the SVG filter specification (saturate and hueRotate).
LUMA = (0.2126, 0.7152, 0.0722)
SHADOW_STRENGTH = 1.5     # under 3, the curve stays rising
HIGHLIGHT_STRENGTH = 1.5
TEMPERATURE_STRENGTH = 0.15


def clean(edits):
    """`edits` with every known name, within its range (rotate on a quarter turn)."""
    out = {}
    for name, (lo, hi, neutral) in RANGES.items():
        value = (edits or {}).get(name, neutral)
        value = neutral if value in (None, False, "") else float(value)
        if name == "rotate":
            # half up, as Math.round in the viewer (Python's round() is half to even)
            value = math.floor(value / 90.0 + 0.5) % 4 * 90
        else:
            value = min(max(value, lo), hi)
        out[name] = value
    return out


def has_tones(edits):
    return any(abs(clean(edits)[name]) > 1e-9 for name in TONES)


def tone(v, edits):
    """The tone curve at `v` (0 to 1)."""
    e = clean(edits)
    v = v * 2.0 ** e["exposure"]
    v = min(max(v, 0.0), 1.0)
    s = e["shadows"] / 100.0 * SHADOW_STRENGTH
    v = v + s * v * (1 - v) ** 2
    h = e["highlights"] / 100.0 * HIGHLIGHT_STRENGTH
    v = v - h * v * v * (1 - v)
    k = 2.0 ** (e["contrast"] / 100.0)
    v = (v - 0.5) * k + 0.5
    return min(max(v, 0.0), 1.0)


def tone_curve(edits, size=256):
    """The curve as `size` values for the inputs 0, 1/(size-1) … 1."""
    return [tone(i / (size - 1), edits) for i in range(size)]


def _mul(a, b):
    return [[sum(a[i][k] * b[k][j] for k in range(3)) for j in range(3)] for i in range(3)]


def color_matrix(edits):
    """The 3x3 matrix (rows: R, G, B out) of saturation, then hue, then temperature."""
    e = clean(edits)
    r, g, b = LUMA
    s = 1 + e["saturation"] / 100.0
    sat = [[r + (1 - r) * s, g - g * s, b - b * s],
           [r - r * s, g + (1 - g) * s, b - b * s],
           [r - r * s, g - g * s, b + (1 - b) * s]]
    a = math.radians(e["hue"])
    c, n = math.cos(a), math.sin(a)
    # the hueRotate matrix of the SVG filter specification
    hue = [[0.213 + c * 0.787 - n * 0.213, 0.715 - c * 0.715 - n * 0.715, 0.072 - c * 0.072 + n * 0.928],
           [0.213 - c * 0.213 + n * 0.143, 0.715 + c * 0.285 + n * 0.140, 0.072 - c * 0.072 - n * 0.283],
           [0.213 - c * 0.213 - n * 0.787, 0.715 - c * 0.715 + n * 0.715, 0.072 + c * 0.928 + n * 0.072]]
    t = e["temperature"] / 100.0 * TEMPERATURE_STRENGTH
    temp = [[1 + t, 0, 0], [0, 1, 0], [0, 0, 1 - t]]
    return _mul(temp, _mul(hue, sat))


def is_identity(matrix, tol=1e-9):
    return all(abs(matrix[i][j] - (1.0 if i == j else 0.0)) <= tol for i in range(3) for j in range(3))


def turned_size(width, height, rotate):
    """The size of the original turned upright, after the quarter turn."""
    return (height, width) if clean({"rotate": rotate})["rotate"] in (90, 270) else (width, height)


def straighten_zoom(width, height, degrees):
    """How much to zoom in so that a frame of `width` x `height`, turned by `degrees`, has
    no empty corner."""
    a = math.radians(abs(degrees))
    if not a:
        return 1.0
    return math.cos(a) + max(width / height, height / width) * math.sin(a)


def turn_box(box, quarters):
    """A crop box ({x, y, w, h}, fractions) carried along `quarters` clockwise quarter turns
    of the photo (negative: anticlockwise)."""
    x, y, w, h = box["x"], box["y"], box["w"], box["h"]
    for _ in range(quarters % 4):
        x, y, w, h = 1 - y - h, x, h, w
    return {"x": round(x, 5), "y": round(y, 5), "w": round(w, 5), "h": round(h, 5)}
