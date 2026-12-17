/** @odoo-module **/
/* 18.0.11.0.0: the same four views on every photo screen, at the same place, on the same photos.
 *
 * Mosaic and Map are the mosaic's own modes; Pipeline and List are Odoo views. Going from one to
 * another keeps what was shown (the mosaic's tab and search, the Pipeline's or the List's search),
 * as a domain the next view opens on. ⌨ lists the keyboard shortcuts of the mosaic and its viewer. */
import { Component, useState } from "@odoo/owl";
import { _t } from "@web/core/l10n/translation";
import { useService } from "@web/core/utils/hooks";

export const PHOTO_MODEL = "bf.photo.contribution";

export function photoShortcuts(retouch = true) {
    /* `retouch`: the retouch service runs here (E and R ask it); without it they do nothing. */
    const keys = [
        ["P", _t("Keep")],
        ["X", _t("Set it aside")],
        ["U", _t("Reconsider")],
        ["0 – 5", _t("Stars")],
        ["6 – 9", _t("Colour label: red, yellow, green, blue")],
        ["E", _t("🪄 Enhance the image")],
        ["R", _t("Adjust: turn, straighten, crop, light and colour (in the viewer)")],
        ["B", _t("Before / after (in the viewer)")],
        ["C", _t("Compare 2 to 4 selected photos")],
        ["D", _t("Download")],
        ["Ctrl+A", _t("Select all")],
        ["← →", _t("Previous, next")],
        ["Esc", _t("Close")],
    ];
    return retouch ? keys : keys.filter(([key]) => key !== "E" && key !== "R");
}

/** Open `view` (mosaic, map, pipeline, list) on the photos of `domain`. */
export async function openPhotoView({ action, orm }, view, domain, extra = {}) {
    if (view === "mosaic" || view === "map") {
        return action.doAction({
            type: "ir.actions.client",
            tag: "bf_photos.candidates_mosaic",
            name: view === "map" ? _t("Map") : _t("Photos"),
            params: { mode: view === "map" ? "map" : "grid", domain: domain || [], filter: "all", ...extra },
        });
    }
    const act = await orm.call(PHOTO_MODEL, "action_open_view", [view, domain || []]);
    return action.doAction(act);
}

export class PhotoViewSwitcher extends Component {
    static template = "bf_photos.PhotoViewSwitcher";
    static props = {
        current: { type: String, optional: true },
        onSwitch: Function,
        help: { type: Boolean, optional: true },
        onHelp: { type: Function, optional: true },
    };

    setup() {
        // a screen without its own help bar (Pipeline, List) shows the shortcuts here
        this.state = useState({ help: false, retouch: false });
        this.orm = useService("orm");
    }

    get views() {
        return [
            ["mosaic", _t("Mosaic"), "fa-th"],
            ["pipeline", _t("Pipeline"), "fa-columns"],
            ["list", _t("List"), "fa-list"],
            ["map", _t("Map"), "fa-map-o"],
        ];
    }

    get shortcuts() {
        return photoShortcuts(this.state.retouch);
    }

    async toggleHelp() {
        if (this.props.onHelp) {
            this.props.onHelp();
            return;
        }
        if (!this.state.help && !this.asked) {
            // E and R ask the retouch service: listed only where it runs (not listed if unsure)
            try {
                this.state.retouch = await this.orm.call(PHOTO_MODEL, "retouch_service_enabled", []);
                this.asked = true;
            } catch {
                this.state.retouch = false;
            }
        }
        this.state.help = !this.state.help;
    }
}
