/** @odoo-module **/

import publicWidget from "@web/legacy/js/public/public_widget";
import { loadJS } from "@web/core/assets";
import { _t } from "@web/core/l10n/translation";
import "@survey/js/survey_form";

// The bf_sign pad, inside a survey page: draw, type a name in one of the
// three bf_sign fonts, or upload an image. Everything ends up painted on the
// canvas, and the canvas is what is sent, as a PNG.
const PAD_LIB = "/web/static/lib/signature_pad/signature_pad.umd.js";
const FONTS = ["Caveat", "Dancing Script", "Great Vibes"];
const INK = "#11181f";
// Same thresholds as INK_* in models/survey_question.py.
const INK_MIN_ALPHA = 32;
const INK_MAX_LIGHTNESS = 200;
const INK_MIN_PIXELS = 10;

class BfSurveySignaturePad {
    constructor(el) {
        this.el = el;
        this.canvas = el.querySelector(".o_bf_sign_pad");
        this.nameInput = el.querySelector(".o_bf_sign_name");
        this.typedInput = el.querySelector(".o_bf_sign_typed");
        this.fontSelect = el.querySelector(".o_bf_sign_font");
        this.fileInput = el.querySelector(".o_bf_sign_file");
        this.hint = el.querySelector(".o_bf_sign_hint");
        this.notice = el.querySelector(".o_bf_sign_notice");
        this.mode = "draw";
        this.uploaded = false;
        this.typed = false;
        // A response that already holds a signature shows it, and sends
        // "keep" until the respondent chooses to sign again.
        this.keep = el.dataset.stored === "1";
        this.pad = null;
        this.destroyed = false;
    }

    async start() {
        try {
            await loadJS(PAD_LIB);
        } catch {
            this._notify(_t("The signature box could not be loaded. Reload the page and try again."));
            return;
        }
        // The page may have been swapped while the library loaded.
        if (this.destroyed || !this.el.isConnected) {
            return;
        }
        this.pad = new window.SignaturePad(this.canvas, { penColor: INK });
        this.pad.addEventListener("beginStroke", () => this._toggleHint(false));
        this.pad.addEventListener("endStroke", () => this._toggleHint(this._isEmpty()));
        // The pad may be laid out after this point (hidden "Sign again"
        // block, page fading in): size the canvas whenever it gets a width.
        this._resizeObserver = new ResizeObserver(() => this._resize());
        this._resizeObserver.observe(this.canvas);
        this._resize();
        if (document.fonts && document.fonts.load) {
            FONTS.forEach((f) => document.fonts.load(`48px '${f}'`));
        }
        this.el.querySelectorAll("[data-bf-sign-mode]").forEach((btn) => {
            btn.addEventListener("click", () => this._setMode(btn.dataset.bfSignMode));
        });
        this.el.querySelector(".o_bf_sign_clear")?.addEventListener("click", () => this._clear());
        this.el.querySelector(".o_bf_sign_redo")?.addEventListener("click", () => this._signAgain());
        this.typedInput?.addEventListener("input", () => this._renderTyped());
        this.fontSelect?.addEventListener("change", () => this._renderTyped());
        this.fileInput?.addEventListener("change", () => this._loadImage(this.fileInput.files?.[0]));
        if (this.keep && this.nameInput) {
            this.nameInput.readOnly = true;
        }
    }

    destroy() {
        this.destroyed = true;
        this._resizeObserver?.disconnect();
        this.pad?.off();
    }

    _notify(message) {
        if (this.notice) {
            this.notice.textContent = message || "";
        }
    }

    /**
     * The same rules as the server, checked before sending: when the server
     * refuses one question of a page, it has already saved the others, and a
     * survey that does not let people go back then refuses to overwrite them
     * on the next attempt. The page could never be sent again.
     */
    error(required) {
        if (this.keep) {
            return null;
        }
        const name = this.nameInput ? this.nameInput.value.trim() : "";
        const empty = this._isEmpty() || !this._hasInk();
        if (!name && empty) {
            return required ? this.el.dataset.constrErrorMsg || _t("Please sign in the box.") : null;
        }
        if (empty) {
            return _t("Please sign in the box.");
        }
        if (this.nameInput && !name) {
            return _t("Please enter your name.");
        }
        const maxBytes = parseInt(this.el.dataset.maxBytes || "0", 10);
        const data = this.canvas.toDataURL("image/png");
        if (maxBytes && (data.length - data.indexOf(",") - 1) * 0.75 > maxBytes) {
            return _t("The signature image is too large.");
        }
        return null;
    }

