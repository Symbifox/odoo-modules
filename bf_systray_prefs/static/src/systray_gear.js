/** @odoo-module **/
import { Component, useRef, useState } from "@odoo/owl";
import { registry } from "@web/core/registry";
import { useService } from "@web/core/utils/hooks";
import { Dropdown } from "@web/core/dropdown/dropdown";
import { useSortable } from "@web/core/utils/sortable_owl";
import { _t } from "@web/core/l10n/translation";
import { GEAR_KEY, arrange, baseItems } from "@bf_systray_prefs/navbar_patch";

// Friendly display names for well-known systray keys. The menu itself is built
// dynamically from whatever is registered, so any key NOT listed here simply
// falls back to a humanized version of its registry key. This keeps the module
// generic (it works on a vanilla Odoo and adapts to whatever is installed)
// while still showing nice labels for common entries.
const LABELS = {
    // Standard Odoo (keys of Odoo 18; the 1.1 ones never matched)
    "mail.messaging_menu": _t("Messaging"),
    "mail.activity_menu": _t("Activities"),
    "discuss.CallMenu": _t("Calls"),
    "mail.systray.MessagingMenu": _t("Messaging"),
    "mail.systray.ActivityMenu": _t("Activities"),
    // Common companion modules (label overrides only — not dependencies)
    TimerMenu: _t("Timer"),
    "bf_sms_archive.Systray": "SMS",
    BfEmailSystray: _t("Email"),
    BfWebmailMenu: "Webmail",
    BfNoteSystray: "Notes",
    UniversalSearch: _t("Universal search"),
    "bf_nextcloud_browser.launcher": "Nextcloud",
    "bf_gamification.Systray": "Gamification",
    ClaudeChat: "Gen",
    BFDarkModeSystrayItem: _t("Dark mode"),
    "bf_media_player": _t("Media player"),
    "bf_nextcloud_browser.panel": "Nextcloud",
    "bf_bookmarks.systray": _t("Bookmarks"),
    "bf_calculator.CalculatorSystray": _t("Calculator"),
    "bf_metronome.Pomodoro": "Pomodoro",
};

// Turn a registry key into a readable label: keep the last dotted segment,
// split camelCase and snake/kebab case, and capitalize.
function humanize(key) {
    const last = String(key).split(".").pop();
    const spaced = last
        .replace(/([a-z0-9])([A-Z])/g, "$1 $2")
        .replace(/[_-]+/g, " ")
        .trim();
    return spaced ? spaced.charAt(0).toUpperCase() + spaced.slice(1) : String(key);
}

/**
 * The list inside the gear menu. Its own component on purpose: Odoo 18 renders a
 * dropdown's content in a popover, mounted at each opening. A sortable hooked on
 * the gear itself would find no list at mount (menu closed) and never attach.
 * Mounted with the content, it attaches every time.
 */
class SystrayGearList extends Component {
    static template = "bf_systray_prefs.GearList";
    static props = [];

    setup() {
        this.prefs = useService("bf_systray_prefs");
        this.state = useState(this.prefs.state);
        this.places = [
            { place: "bar", icon: "fa-eye", title: _t("In the bar") },
            { place: "more", icon: "fa-ellipsis-h", title: _t("In the More band") },
            { place: "hidden", icon: "fa-eye-slash", title: _t("Hidden") },
        ];
        this.list = useRef("list");
        // Drag a row to choose where its icon sits, left to right.
        useSortable({
            ref: this.list,
            elements: ".o_bf_systray_pref_row",
            handle: ".o_bf_systray_pref_handle",
            cursor: "grabbing",
            onDrop: ({ element, previous, next }) => this.onDrop(element, previous, next),
        });
    }

    /** Every movable icon, in the user's order, hidden ones included. */
    get items() {
        return arrange(baseItems(this.env), this.state, []).ordered.map((item) => ({
            key: item.key,
            label: LABELS[item.key] || humanize(item.key),
        }));
    }

    placeOf(key) {
        return this.prefs.placeOf(key);
    }

    /** Moved to More by the automatic fit, not by the user. */
    isAutoMoved(key) {
        return this.placeOf(key) === "bar" && this.state.overflow.includes(key);
    }

    setPlace(key, place) {
        this.prefs.setPlace(key, place);
    }

    onDrop(element, previous, next) {
        const keys = this.items.map((item) => item.key);
        const moved = element.dataset.key;
        const rest = keys.filter((key) => key !== moved);
        let at = rest.length;
        if (next && next.dataset.key) {
            at = rest.indexOf(next.dataset.key);
        } else if (previous && previous.dataset.key) {
            at = rest.indexOf(previous.dataset.key) + 1;
        }
        rest.splice(at < 0 ? rest.length : at, 0, moved);
        this.prefs.setOrder(rest);
    }

    toggleAuto() {
        this.prefs.setAuto(!this.state.auto);
    }
}

class SystrayGear extends Component {
    static template = "bf_systray_prefs.Gear";
    static components = { Dropdown, SystrayGearList };
    static props = [];
}

export const systrayGearItem = { Component: SystrayGear };
registry.category("systray").add(GEAR_KEY, systrayGearItem, { sequence: 1 });
