/** @odoo-module **/

import { registry } from "@web/core/registry";
import { Component, useState, useRef, onWillStart } from "@odoo/owl";
import { useService } from "@web/core/utils/hooks";
import { useSortable } from "@web/core/utils/sortable_owl";
import { _t } from "@web/core/l10n/translation";
import { BfDashboard } from "./bf_dashboard";

// Server-side the same pattern guards every saved key (bf_home_layout.KEY_RE).
// Checked again here because a key ends up inside a CSS selector.
const KEY_RE = /^[a-z0-9_.-]{1,64}$/;

/**
 * Symbifox home screen.
 *
 * The server hands back only the bands that have something to say, already
 * sorted by who is blocked, so this component renders what it is given rather
 * than deciding what matters. Every row carries the model and domain that
 * resolves it, which is what keeps the figures from being dead statistics.
 */
export class BfHome extends Component {
    static template = "bf_home.Home";
    static props = ["*"];
    // The figure tiles come from bf_dashboard, absorbed here on 2026-08-30
    // Kept as its own component rather than folded into a band:
    // it carries its own RPC, its own loading state, and five xpath extensions
    // from satellite modules. A band that fails leaves the rest of the screen
    // standing, and so do these tiles.
    static components = { BfDashboard };

    setup() {
        this.orm = useService("orm");
        this.action = useService("action");
        this.notification = useService("notification");
        this.menus = useService("menu");
        this.state = useState({
            data: null, loading: true, error: null,
            // The user's arrangement, and the draft being edited.
            layout: { catalogue: [], blocks: [], source: "module" },
            editing: false, saving: false, draft: [], dashKey: 1,
            // Le widget « Raccourcis et notes ».
            noteDraft: "", padBusy: false,
        });
        // Labels of blocks found on screen but not in the server catalogue: a
        // satellite band or tile that names itself with data-bfh-label.
        this.foundLabels = {};
        this.gridRef = useRef("grid");
        this.edListRef = useRef("edList");

        useSortable({
            ref: this.edListRef,
            elements: ".bfh-ed-item",
            handle: ".bfh-ed-handle",
            cursor: "grabbing",
            onDrop: ({ element, previous }) => this.dropAfter(
                element.dataset.key, previous ? previous.dataset.key : null),
        });

        onWillStart(async () => {
            await Promise.all([this.load(), this.loadLayout()]);
        });
    }

    // ------------------------------------------------------------ layout
    async loadLayout() {
        try {
            this.state.layout = await this.orm.call("bf.home", "get_home_layout", []);
        } catch {
            // A layout that cannot load leaves the module's order on screen.
            // The home itself must not fail for an arrangement.
        }
    }

    /** The arrangement as a style sheet: CSS order and display, nothing rebuilt. */
    get layoutCss() {
        const blocks = this.state.editing ? this.state.draft : this.state.layout.blocks;
        return (blocks || [])
            .filter((b) => KEY_RE.test(b.key))
            .map((b, i) => `.bfh-grid [data-bfh-key="${b.key}"]{order:${i + 1}!important`
                + (b.hidden && !this.state.editing ? ";display:none!important" : "")
                + (b.hidden && this.state.editing ? ";opacity:.35" : "") + "}")
            .join("\n");
    }

    startEdit() {
        const draft = this.state.layout.blocks.map((b) => ({ ...b }));
        const known = new Set(draft.map((b) => b.key));
        // Blocks on screen that the catalogue does not name join the end of
        // the list, so a satellite's tile can be moved without being declared.
        for (const el of this.gridRef.el?.querySelectorAll("[data-bfh-key]") || []) {
            const key = el.dataset.bfhKey;
            if (KEY_RE.test(key) && !known.has(key)) {
                known.add(key);
                draft.push({ key, hidden: false });
            }
            if (el.dataset.bfhLabel) {
                this.foundLabels[key] = el.dataset.bfhLabel;
            }
        }
        this.state.draft = draft;
        this.state.editing = true;
    }

    cancelEdit() {
        this.state.editing = false;
    }

    labelOf(key) {
        const c = this.state.layout.catalogue.find((c) => c.key === key);
        return c ? c.label : this.foundLabels[key] || key;
    }

    kindOf(key) {
        const c = this.state.layout.catalogue.find((c) => c.key === key);
        return c ? c.kind : "";
    }