    /**
     * The server's ink test, on the canvas: at least INK_MIN_PIXELS pixels
     * that are visible and not light. An untouched pad, a typed name made of
     * invisible characters or a white image fitted in the box have none.
     */
    _hasInk() {
        if (!this.pad || !this.canvas.width || !this.canvas.height) {
            return false;
        }
        const pixels = this.canvas.getContext("2d").getImageData(
            0, 0, this.canvas.width, this.canvas.height).data;
        let ink = 0;
        for (let i = 0; i < pixels.length && ink < INK_MIN_PIXELS; i += 4) {
            const lightness = 0.299 * pixels[i] + 0.587 * pixels[i + 1] + 0.114 * pixels[i + 2];
            if (pixels[i + 3] >= INK_MIN_ALPHA && lightness < INK_MAX_LIGHTNESS) {
                ink++;
            }
        }
        return ink >= INK_MIN_PIXELS;
    }

    // ------------------------------------------------------------------
    // What the form sends
    // ------------------------------------------------------------------

    value() {
        if (this.keep) {
            return { keep: true };
        }
        const name = this.nameInput ? this.nameInput.value.trim() : "";
        const image = this._isEmpty() ? "" : this.canvas.toDataURL("image/png");
        if (!name && !image) {
            return "";
        }
        return { name, image, mode: this.mode };
    }

    // ------------------------------------------------------------------
    // Pad
    // ------------------------------------------------------------------

    _isEmpty() {
        if (this.mode === "type") {
            return !this.typed;
        }
        if (this.mode === "upload") {
            return !this.uploaded;
        }
        return !this.pad || this.pad.isEmpty();
    }

    _toggleHint(show) {
        if (this.hint) {
            this.hint.classList.toggle("d-none", !show);
        }
    }

    _resize() {
        const width = this.canvas.offsetWidth;
        const height = this.canvas.offsetHeight;
        if (!width || !height || !this.pad) {
            return;
        }
        const ratio = Math.max(window.devicePixelRatio || 1, 1);
        if (this.canvas.width === Math.round(width * ratio)) {
            return;
        }
        // Resizing a canvas wipes it: keep the strokes, repaint the rest.
        const strokes = this.pad.toData();
        this.canvas.width = Math.round(width * ratio);
        this.canvas.height = Math.round(height * ratio);
        this.canvas.getContext("2d").scale(ratio, ratio);
        this.pad.clear();
        if (this.mode === "draw" && strokes.length) {
            this.pad.fromData(strokes);
        } else if (this.mode === "type") {
            this._renderTyped();
        } else if (this.mode === "upload" && this._image) {
            this._paintImage(this._image);
        }
    }

    _setMode(mode) {
        this.mode = mode;
        this.uploaded = false;
        this.typed = false;
        this._image = null;
        this.el.querySelectorAll("[data-bf-sign-mode]").forEach((btn) => {
            btn.classList.toggle("active", btn.dataset.bfSignMode === mode);
        });
        this.el.querySelector(".o_bf_sign_type_row")?.classList.toggle("d-none", mode !== "type");
        this.el.querySelector(".o_bf_sign_upload_row")?.classList.toggle("d-none", mode !== "upload");
        if (this.fileInput) {
            this.fileInput.value = "";
        }
        this.pad.clear();
        if (mode === "draw") {
            this.pad.on();
        } else {
            this.pad.off();
        }
        if (mode === "type") {
            if (this.typedInput && !this.typedInput.value && this.nameInput) {
                this.typedInput.value = this.nameInput.value;
            }
            this._renderTyped();
            this.typedInput?.focus();
        }
        this._toggleHint(mode === "draw");
    }

    _clear() {
        this.pad.clear();
        this.uploaded = false;
        this.typed = false;
        this._image = null;
        if (this.mode === "type" && this.typedInput) {
            this.typedInput.value = "";
        }
        if (this.fileInput) {
            this.fileInput.value = "";
        }
        this._toggleHint(this.mode === "draw");
    }

    _signAgain() {
        this.keep = false;
        this.el.querySelector(".o_bf_sign_stored")?.classList.add("d-none");
        this.el.querySelector(".o_bf_sign_pad_block")?.classList.remove("d-none");
        if (this.nameInput) {
            this.nameInput.readOnly = false;
        }
        this._resize();
    }

