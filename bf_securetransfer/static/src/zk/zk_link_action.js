/** @odoo-module **/
/**
 * « Je transmets le lien moi-même » : le lien complet, montré
 * une fois à l'expéditeur. Le serveur rend le lien SANS la clé ; cet onglet, qui
 * l'a chiffrée, l'ajoute. Rechargée, la page ne l'a plus : elle le dit.
 */
import { Component, useState } from "@odoo/owl";
import { browser } from "@web/core/browser/browser";
import { registry } from "@web/core/registry";
import { useService } from "@web/core/utils/hooks";

import { zkStore } from "./zk_crypto";

export class ZkLinkAction extends Component {
    static template = "bf_securetransfer.ZkLinkAction";
    static props = ["*"];

    setup() {
        this.actionService = useService("action");
        this.params = (this.props.action && this.props.action.params) || {};
        const entry = this.params.ref ? zkStore.get(this.params.ref) : null;
        this.url = entry && this.params.url ? `${this.params.url}#${entry.key}` : "";
        if (entry) {
            zkStore.delete(this.params.ref);
        }
        this.state = useState({ copied: false });
    }

    async copy() {
        try {
            await browser.navigator.clipboard.writeText(this.url);
            this.state.copied = true;
        } catch {
            this.state.copied = false;
        }
    }

    selectAll(ev) {
        ev.target.select();
    }

    openTransfer() {
        return this.actionService.doAction({
            type: "ir.actions.act_window",
            res_model: "secure.transfer",
            res_id: this.params.transfer_id,
            views: [[false, "form"]],
            target: "current",
        });
    }
}

registry.category("actions").add("bf_securetransfer.zk_link", ZkLinkAction);
