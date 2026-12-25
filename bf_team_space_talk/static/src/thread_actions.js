/** @odoo-module **/

import { threadActionsRegistry } from "@mail/core/common/thread_actions";
import { useComponent } from "@odoo/owl";
import { browser } from "@web/core/browser/browser";
import { _t } from "@web/core/l10n/translation";
import { useService } from "@web/core/utils/hooks";

/**
 * Bouton « Appel » du canal d'équipe : une salle Talk neuve par
 * appel, créée par le compte de service du pont de l'agenda, son lien posté au
 * canal ; la personne qui appelle l'ouvre aussitôt dans un onglet.
 */
threadActionsRegistry.add("bf-espace-appel", {
    condition(component) {
        return Boolean(
            component.thread?.model === "discuss.channel" &&
                component.thread.bf_espace?.appel &&
                component.thread.selfMember
        );
    },
    icon: "fa fa-fw fa-headphones",
    iconLarge: "fa fa-fw fa-lg fa-headphones",
    name: _t("Team call (Talk)"),
    sequence: 33,
    sequenceGroup: 5,
    setup() {
        const component = useComponent();
        component.bfAppelOrm = useService("orm");
        component.bfAppelNotif = useService("notification");
    },
    async open(component) {
        if (component.bfAppelEnCours) {
            return;
        }
        component.bfAppelEnCours = true;
        // L'onglet s'ouvre DANS le geste de clic : ouvert après l'attente, il serait
        // bloqué comme fenêtre surgissante. On y charge le lien ensuite.
        const onglet = browser.open("", "_blank");
        try {
            const url = await component.bfAppelOrm.call("discuss.channel", "bf_espace_appel", [
                [component.thread.id],
            ]);
            if (onglet) {
                // Sans lien vers Odoo depuis la salle (l'équivalent de `noopener`).
                onglet.opener = null;
                onglet.location.href = url;
            } else {
                browser.open(url, "_blank");
            }
        } catch (error) {
            onglet?.close();
            throw error;
        } finally {
            component.bfAppelEnCours = false;
        }
    },
});
