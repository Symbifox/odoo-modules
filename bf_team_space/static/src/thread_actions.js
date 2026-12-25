/** @odoo-module **/

import { threadActionsRegistry } from "@mail/core/common/thread_actions";
import { useComponent, useEffect, useState } from "@odoo/owl";
import { _t } from "@web/core/l10n/translation";
import { useService } from "@web/core/utils/hooks";

/**
 * L'écran d'équipe : l'en-tête du canal d'équipe offre ce que
 * le serveur annonce dans `thread.bf_espace` (pareil pour tous les membres).
 * Ce que la personne voit (le nombre de tâches, les annonces) se demande au
 * serveur en son nom.
 *
 * ⚠️ `setup` est appelé sur l'action transformée, pas sur le composant
 * (`action.setup(action)`) : le composant se prend par `useComponent()`.
 */
function estCanalEquipe(component, cle) {
    return Boolean(
        component.thread?.model === "discuss.channel" && component.thread.bf_espace?.[cle]
    );
}

threadActionsRegistry.add("bf-espace-taches", {
    condition: (component) => estCanalEquipe(component, "taches"),
    icon: "fa fa-fw fa-check-square-o",
    iconLarge: "fa fa-fw fa-lg fa-check-square-o",
    name(component) {
        const n = component.bfTaches?.nombres[component.thread?.id];
        return n === undefined ? _t("Open tasks") : _t("Open tasks (%s)", n);
    },
    sequence: 32,
    sequenceGroup: 5,
    setup() {
        const component = useComponent();
        const orm = useService("orm");
        component.bfTaches = useState({ nombres: {} });
        component.bfEspaceOrm = orm;
        component.bfEspaceAction = useService("action");
        useEffect(
            (id, oui) => {
                if (!id || !oui) {
                    return;
                }
                orm.call("discuss.channel", "bf_espace_nombre_taches", [[id]]).then(
                    (n) => {
                        component.bfTaches.nombres[id] = n;
                    },
                    () => {}
                );
            },
            () => [component.thread?.id, estCanalEquipe(component, "taches")]
        );
    },
    async open(component) {
        const action = await component.bfEspaceOrm.call(
            "discuss.channel",
            "bf_espace_action_taches",
            [[component.thread.id]]
        );
        await component.bfEspaceAction.doAction(action);
    },
});

threadActionsRegistry.add("bf-espace-babillard", {
    condition: (component) => estCanalEquipe(component, "babillard"),
    icon: "fa fa-fw fa-bullhorn",
    iconLarge: "fa fa-fw fa-lg fa-bullhorn",
    name: _t("Team noticeboard"),
    sequence: 30,
    sequenceGroup: 5,
    setup() {
        const component = useComponent();
        component.bfEspaceOrm = useService("orm");
        component.bfEspaceAction = useService("action");
    },
    async open(component) {
        const action = await component.bfEspaceOrm.call(
            "discuss.channel",
            "bf_espace_action_babillard",
            [[component.thread.id]]
        );
        await component.bfEspaceAction.doAction(action);
    },
});