    eyeLabel(b) {
        return b.hidden ? _t("Show") : _t("Hide");
    }

    isRendered(key) {
        return !!this.gridRef.el?.querySelector(`[data-bfh-key="${key}"]`);
    }

    /** What the editor says under a block that is not on screen. */
    absentNote(b) {
        if (this.isRendered(b.key)) {
            return "";
        }
        // Un widget masqué n'est pas calculé : il paraîtra à l'enregistrement.
        const saved = this.state.layout.blocks.find((x) => x.key === b.key);
        if (b.key.startsWith("widget_") && (!saved || saved.hidden)) {
            return b.hidden ? "" : _t("appears once saved");
        }
        return _t("nothing to show right now");
    }

    removeLabel(sc) {
        return _t("Remove %s", this.menuLabel(sc.menu_id));
    }

    weekLabel(w) {
        return `${w.total} · ` + w.days.map((d) => `${d.label} ${d.hours}`).join(", ");
    }

    move(index, delta) {
        const draft = this.state.draft;
        const to = index + delta;
        if (to < 0 || to >= draft.length) {
            return;
        }
        const [b] = draft.splice(index, 1);
        draft.splice(to, 0, b);
    }

    dropAfter(key, previousKey) {
        const draft = this.state.draft;
        const from = draft.findIndex((b) => b.key === key);
        if (from < 0) {
            return;
        }
        const [b] = draft.splice(from, 1);
        const to = previousKey === null ? 0 : draft.findIndex((x) => x.key === previousKey) + 1;
        draft.splice(to, 0, b);
    }

    toggle(index) {
        this.state.draft[index].hidden = !this.state.draft[index].hidden;
    }

    async saveLayout() {
        await this.callLayout("save_home_layout", [this.plainDraft()], _t("Your home layout is saved."));
    }

    async resetLayout() {
        await this.callLayout("reset_home_layout", [], _t("Your home is back to the default layout."));
    }

    async saveDefault() {
        await this.callLayout("save_default_home_layout", [this.plainDraft()],
            _t("This layout is now the default for every account without its own."));
    }

    async clearDefault() {
        await this.callLayout("save_default_home_layout", [[]], _t("The default layout is removed."));
    }

    plainDraft() {
        return this.state.draft.map((b) => ({ key: b.key, hidden: !!b.hidden }));
    }

    async callLayout(method, args, message) {
        // Un double clic à la première sauvegarde lançait deux créations, et la
        // seconde butait sur unique(user_id) : une erreur pour rien.
        if (this.state.saving) {
            return;
        }
        this.state.saving = true;
        try {
            this.state.layout = await this.orm.call("bf.home", method, args);
            this.state.editing = false;
            this.notification.add(message, { type: "success" });
            // Le serveur ne calcule que les widgets montrés : un widget qu'on
            // vient d'ajouter n'a pas encore de données. Relecture discrète,
            // sans l'écran « Chargement ».
            await this.reloadData();
        } catch (e) {
            this.notification.add(e?.data?.message || e?.message || String(e), { type: "danger" });
        } finally {
            this.state.saving = false;
        }
    }

    /** Reload the bands and remount the figures, which carry their own RPC. */
    async refresh() {
        this.state.dashKey++;
        await this.load();
    }

    async reloadData() {
        try {
            this.state.data = await this.orm.call("bf.home", "get_home_data", []);
        } catch {
            // L'écran en place reste ; « Actualiser » refera l'essai.
        }
    }

    async load() {
        this.state.loading = true;
        this.state.error = null;
        try {
            this.state.data = await this.orm.call("bf.home", "get_home_data", []);
        } catch (e) {
            // A collector that fails server-side already degrades to an empty
            // band, so reaching here means the call itself failed. Say so
            // plainly instead of rendering a blank screen that looks like a
            // quiet morning.
            //
            // The payload is on e.data, not e.message: makeErrorFromResponse()
            // assigns error.data = response.data and error.message = the
            // envelope string "Odoo Server Error". Reading e.message.data
            // therefore yielded undefined every single time and this always
            // fell through to the envelope, so the one line meant to explain
            // the failure said nothing at all.
            this.state.error = e?.data?.message || e?.message || String(e);
        } finally {
            this.state.loading = false;
        }
    }

