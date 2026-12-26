/** @odoo-module **/
// La bande « Plus » de la barre système.
//
// Elle affiche les VRAIS composants des icônes qui n'ont pas leur place dans la
// barre, pas des copies : leurs menus, leurs badges et leurs minuteries marchent
// comme dans la barre. Fermée, la bande reste montée (cachée) : les composants
// continuent d'écouter, et un point sur le bouton dit qu'un badge y est allumé.
import { Component, onWillUnmount, useEffect, useExternalListener, useRef, useState } from "@odoo/owl";
import { registry } from "@web/core/registry";
import { useService } from "@web/core/utils/hooks";
import { ErrorHandler } from "@web/core/utils/components";
import { MORE_KEY, arrange, baseItems } from "@bf_systray_prefs/navbar_patch";

// Ce qu'un clic ailleurs ne doit pas prendre pour « je quitte la bande » : les
// menus qu'une icône de la bande ouvre sont rendus hors d'elle, en surimpression.
const OVERLAYS = ".o-overlay-container, .o-dropdown--menu, .o_popover, .dropdown-menu, .modal";

class SystrayMore extends Component {
    static template = "bf_systray_prefs.More";
    static components = { ErrorHandler };
    static props = [];

    setup() {
        this.prefs = useState(useService("bf_systray_prefs").state);
        this.state = useState({ open: false, badge: false, fond: "" });
        this.fautives = new Set();
        this.root = useRef("root");
        this.band = useRef("band");

        useExternalListener(window, "click", (ev) => {
            if (!this.state.open || !this.root.el) {
                return;
            }
            if (this.root.el.contains(ev.target) || ev.target.closest?.(OVERLAYS)) {
                return;
            }
            this.state.open = false;
        }, { capture: true });
        useExternalListener(window, "keydown", (ev) => {
            if (ev.key === "Escape") {
                this.state.open = false;
            }
        });

        let observer = null;
        useEffect(
            (band) => {
                if (!band) {
                    return;
                }
                const lire = () => {
                    const allume = [...band.querySelectorAll(".badge")].some(
                        (b) => b.textContent.trim() && !b.closest(".d-none:not(.o_bf_systray_more_band)")
                    );
                    if (allume !== this.state.badge) {
                        this.state.badge = allume;
                    }
                };
                observer = new MutationObserver(lire);
                observer.observe(band, { subtree: true, childList: true, characterData: true, attributes: true, attributeFilter: ["class"] });
                lire();
                return () => observer.disconnect();
            },
            () => [this.band.el]
        );
        onWillUnmount(() => observer && observer.disconnect());
    }

    /**
     * L'icône fautive sort de la bande et l'erreur se voit, une fois. Retenue par
     * sa clé : `baseItems` recrée les objets à chaque rendu, un drapeau posé sur
     * l'objet serait perdu et l'erreur reviendrait à chaque rendu.
     */
    onItemError(error, item) {
        this.fautives.add(item.key);
        this.render();
        Promise.resolve().then(() => {
            throw error;
        });
    }

    get items() {
        return arrange(baseItems(this.env), this.prefs).band.filter(
            (item) => !this.fautives.has(item.key)
        );
    }

    toggle() {
        if (!this.state.open && this.root.el) {
            // La bande prend le fond de la barre, quel que soit l'habillage du
            // locataire : ses icônes y sont peintes pour ce fond-là.
            const barre = this.root.el.closest(".o_main_navbar");
            this.state.fond = barre ? getComputedStyle(barre).backgroundColor : "";
        }
        this.state.open = !this.state.open;
    }
}

export const systrayMoreItem = { Component: SystrayMore };
registry.category("systray").add(MORE_KEY, systrayMoreItem, { sequence: 2 });
