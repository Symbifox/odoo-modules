/** @odoo-module **/
/**
 * Start page of each app.
 *
 * Odoo opens an app on the action of its first sub-menu, through
 * `menuService.selectMenu(app)`: the app menu, the navbar, the phone drawer, the
 * command palette and the default app at `/odoo` all go through it. That is the
 * only place this module acts.
 *
 * 🔴 The menus themselves are left as Odoo made them. Rewriting the app's
 * `actionID` / `actionPath` broke whatever finds an app by its action (the
 * share target finds Expenses by `actionPath === "expenses"`; the web client
 * finds the app of a URL by its action).
 *
 * The choices are asked once per page load, in the active company
 * (`bf.startpage.bf_resolve`), WITHOUT holding the start of the web client:
 * only opening an app waits for them, and never longer than WAIT_MS. Late or
 * failed, the app opens where Odoo opens it: a start page never keeps an app
 * from opening.
 */
import { menuService } from "@web/webclient/menus/menu_service";
import { rpc } from "@web/core/network/rpc";
import { user } from "@web/core/user";
import { patch } from "@web/core/utils/patch";

// `company` writes the active companies into the user's context when it starts:
// depending on it makes our call run in the company the user is looking at.
if (!menuService.dependencies.includes("company")) {
    menuService.dependencies = [...menuService.dependencies, "company"];
}

const WAIT_MS = 1500;

/** The choices, or null if the server could not say. */
async function fetchStartpages() {
    try {
        const result = await rpc("/web/dataset/call_kw/bf.startpage/bf_resolve", {
            model: "bf.startpage",
            method: "bf_resolve",
            args: [],
            kwargs: { context: user.context },
        }, { silent: true });
        return result && result.apps ? result : null;
    } catch {
        return null;
    }
}

function withinDelay(promise) {
    let timer;
    const late = new Promise((resolve) => {
        timer = setTimeout(() => resolve(null), WAIT_MS);
    });
    return Promise.race([promise, late]).finally(() => clearTimeout(timer));
}

patch(menuService, {
    async start(env) {
        const menus = await super.start(...arguments);
        let known = { apps: {}, mine: {} };
        // Answers can cross: only the latest question may set what is known.
        let asked = 0;
        const ask = () => {
            const ticket = ++asked;
            return fetchStartpages().then((result) => {
                if (result && ticket === asked) {
                    known = result;
                }
                return result;
            });
        };
        let pending = ask();

        /** What `appId` opens on: a page, or null for Odoo's own choice. */
        menus.bfStartpage = (appId) => known.apps[String(appId)] || null;
        /** The user's own choice for `appId`, valid or not. */
        menus.bfStartpageMine = (appId) => known.mine[String(appId)] || null;

        // A menu whose action is a server action (Project's "My Tasks") opens the
        // window action that server action returns, and nothing in that action
        // leads back to the menu. Remember, for the session, which window action
        // each such menu of an app returned: the gear menu then knows the page
        // (in any view, back through the breadcrumbs too). A page that no such
        // menu has opened yet is not offered.
        const fromServerMenu = new Map();
        const remember = (menu) => (action) => {
            if (action && action.type === "ir.actions.act_window" && action.id
                && action.target !== "new") {
                fromServerMenu.set(`${menu.appID}:${action.id}`, menu.id);
            }
        };
        /** The server-action menu of `appId` that returned window action `actionId`, or null. */
        menus.bfServerMenuFor = (appId, actionId) => {
            const menuId = fromServerMenu.get(`${appId}:${actionId}`);
            return (menuId && menus.getMenu(menuId)) || null;
        };

        const selectMenu = menus.selectMenu;
        /** Odoo's own selectMenu; for a server-action menu, plus the note of what it returned. */
        const openMenu = (menu, given = menu) => {
            if (!(menu.actionModel === "ir.actions.server" && menu.actionID)) {
                return selectMenu.call(menus, given);
            }
            const note = remember(menu);
            return env.services.action.doAction(menu.actionID, {
                clearBreadcrumbs: true,
                onActionReady: (action) => {
                    menus.setCurrentMenu(menu);
                    note(action);
                },
            });
        };
        menus.selectMenu = async function (menu) {
            const id = typeof menu === "number" ? menu : menu && menu.id;
            // The command palette passes a copy of the menu: read ours.
            const app = menus.getMenu(id);
            if (!app || app.id !== app.appID) {
                return app ? openMenu(app, menu) : selectMenu.call(menus, menu);
            }
            // Files shared to the PWA (a receipt to Expenses) are taken by the
            // app's own page: never send them elsewhere.
            if (env.services.shareTarget?.hasSharedFiles?.()) {
                return openMenu(app);
            }
            await withinDelay(pending);
            const page = menus.bfStartpage(app.id);
            if (!page || (page.odooDefault && !page.viewType)) {
                return openMenu(app);
            }
            const actionID = page.odooDefault ? app.actionID : page.actionID;
            if (!actionID) {
                return openMenu(app);
            }
            // The page's menu (the app itself for Odoo's own page): noted if it
            // runs a server action, like any opening of that menu.
            const pageMenu = page.odooDefault ? app : menus.getMenu(page.menuId);
            const note = pageMenu && pageMenu.actionModel === "ir.actions.server"
                ? remember(pageMenu) : () => {};
            try {
                await env.services.action.doAction(actionID, {
                    clearBreadcrumbs: true,
                    viewType: page.viewType || undefined,
                    onActionReady: (action) => {
                        menus.setCurrentMenu(app);
                        note(action);
                    },
                });
            } catch {
                // The start page went away during the session (action deleted,
                // rights changed): the app still opens, where Odoo opens it.
                return openMenu(app);
            }
        };

        /** Ask again, after the user changed a start page. True if the server answered. */
        menus.bfRefreshStartpages = async () => {
            pending = ask();
            return Boolean(await pending);
        };
        return menus;
    },
});
