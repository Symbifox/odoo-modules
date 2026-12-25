/** @odoo-module **/
/**
 * Gear menu: “Open <app> here” makes the page in view the user's start page of
 * the app it belongs to; on that very page the same item undoes it.
 *
 * Offered on a multi-record view reached from a menu: first in the breadcrumbs,
 * and its action is a menu's of the current app. A page opened from a button
 * may reuse a menu's action with a filter of its own: it has breadcrumbs, so it
 * is not offered. A form shows one record: never a start page.
 *
 * When the page is the one Odoo opens the app on, the choice is “Odoo's own
 * page” (the app itself), not the sub-menu that happens to lead there: it stays
 * right if Odoo's choice changes, and it is how a user goes back to Odoo's page
 * over a company default, also for an app whose root menu has its own action.
 */
import { DropdownItem } from "@web/core/dropdown/dropdown_item";
import { _t } from "@web/core/l10n/translation";
import { registry } from "@web/core/registry";
import { useService } from "@web/core/utils/hooks";
import { Component } from "@odoo/owl";

/** The menu of the current app that leads to the action in view, or null. */
export function startpageCandidate(menus, config) {
    const app = menus.getCurrentApp();
    if (!app || !menus.bfStartpageMine
        || config.actionType !== "ir.actions.act_window" || !config.actionId
        || !config.viewType || config.viewType === "form"
        || (config.breadcrumbs || []).length > 1) {
        return null;
    }
    const mine = menus.bfStartpageMine(app.id);
    let menu;
    if (app.actionID === config.actionId) {
        menu = app;
    } else {
        const candidates = menus.getAll().filter(
            (m) => m.appID === app.id && m.id !== app.id && m.actionID === config.actionId
        );
        menu = candidates.find((m) => mine && m.id === mine.menuId) || candidates[0];
    }
    if (!menu) {
        return null;
    }
    return { app, menu, mine };
}

export class StartpageCogItem extends Component {
    static template = "bf_startpage.StartpageCogItem";
    static components = { DropdownItem };
    static props = {};

    setup() {
        this.candidate = startpageCandidate(useService("menu"), this.env.config);
        // On a phone Odoo swaps the view for its mobile one (often kanban): the
        // view in sight is not a choice, and must not follow the user to a desk.
        this.viewType = this.env.isSmall ? false : this.env.config.viewType;
    }

    get isMine() {
        const { menu, mine } = this.candidate;
        return Boolean(mine && mine.menuId === menu.id
            && (this.env.isSmall || (mine.viewType || false) === this.viewType));
    }

    get label() {
        const name = this.candidate.app.name;
        return this.isMine ? _t("Stop opening %s here", name) : _t("Open %s here", name);
    }

    async onSelected() {
        // 🔴 The services of the env, not useService: choosing the item closes the
        // dropdown and destroys this component, and a service method protected by
        // useService never resolves once its component is gone. The choice was
        // saved, but the menus kept the old page until the next reload.
        const { menu: menus, notification, orm } = this.env.services;
        const { app, menu } = this.candidate;
        const undo = this.isMine;
        if (undo) {
            await orm.call("bf.startpage", "bf_reset_mine", [app.id]);
        } else {
            await orm.call("bf.startpage", "bf_set_mine", [app.id, menu.id, this.viewType]);
        }
        if (!(await menus.bfRefreshStartpages())) {
            notification.add(_t("Saved. It will apply the next time the page is reloaded."), {
                type: "warning",
            });
            return;
        }
        notification.add(
            undo
                ? _t("%s will open on its usual page again.", app.name)
                : _t("%s will now open on this page.", app.name),
            { type: "success" }
        );
    }
}

registry.category("cogMenu").add("bf-startpage", {
    Component: StartpageCogItem,
    groupNumber: 20,
    isDisplayed: (env) => Boolean(env.services.menu && startpageCandidate(env.services.menu, env.config)),
}, { sequence: 30 });
