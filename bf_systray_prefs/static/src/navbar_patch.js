/** @odoo-module **/
import { patch } from "@web/core/utils/patch";
import { NavBar } from "@web/webclient/navbar/navbar";
import { registry } from "@web/core/registry";
import { useService } from "@web/core/utils/hooks";
import { useEffect, useExternalListener, useState } from "@odoo/owl";

export const GEAR_KEY = "bf_systray_prefs.gear";
export const MORE_KEY = "bf_systray_prefs.more";
// Stay on the right, in Odoo's order: never reordered, never moved to More.
const PINNED = new Set([GEAR_KEY, MORE_KEY, "web.user_menu", "SwitchCompanyMenu", "burger_menu"]);
// Width the More button takes when it appears (px), and the room kept for the
// app sections' own "more" menu, as Odoo's NavBar.adapt reserves it.
const MORE_BUTTON_WIDTH = 40;
const SECTIONS_RESERVE = 46;
const UNKNOWN_WIDTH = 40;
const BREADCRUMBS_RESERVE = 90;

/** Systray items as Odoo itself lists them, left to right. */
export function baseItems(env) {
    return registry
        .category("systray")
        .getEntries()
        .map(([key, value]) => ({ key, ...value }))
        .filter((item) => ("isDisplayed" in item ? item.isDisplayed(env) : true))
        .reverse();
}

/**
 * Place every item from the user's layout.
 *  - ordered: the movable items (hidden ones included), in the user's order;
 *    an icon the user never placed keeps Odoo's order, on the left;
 *  - band:    what the More band shows (chosen by the user, or moved by the fit);
 *  - bar:     what the bar shows, the More button and the pinned items last.
 */
export function arrange(items, prefs, overflow = prefs.overflow || []) {
    const hidden = new Set(prefs.hidden || []);
    const more = new Set(prefs.more || []);
    const auto = new Set(overflow);
    const rank = new Map((prefs.order || []).map((key, i) => [key, i]));
    const ordered = items
        .map((item, i) => ({ item, i, r: rank.has(item.key) ? rank.get(item.key) : -1 }))
        .filter(({ item }) => !PINNED.has(item.key))
        .sort((a, b) => a.r - b.r || a.i - b.i)
        .map(({ item }) => item);
    const shown = ordered.filter((item) => !hidden.has(item.key));
    const band = shown.filter((item) => more.has(item.key) || auto.has(item.key));
    const inBar = shown.filter((item) => !more.has(item.key) && !auto.has(item.key));
    const moreItem = items.find((item) => item.key === MORE_KEY);
    const pinned = items.filter((item) => PINNED.has(item.key) && item.key !== MORE_KEY);
    return {
        ordered,
        band,
        inBar,
        bar: [...inBar, ...(moreItem && band.length ? [moreItem] : []), ...pinned],
    };
}

/** Width of each rendered systray item, read between Odoo's order markers. */
function measure(tray, widths) {
    for (const marker of tray.querySelectorAll(":scope > div[data-index]")) {
        let width = 0;
        let el = marker.nextElementSibling;
        while (el && !(el.tagName === "DIV" && el.hasAttribute("data-index"))) {
            width += el.getBoundingClientRect().width;
            el = el.nextElementSibling;
        }
        widths[marker.dataset.index] = width;
    }
}

patch(NavBar.prototype, {
    setup() {
        super.setup();
        this.bfPrefsService = useService("bf_systray_prefs");
        // Subscribe the navbar to the shared prefs so it re-renders on change.
        this.bfSystrayPrefs = useState(this.bfPrefsService.state);
        this.bfWidths = {};
        this.bfFitPending = false;
        const schedule = () => this.bfScheduleFit();
        useExternalListener(window, "resize", schedule);
        // After every render: an icon may have appeared, grown or moved.
        useEffect(schedule);
        // An icon also grows on its own, without a navbar render: a timer that
        // starts counting, a counter at 99+, a call that begins.
        useEffect(
            (tray) => {
                if (!tray || typeof ResizeObserver === "undefined") {
                    return;
                }
                const observer = new ResizeObserver(schedule);
                observer.observe(tray);
                for (const child of tray.children) {
                    observer.observe(child);
                }
                return () => observer.disconnect();
            },
            () => [this.root.el && this.root.el.querySelector(".o_menu_systray")]
        );
    },

    bfScheduleFit() {
        if (this.bfFitPending) {
            return;
        }
        this.bfFitPending = true;
        requestAnimationFrame(() => {
            this.bfFitPending = false;
            try {
                this.bfFit();
            } catch {
                // The fit is a comfort: never let it take the bar down.
            }
        });
    },

    /** Move into More, from the left, what does not fit in the bar. */
    bfFit() {
        const prefs = this.bfSystrayPrefs;
        const nav = this.root.el && this.root.el.querySelector(".o_main_navbar");
        const tray = nav && nav.querySelector(".o_menu_systray");
        if (!tray) {
            return;
        }
        if (!prefs.auto) {
            this.bfPrefsService.setOverflow([]);
            return;
        }
        measure(tray, this.bfWidths);
        const width = (key) => this.bfWidths[key] ?? UNKNOWN_WIDTH;

        let left = 0;
        let sections = 0;
        for (const child of nav.children) {
            if (child === tray) {
                continue;
            }
            if (child.classList.contains("o_menu_sections")) {
                sections = SECTIONS_RESERVE;
                continue;
            }
            left += child.getBoundingClientRect().width;
        }
        // On a phone, Odoo teleports the breadcrumbs into a `d-contents` div that
        // measures 0: keep them some room, or the back button gets crushed.
        const fil = nav.querySelector(".o_navbar_breadcrumbs");
        const breadcrumbs =
            this.ui && this.ui.isSmall && fil && fil.childElementCount ? BREADCRUMBS_RESERVE : 0;
        const available = nav.getBoundingClientRect().width - left - sections - breadcrumbs;

        // The layout as the user wants it, before any automatic move.
        const wanted = arrange(baseItems(this.env), prefs, []);
        // The More button is counted once, below, whether or not it is on screen.
        const pinned = wanted.bar.filter(
            (item) => PINNED.has(item.key) && item.key !== MORE_KEY
        );
        const candidates = wanted.inBar;
        let total =
            pinned.reduce((sum, item) => sum + width(item.key), 0) +
            candidates.reduce((sum, item) => sum + width(item.key), 0) +
            (wanted.band.length ? MORE_BUTTON_WIDTH : 0);
        const overflow = [];
        for (const item of candidates) {
            if (total <= available) {
                break;
            }
            // An empty icon (the call menu outside a call) frees nothing: moving
            // it would only hide it the day it lights up.
            if (!width(item.key)) {
                continue;
            }
            if (!overflow.length && !wanted.band.length) {
                total += MORE_BUTTON_WIDTH;
            }
            overflow.push(item.key);
            total -= width(item.key);
        }
        this.bfPrefsService.setOverflow(overflow);
    },

    get systrayItems() {
        const items = super.systrayItems;
        try {
            // Odoo's order markers carry the key, so the fit can measure each item.
            return arrange(items, this.bfSystrayPrefs).bar.map((item) => ({
                ...item,
                index: item.key,
            }));
        } catch {
            // A bug here must never take down the whole systray — fall back to all items.
            return items;
        }
    },

    // Mirror core's no-op setter so the descriptor stays get+set.
    set systrayItems(_) {},
});