    _renderTyped() {
        if (this.mode !== "type") {
            return;
        }
        const name = (this.typedInput?.value || "").trim();
        const style = this.fontSelect?.value || "'Caveat', cursive";
        const draw = () => {
            this.pad.clear();
            this.typed = Boolean(name);
            if (!name) {
                return;
            }
            const ctx = this.canvas.getContext("2d");
            const w = this.canvas.offsetWidth;
            const h = this.canvas.offsetHeight;
            let size = Math.min(64, Math.floor(h * 0.5));
            ctx.fillStyle = INK;
            ctx.textAlign = "center";
            ctx.textBaseline = "middle";
            ctx.font = `${size}px ${style}`;
            while (size > 16 && ctx.measureText(name).width > w * 0.9) {
                size -= 2;
                ctx.font = `${size}px ${style}`;
            }
            ctx.fillText(name, w / 2, h / 2);
        };
        // Draw now, then again once the webfont is there, in case the first
        // paint fell back to a system font.
        draw();
        const family = (style.match(/'([^']+)'/) || [])[1];
        if (name && family && document.fonts && document.fonts.load) {
            document.fonts.load(`48px '${family}'`).then(draw, () => {});
        }
    }

    _loadImage(file) {
        this._notify("");
        if (!file) {
            return;
        }
        const reader = new FileReader();
        reader.onload = () => {
            const img = new Image();
            img.onload = () => {
                this._image = img;
                this._paintImage(img);
            };
            img.onerror = () => {
                this.uploaded = false;
                this._image = null;
                this._notify(_t("This image cannot be read. Choose a PNG or JPG file."));
                if (this.fileInput) {
                    this.fileInput.value = "";
                }
            };
            img.src = reader.result;
        };
        reader.readAsDataURL(file);
    }

    _paintImage(img) {
        this.pad.clear();
        const ctx = this.canvas.getContext("2d");
        const w = this.canvas.offsetWidth;
        const h = this.canvas.offsetHeight;
        const scale = Math.min(w / img.width, h / img.height);
        const dw = img.width * scale;
        const dh = img.height * scale;
        ctx.drawImage(img, (w - dw) / 2, (h - dh) / 2, dw, dh);
        this.uploaded = true;
    }
}

publicWidget.registry.SurveyFormWidget.include({
    start() {
        const res = this._super(...arguments);
        this._bfStartSignatures();
        return res;
    },

    destroy() {
        this._bfStopSignatures();
        return this._super(...arguments);
    },

    // The form swaps each page's HTML in place and only restarts the date
    // pickers: a signature on page 2 or later must be started from here.
    _onNextScreenDone() {
        const res = this._super(...arguments);
        // A validation error leaves the page (and its pads) in place: only
        // the pads whose page was swapped out are stopped.
        this._bfStopSignatures(false);
        this._bfStartSignatures();
        return res;
    },

    _bfStartSignatures() {
        this._bfPads = this._bfPads || [];
        this.el.querySelectorAll(".o_bf_survey_signature").forEach((el) => {
            if (el._bfPad) {
                return;
            }
            const pad = new BfSurveySignaturePad(el);
            el._bfPad = pad;
            this._bfPads.push(pad);
            pad.start();
        });
    },

    _bfStopSignatures(all = true) {
        const pads = this._bfPads || [];
        pads.filter((pad) => all || !pad.el.isConnected).forEach((pad) => pad.destroy());
        this._bfPads = all ? [] : pads.filter((pad) => pad.el.isConnected);
    },

    _validateForm($form, formData) {
        const valid = this._super(...arguments);
        const inactive = this.options.sessionInProgress ? [] : this._getInactiveConditionalQuestionIds();
        const errors = {};
        this.el.querySelectorAll(".o_bf_survey_signature").forEach((el) => {
            const questionId = el.dataset.questionId;
            if (!el._bfPad || inactive.includes(parseInt(questionId))) {
                return;
            }
            // Odoo's own rule: data-required is set when an empty mandatory
            // answer is refused on the page (people cannot go back, or the
            // survey is one page); otherwise Odoo sends them back to it.
            const wrapper = el.closest(".js_question-wrapper");
            const message = el._bfPad.error(Boolean(wrapper && wrapper.dataset.required));
            if (message) {
                errors[questionId] = message;
            }
        });
        if (Object.keys(errors).length) {
            this._showErrors(errors);
            return false;
        }
        return valid;
    },

    _prepareSubmitValues(formData, params) {
        this._super(...arguments);
        this.el.querySelectorAll(".o_bf_survey_signature").forEach((el) => {
            const value = el._bfPad ? el._bfPad.value() : "";
            if (value) {
                params[el.dataset.questionId] = value;
            }
        });
    },
});

export { BfSurveySignaturePad };
