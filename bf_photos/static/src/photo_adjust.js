/**
 * The arithmetic of "Adjust" (18.0.10.0.0), line for line as models/photo_adjust.py: the
 * viewer's live preview and the retouched file must be the same picture. Change both together;
 * the banc walkthrough compares them pixel for pixel.
 */

// name: [lowest, highest, neutral]
export const RANGES = {
    rotate: [0, 270, 0],
    straighten: [-10, 10, 0],
    exposure: [-2, 2, 0],
    contrast: [-100, 100, 0],
    shadows: [0, 100, 0],
    highlights: [0, 100, 0],
    saturation: [-100, 100, 0],
    temperature: [-100, 100, 0],
    hue: [-180, 180, 0],
};
export const TONES = ["exposure", "contrast", "shadows", "highlights", "saturation", "temperature", "hue"];
const LUMA = [0.2126, 0.7152, 0.0722];
const SHADOW_STRENGTH = 1.5;
const HIGHLIGHT_STRENGTH = 1.5;
const TEMPERATURE_STRENGTH = 0.15;

export function clean(edits) {
    const out = {};
    for (const [name, [lo, hi, neutral]] of Object.entries(RANGES)) {
        let value = (edits || {})[name];
        value = value === undefined || value === null || value === false || value === "" ? neutral : Number(value);
        if (name === "rotate") {
            // half up, then %: a quarter turn, 0 to 270, as photo_adjust.py
            value = ((Math.floor(value / 90 + 0.5) % 4) + 4) % 4 * 90;
        } else {
            value = Math.min(Math.max(value, lo), hi);
        }
        out[name] = value;
    }
    return out;
}

export function hasTones(edits) {
    const e = clean(edits);
    return TONES.some((name) => Math.abs(e[name]) > 1e-9);
}

export function tone(v, edits) {
    const e = clean(edits);
    v = v * 2 ** e.exposure;
    v = Math.min(Math.max(v, 0), 1);
    const s = (e.shadows / 100) * SHADOW_STRENGTH;
    v = v + s * v * (1 - v) ** 2;
    const h = (e.highlights / 100) * HIGHLIGHT_STRENGTH;
    v = v - h * v * v * (1 - v);
    const k = 2 ** (e.contrast / 100);
    v = (v - 0.5) * k + 0.5;
    return Math.min(Math.max(v, 0), 1);
}

export function toneCurve(edits, size = 256) {
    const e = clean(edits);
    return Array.from({ length: size }, (_, i) => tone(i / (size - 1), e));
}

function mul(a, b) {
    return [0, 1, 2].map((i) => [0, 1, 2].map((j) => a[i][0] * b[0][j] + a[i][1] * b[1][j] + a[i][2] * b[2][j]));
}

export function colorMatrix(edits) {
    const e = clean(edits);
    const [r, g, b] = LUMA;
    const s = 1 + e.saturation / 100;
    const sat = [
        [r + (1 - r) * s, g - g * s, b - b * s],
        [r - r * s, g + (1 - g) * s, b - b * s],
        [r - r * s, g - g * s, b + (1 - b) * s],
    ];
    const a = (e.hue * Math.PI) / 180;
    const c = Math.cos(a);
    const n = Math.sin(a);
    const hue = [
        [0.213 + c * 0.787 - n * 0.213, 0.715 - c * 0.715 - n * 0.715, 0.072 - c * 0.072 + n * 0.928],
        [0.213 - c * 0.213 + n * 0.143, 0.715 + c * 0.285 + n * 0.14, 0.072 - c * 0.072 - n * 0.283],
        [0.213 - c * 0.213 - n * 0.787, 0.715 - c * 0.715 + n * 0.715, 0.072 + c * 0.928 + n * 0.072],
    ];
    const t = (e.temperature / 100) * TEMPERATURE_STRENGTH;
    const temp = [[1 + t, 0, 0], [0, 1, 0], [0, 0, 1 - t]];
    return mul(temp, mul(hue, sat));
}

export function isIdentity(matrix, tol = 1e-9) {
    return [0, 1, 2].every((i) => [0, 1, 2].every((j) => Math.abs(matrix[i][j] - (i === j ? 1 : 0)) <= tol));
}

export function turnedSize(width, height, rotate) {
    return [90, 270].includes(clean({ rotate }).rotate) ? [height, width] : [width, height];
}

export function straightenZoom(width, height, degrees) {
    const a = (Math.abs(degrees) * Math.PI) / 180;
    if (!a) {
        return 1;
    }
    return Math.cos(a) + Math.max(width / height, height / width) * Math.sin(a);
}

const round5 = (v) => Math.round(v * 1e5) / 1e5;

export function turnBox(box, quarters) {
    let { x, y, w, h } = box;
    for (let i = 0; i < ((quarters % 4) + 4) % 4; i++) {
        [x, y, w, h] = [1 - y - h, x, h, w];
    }
    return { x: round5(x), y: round5(y), w: round5(w), h: round5(h) };
}

/** The tones of the live preview, on canvas pixels: the curve, then the matrix, rounded and
 * clamped as ImageMagick's 8-bit output. `src` is an ImageData; a new one comes back. */
export function applyTones(src, edits) {
    const curve = toneCurve(edits);
    const m = colorMatrix(edits);
    const p = m.map((row) => row.map((coef) => Float32Array.from(curve, (v) => coef * v * 255)));
    const s = src.data;
    const out = new ImageData(src.width, src.height);
    const d = out.data;
    for (let i = 0; i < s.length; i += 4) {
        const r = s[i];
        const g = s[i + 1];
        const b = s[i + 2];
        d[i] = p[0][0][r] + p[0][1][g] + p[0][2][b];
        d[i + 1] = p[1][0][r] + p[1][1][g] + p[1][2][b];
        d[i + 2] = p[2][0][r] + p[2][1][g] + p[2][2][b];
        d[i + 3] = s[i + 3];
    }
    return out;
}