    /** Open the filtered list behind a figure. */
    openRow(row) {
        if (!row.model) {
            return;
        }
        if (row.res_id) {
            this.action.doAction({
                type: "ir.actions.act_window",
                res_model: row.model,
                res_id: row.res_id,
                views: [[false, "form"]],
                target: "current",
            });
            return;
        }
        this.action.doAction({
            type: "ir.actions.act_window",
            name: row.title,
            res_model: row.model,
            domain: row.domain || [],
            views: [[false, "list"], [false, "form"]],
            target: "current",
        });
    }

    openPanel(panel) {
        if (!panel.model) {
            return;
        }
        this.action.doAction({
            type: "ir.actions.act_window",
            name: panel.title,
            res_model: panel.model,
            views: [[false, "list"], [false, "form"]],
            target: "current",
        });
    }

    // ----------------------------------------------------------- widgets
    openWidget(w) {
        const kanban = w.model === "crm.lead" ? [[false, "kanban"]] : [];
        this.action.doAction({
            type: "ir.actions.act_window",
            name: w.title,
            res_model: w.model,
            domain: w.domain || [],
            views: [...kanban, [false, "list"], [false, "form"]],
            target: "current",
        });
    }

    openStage(w, stage) {
        this.openWidget({ ...w, title: stage.name,
            domain: [...(w.domain || []), ["stage_id", "=", stage.id || false]] });
    }

    openRecord(model, id) {
        this.action.doAction({
            type: "ir.actions.act_window",
            res_model: model,
            res_id: id,
            views: [[false, "form"]],
            target: "current",
        });
    }

    /** A shortcut is shown only if its menu is still one this user sees. */
    menuOf(id) {
        return this.menus.getMenu(id);
    }

    menuLabel(id) {
        const menu = this.menus.getMenu(id);
        const app = menu.appID && this.menus.getMenu(menu.appID);
        return app && app.id !== menu.id ? `${app.name} / ${menu.name}` : menu.name;
    }

    openMenu(id) {
        this.menus.selectMenu(id);
    }

    /** Every menu that opens something, grouped by app, from the menus this user sees. */
    get shortcutChoices() {
        if (!this._choices) {
            const walk = (id, path, out) => {
                const m = this.menus.getMenu(id);
                if (!m) {
                    return;
                }
                const name = path ? `${path} / ${m.name}` : m.name;
                if (m.actionID) {
                    out.push({ id: m.id, name });
                }
                for (const child of m.children || []) {
                    walk(child, name, out);
                }
            };
            this._choices = this.menus.getApps().map((app) => {
                const menus = [];
                if (app.actionID) {
                    menus.push({ id: app.id, name: app.name });
                }
                for (const child of app.children || []) {
                    walk(child, "", menus);
                }
                return { id: app.id, name: app.name, menus };
            }).filter((app) => app.menus.length);
        }
        return this._choices;
    }

    setPad(pads) {
        const widgets = this.state.data.widgets || [];
        const i = widgets.findIndex((w) => w.key === "widget_pad");
        if (i >= 0 && pads.length) {
            widgets[i] = pads[0];
        }
    }

    async callPad(method, args, message) {
        if (this.state.padBusy) {
            return false;
        }
        this.state.padBusy = true;
        try {
            this.setPad(await this.orm.call("bf.home", method, args));
            if (message) {
                this.notification.add(message, { type: "success" });
            }
            return true;
        } catch (e) {
            this.notification.add(e?.data?.message || e?.message || String(e), { type: "danger" });
            return false;
        } finally {
            this.state.padBusy = false;
        }
    }

    async addShortcut(ev) {
        const id = parseInt(ev.target.value, 10);
        ev.target.value = "";
        if (id) {
            await this.callPad("add_home_shortcut", [id]);
        }
    }

    async removeShortcut(id) {
        await this.callPad("remove_home_shortcut", [id]);
    }

    async addNote() {
        const text = this.state.noteDraft.trim();
        if (text && await this.callPad("add_home_note", [text], _t("Note added to your notepad."))) {
            this.state.noteDraft = "";
        }
    }

    iconUrl(module) {
        return `/${module}/static/description/icon.png`;
    }
}

registry.category("actions").add("bf_home", BfHome);
