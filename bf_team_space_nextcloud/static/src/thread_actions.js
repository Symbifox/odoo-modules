/** @odoo-module **/

import { threadActionsRegistry } from "@mail/core/common/thread_actions";
import { useComponent, useEffect, useState } from "@odoo/owl";
import { _t } from "@web/core/l10n/translation";
import { user } from "@web/core/user";
import { useService } from "@web/core/utils/hooks";
import { NcBrowserPanel } from "@bf_nextcloud_browser/js/nc_panel";

/**
 * Bouton « Dossier » du canal d'équipe : le panneau de fichiers
 * de bf_nextcloud_browser, ouvert au dossier de l'équipe. Le serveur dit seulement
 * si l'équipe a un dossier (`bf_espace.dossier`, pareil pour tous les membres) ;
 * le chemin se demande au clic, à `root_record_path`, qui vérifie que la personne
 * lit le canal et que le dossier tombe sous la racine du navigateur.
 */
threadActionsRegistry.add("bf-espace-dossier", {
    condition(component) {
        return Boolean(
            component.thread?.model === "discuss.channel" &&
                component.thread.bf_espace?.dossier &&
                component.bfDossier?.permis
        );
    },
    icon: "fa fa-fw fa-folder-open-o",
    iconLarge: "fa fa-fw fa-lg fa-folder-open-o",
    name: _t("Team folder"),
    sequence: 31,
    sequenceGroup: 5,
    // ⚠️ `setup` est appelé sur l'action transformée, pas sur le composant
    // (`action.setup(action)`, mail/core/common/thread_actions.js) : le
    // composant se prend par `useComponent()`.
    setup() {
        const component = useComponent();
        const etat = useState({ permis: false });
        component.bfDossier = etat;
        useEffect(
            () => {
                user.hasGroup("bf_nextcloud_browser.group_nc_browser_user").then((oui) => {
                    etat.permis = oui;
                });
            },
            () => []
        );
        component.bfDossierOrm = useService("orm");
        component.bfDossierOverlay = useService("overlay");
        component.bfDossierNotif = useService("notification");
    },
    async open(component) {
        const thread = component.thread;
        let depart;
        try {
            depart = await component.bfDossierOrm.call("bf.nc.browser", "root_record_path", [
                "discuss.channel",
                thread.id,
            ]);
        } catch {
            depart = null;
        }
        if (!depart?.rel_path) {
            component.bfDossierNotif.add(_t("This team's folder cannot be opened."), {
                type: "warning",
            });
            return;
        }
        if (component.bfDossierFermer) {
            component.bfDossierFermer();
        }
        component.bfDossierFermer = component.bfDossierOverlay.add(
            NcBrowserPanel,
            {
                close: () => component.bfDossierFermer?.(),
                defaultWidthPct: 80,
                defaultHeightPct: 80,
                startRel: depart.rel_path,
                startLabel: depart.label || "",
            },
            {
                // Sous les dialogues (50), comme le panneau ouvert du systray.
                sequence: 40,
                onRemove: () => {
                    component.bfDossierFermer = null;
                },
            }
        );
    },
});
