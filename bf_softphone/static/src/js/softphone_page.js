/** @odoo-module **/
import { Component, useState, useEffect, onMounted, onWillUnmount } from "@odoo/owl";
import { registry } from "@web/core/registry";
import { useService } from "@web/core/utils/hooks";
import { _t } from "@web/core/l10n/translation";
import { SoftphonePanel } from "./softphone_panel";

/**
 * Page « Téléphone » (/odoo/phone) : le panneau du softphone en
 * pleine page, installable comme application à part
 * (/scoped_app?app_id=bf_softphone&path=scoped_app/phone).
 *
 * Ouverte, elle prend la main sur les autres onglets : c'est ELLE qui sonne et
 * porte l'audio. Jamais pendant un appel servi par un autre onglet : elle
 * attend la fin de l'appel, puis prend la main.
 */
export class SoftphonePage extends Component {
    static template = "bf_softphone.Page";
    static components = { SoftphonePanel };
    static props = ["*"];

    setup() {
        this.phone = useService("bf_softphone");
        this.state = useState(this.phone.state);
        this.local = useState({ ready: false, waiting: false });
        this.mounted = false;

        onMounted(async () => {
            this.mounted = true;
            this.state.pageOpen = true;
            const ok = await this.phone.init();
            // Quittée pendant init() : ne pas prendre la main pour une page
            // qui n'est plus là.
            if (!this.mounted) return;
            this.local.ready = true;
            if (ok) await this.claim();
        });
        onWillUnmount(() => {
            this.mounted = false;
            this.state.pageOpen = false;
        });

        // Un appel servi ailleurs vient de finir : la page reprend la main.
        // `occupied` compte : un sortant non répondu n'a jamais eu `inCall`,
        // et la page attendait sans fin.
        useEffect(
            (inCall, ringing, occupied, role) => {
                if (this.mounted && this.local.waiting && role === "follower"
                    && !inCall && !ringing && !occupied) this.claim();
            },
            () => [this.state.inCall, this.state.ringing, this.state.occupied, this.state.role],
        );
    }

    async claim() {
        const ok = await this.phone.claimLeadership();
        if (this.mounted) this.local.waiting = !ok;
    }

    get roleLabel() {
        if (this.state.role === "follower") {
            return this.local.waiting
                ? _t("A call is in progress in another tab: this page takes over when it ends.")
                : _t("The phone rings in another tab.");
        }
        return _t("The phone rings on this page.");
    }

    get installable() {
        try {
            return !window.matchMedia("(display-mode: standalone)").matches;
        } catch (e) {
            return false;
        }
    }

    install() {
        const nom = encodeURIComponent(_t("Phone"));
        // Portée sous /scoped_app/ comme les applis d'Odoo : sous /odoo, l'appli
        // Odoo déjà installée couvre la page et Chrome n'offre qu'elle.
        window.open(`/scoped_app?app_id=bf_softphone&path=scoped_app/phone&app_name=${nom}`, "_blank");
    }
}

registry.category("actions").add("bf_softphone.phone_page", SoftphonePage);
