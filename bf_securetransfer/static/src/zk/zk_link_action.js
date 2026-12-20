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
import { forgetShownLink } from "./zk_link_forget";

export class ZkLinkAction extends Component {
    static template = "bf_securetransfer.ZkLinkAction";
    static props = ["*"];

    setup() {
        this.actionService = useService("action");
        this.params = (this.props.action && this.props.action.params) || {};
        // `plain` : un transfert sans clé, montré une fois après un
        // envoi du backend sans destinataire nommé. Le lien est complet tel quel.
        this.plain = Boolean(this.params.plain);
        const entry = !this.plain && this.params.ref ? zkStore.get(this.params.ref) : null;
        if (this.plain) {
            this.url = this.params.url || "";
            // Montré UNE fois : l'action reste dans le fil d'Ariane, et y
            // revenir réaffichait le lien sans rien journaliser. On le retire
            // des paramètres gardés, et de la copie que l'onglet range dans
            // sessionStorage au montage.
            forgetShownLink(this.props.action);
        } else {
            this.url = entry && this.params.url ? `${this.params.url}#${entry.key}` : "";
        }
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
        if (this.plain) {
            // L'action du menu, et non une action en ligne : le routeur écrit
            // alors l'adresse de la fiche. Avec une action en ligne, l'adresse
            // gardait le segment de cet écran, et un rechargement le rouvrait
            // avec le texte du message chiffré (« faites expirer… »), faux ici.
            // Le fil d'Ariane est vidé : on ne revient pas sur le lien.
            return this.actionService.doAction("bf_securetransfer.action_secure_transfer", {
                props: { resId: this.params.transfer_id },
                viewType: "form",
                clearBreadcrumbs: true,
            });
        }
        return this.actionService.doAction(
            {
                type: "ir.actions.act_window",
                res_model: "secure.transfer",
                res_id: this.params.transfer_id,
                views: [[false, "form"]],
                target: "current",
            },
        );
    }
}

registry.category("actions").add("bf_securetransfer.zk_link", ZkLinkAction);
