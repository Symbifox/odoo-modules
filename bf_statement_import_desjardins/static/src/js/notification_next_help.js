/** @odoo-module **/
// The statement import notice chains the reconciliation view through `params.next`.
// Odoo 18 runs that `next` action as is: its `help` stays a plain string, where every
// other way of opening an action turns it into HTML (`markup`). The empty view of the
// reconciliation then shows the help's tags as text, e.g.
// `<p class="o_view_nocontent_smiling_face"> Rien à lettrer </p>`.
// The help comes from the server, as on the other paths that `markup` it.
import { markup } from "@odoo/owl";
import { registry } from "@web/core/registry";
import { displayNotificationAction } from "@web/webclient/actions/client_actions";

export function displayNotificationKeepsNextHelp(env, action) {
    const next = displayNotificationAction(env, action);
    if (next && typeof next === "object" && typeof next.help === "string") {
        return { ...next, help: markup(next.help) };
    }
    return next;
}

registry
    .category("actions")
    .add("display_notification", displayNotificationKeepsNextHelp, { force: true });
