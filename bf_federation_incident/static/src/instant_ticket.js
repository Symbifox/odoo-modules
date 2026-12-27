import { useState } from "@odoo/owl";
import { browser } from "@web/core/browser/browser";
import {
    ClientErrorDialog,
    ErrorDialog,
    NetworkErrorDialog,
    RequestEntityTooLargeErrorDialog,
    RPCErrorDialog,
    WarningDialog,
} from "@web/core/errors/error_dialogs";
import { _t } from "@web/core/l10n/translation";
import { rpc } from "@web/core/network/rpc";
import { registry } from "@web/core/registry";
import { patch } from "@web/core/utils/patch";
import { session } from "@web/session";

/**
 * The « ⚡ Instant ticket with X » button of a managed instance's error dialogs.
 *
 * X is the federation peer this instance designated as its IT provider; the
 * server only puts it in the session when there is one, so an unmanaged
 * instance keeps Odoo's dialog untouched.
 */
export class InstantTicket {
    constructor(component, kind) {
        this.component = component;
        this.kind = kind;
        this.config = session.bf_federation_incident || null;
        this.state = useState({ status: "idle", incidentId: false, ticket: "", repeated: false });
    }

    get enabled() {
        if (!this.config || !this.kind) {
            return false;
        }
        return this.kind !== "warning" || this.config.scope === "all";
    }

    get provider() {
        return this.config ? this.config.provider : "";
    }

    get intro() {
        if (this.kind === "warning") {
            return _t(
                "If this message blocks you, %s, your IT provider, can receive it as a ticket in one click.",
                this.provider
            );
        }
        return _t(
            "Something went wrong. %s, your IT provider, can receive the report in one click: the ticket carries the technical details, and its progress will reach you in your inbox.",
            this.provider
        );
    }

    get buttonLabel() {
        if (this.state.status === "sending") {
            return _t("Sending to %s…", this.provider);
        }
        return _t("⚡ Instant ticket with %s", this.provider);
    }

    get showButton() {
        return ["idle", "sending"].includes(this.state.status);
    }

    get statusLabel() {
        const provider = this.provider;
        switch (this.state.status) {
            case "received":
                if (this.state.repeated) {
                    return _t("Already sent a moment ago: %s has it.", provider);
                }
                return this.state.ticket
                    ? _t("✔ Ticket %(ticket)s received by %(provider)s", {
                          ticket: this.state.ticket,
                          provider,
                      })
                    : _t("✔ Ticket received by %s", provider);
            case "pending":
                return _t("Ticket saved: it will reach %s as soon as they answer.", provider);
            case "rate":
                return _t("Too many tickets in the last hour: please contact %s directly.", provider);
            default:
                return _t(
                    "The ticket could not be sent. Copy the technical details and send them to %s.",
                    provider
                );
        }
    }

    get statusClass() {
        return {
            received: "text-success",
            pending: "text-warning",
        }[this.state.status] || "text-danger";
    }

    payload() {
        const { props } = this.component;
        const data = props.data || {};
        const location = browser.location;
        let message = props.message || "";
        if (this.kind === "warning") {
            message = this.component.message || message;
        } else if (data.message) {
            message = data.message;
        }
        return {
            kind: this.kind,
            title: String(this.component.title || this.component.constructor.title || ""),
            exception_name: props.exceptionName || data.name || props.name || "",
            message: String(message || ""),
            traceback: String(this.component.traceback || data.debug || props.traceback || ""),
            model: props.model || "",
            // The path only: the query and the anchor stay here (the server drops them too).
            page: String(location.pathname || "").slice(0, 500),
            user_agent: browser.navigator.userAgent || "",
        };
    }

    async send() {
        if (!this.showButton || this.state.status === "sending") {
            return;
        }
        this.state.status = "sending";
        let result;
        try {
            result = await rpc("/bf_federation_incident/report", this.payload(), { silent: true });
        } catch {
            this.state.status = "error";
            return;
        }
        if (!result || !result.ok) {
            this.state.status = result && result.reason === "rate" ? "rate" : "error";
            return;
        }
        Object.assign(this.state, {
            status: result.state === "failed" ? "error" : result.state,
            incidentId: result.incident_id,
            ticket: result.ticket || "",
            repeated: Boolean(result.repeated),
        });
        if (result.repeated && result.state !== "failed") {
            this.state.status = "received";
        }
    }

    async follow() {
        const action = this.component.env.services.action;
        if (!this.state.incidentId || !action) {
            return;
        }
        this.component.props.close();
        await action.doAction({
            type: "ir.actions.act_window",
            res_model: "federation.incident",
            res_id: this.state.incidentId,
            views: [[false, "form"]],
            target: "current",
        });
    }
}

function kindOf(dialog) {
    if (dialog instanceof NetworkErrorDialog || dialog instanceof RequestEntityTooLargeErrorDialog) {
        return false;
    }
    if (dialog instanceof ClientErrorDialog) {
        return "client";
    }
    if (dialog instanceof RPCErrorDialog) {
        return dialog.props.type === "script" ? "client" : "server";
    }
    return dialog.props.data && dialog.props.data.debug ? "server" : "client";
}

patch(ErrorDialog.prototype, {
    setup() {
        super.setup(...arguments);
        this.bfTicket = new InstantTicket(this, kindOf(this));
    },
});

patch(WarningDialog.prototype, {
    setup() {
        super.setup(...arguments);
        this.bfTicket = new InstantTicket(this, "warning");
    },
});

registry.category("user_menuitems").add("bf_federation_incident.mine", (env) => ({
    type: "item",
    id: "bf_federation_incident_mine",
    description: _t("My instant tickets"),
    hide: !session.bf_federation_incident,
    callback: () => env.services.action.doAction("bf_federation_incident.action_federation_incident_mine"),
    sequence: 45,
}));
