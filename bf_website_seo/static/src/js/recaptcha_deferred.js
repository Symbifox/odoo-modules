/** @odoo-module **/

/**
 * Deferred reCAPTCHA (website option, off by default).
 *
 * A newsletter form in the footer makes every page start a reCAPTCHA widget,
 * which loads ~830 KB from Google before the visitor has read anything.
 * When the website turns the option on (data-recaptcha-deferred on <html>),
 * loading waits for the first interaction with a form (focus, click, touch,
 * key) and, at the latest, for the token request when the form is sent.
 * Nothing else changes: same key, same action, same server-side check.
 *
 * loadLibs() returns an already resolved promise: some widgets wait for it in
 * willStart (website_mail follow, google_recaptcha signup). Making them wait
 * for an interaction would block their start, hence their submit handlers.
 *
 * Without the option, Odoo's standard behaviour is kept untouched.
 */

import { patch } from "@web/core/utils/patch";
import { ReCaptcha } from "@google_recaptcha/js/recaptcha";

// What counts as "starting to fill a form". The newsletter block
// (.js_subscribe) is not a <form>.
export const FORM_SELECTOR =
    "form, .js_subscribe, .s_newsletter_subscribe_form, .o_newsletter_popup, .js_follow";
const EVENTS = ["focusin", "pointerdown", "touchstart", "keydown"];

const pending = new Set();
let listening = false;

export function isDeferred() {
    return document.documentElement?.dataset?.recaptchaDeferred === "1";
}

function fireAll() {
    for (const fire of pending) {
        fire();
    }
    pending.clear();
}

function onInteraction(ev) {
    if (ev.target instanceof Element && ev.target.closest(FORM_SELECTOR)) {
        for (const name of EVENTS) {
            document.removeEventListener(name, onInteraction, true);
        }
        listening = false;
        fireAll();
    }
}

function arm(fire) {
    pending.add(fire);
    if (!listening) {
        listening = true;
        for (const name of EVENTS) {
            document.addEventListener(name, onInteraction, { capture: true, passive: true });
        }
    }
}

patch(ReCaptcha.prototype, {
    loadLibs() {
        if (!isDeferred()) {
            return super.loadLibs(...arguments);
        }
        if (!this._publicKey) {
            return false;
        }
        if (!this._deferredFire) {
            let fire;
            const fired = new Promise((resolve) => (fire = resolve));
            this._deferredFire = fire;
            // super.loadLibs() replaces this._recaptchaReady with the real
            // loading promise; getToken() waits for it after firing.
            this._recaptchaReady = fired.then(() => super.loadLibs());
            arm(fire);
        }
        return Promise.resolve(true);
    },

    async getToken(action) {
        if (this._deferredFire) {
            this._deferredFire();
            // Wait until super.loadLibs() has set its own promise.
            await this._recaptchaReady;
        }
        return super.getToken(action);
    },
});
