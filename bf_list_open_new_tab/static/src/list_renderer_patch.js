/** @odoo-module **/

import { useSubEnv } from "@odoo/owl";
import { browser } from "@web/core/browser/browser";
import { router } from "@web/core/browser/router";
import { patch } from "@web/core/utils/patch";
import { ListController } from "@web/views/list/list_controller";
import { ListRenderer } from "@web/views/list/list_renderer";

// Les clés qui forment le chemin d'une entrée de la pile d'actions
// (PATH_KEYS du routeur, moins resId que l'on pose soi-même).
const CLES_DU_CHEMIN = ["action", "active_id"];

// Ce qui, dans une ligne, a son propre geste : on n'y ouvre rien.
const CIBLES_A_ELLES = [
    "a[href]",
    "button",
    "input",
    "select",
    "textarea",
    ".o_list_record_selector",
    ".o_list_record_remove",
    ".o_handle_cell",
    ".o_list_record_open_form_view",
].join(", ");

/**
 * Adresse de la fiche `resId`, telle que l'action la mettrait dans la barre en
 * l'ouvrant depuis la liste : on empile une entrée de formulaire sur la pile du
 * routeur, comme le fait `pushState` de l'action, et `stateToUrl` en tire le
 * chemin (`/odoo/action-12/45`, ou `/odoo/action-3/7/action-12/45` sous un
 * bouton intelligent).
 *
 * Une action sans identifiant (seulement un modèle) ne se rouvre pas par son
 * adresse avec son contexte ni sa vue : on rend null et Odoo garde le clic.
 *
 * @param {object} etat état courant du routeur (`router.current`)
 * @param {number} resId
 * @param {number[]} [societes] sociétés actives de l'onglet, si l'usager en a plusieurs
 * @returns {string|null}
 */
export function urlDeLaFiche(etat, resId, societes) {
    const pile = etat?.actionStack;
    const derniere = pile?.at(-1);
    if (!derniere?.action || derniere.resId) {
        return null;
    }
    const fiche = { resId };
    for (const cle of CLES_DU_CHEMIN) {
        if (derniere[cle] !== undefined) {
            fiche[cle] = derniere[cle];
        }
    }
    const nouvelEtat = { ...fiche, actionStack: [...pile, fiche] };
    if (societes?.length) {
        // Le témoin `cids` est commun aux onglets : sans ceci, un onglet passé à
        // une autre société entre-temps ferait ouvrir la fiche sous celle-là.
        nouvelEtat.cids = societes.join("-");
    }
    return router.stateToUrl(nouvelEtat);
}

/**
 * Listes dont la ligne lance une méthode (`action="…" type="object"` sur
 * `<list>`) : on n'ouvre un onglet que pour une méthode connue pour seulement
 * LIRE et rendre une fenêtre. Un bouton objet quelconque peut écrire ; l'appeler
 * au Ctrl+clic ferait son effet en plus de l'onglet.
 */
export const METHODES_SANS_EFFET = {
    // « Mes activités » : ouvre le document lié (ou l'activité, sans accès à lui).
    "mail.activity": ["action_open_document"],
};

/**
 * Adresse de la fenêtre qu'une méthode a rendue, ou null si elle ne se
 * rouvre pas par une adresse (autre type, autre cible, pas de fiche).
 */
export function urlDeLAction(action, societes) {
    if (
        !action ||
        action.type !== "ir.actions.act_window" ||
        !action.res_model ||
        !Number.isInteger(action.res_id) ||
        action.res_id <= 0 ||
        (action.target && !["current", "main"].includes(action.target))
    ) {
        return null;
    }
    const fiche = { model: action.res_model, resId: action.res_id };
    const etat = { ...fiche, actionStack: [fiche] };
    const vueForm = (action.views || []).find(([, type]) => type === "form");
    if (vueForm && vueForm[0]) {
        // Lu par l'action au chargement d'une adresse de modèle (_getActionParams).
        etat.view_id = vueForm[0];
    }
    if (societes?.length) {
        etat.cids = societes.join("-");
    }
    return router.stateToUrl(etat);
}

patch(ListController.prototype, {
    setup() {
        super.setup(...arguments);
        // Une vue qui surcharge openRecord (Discuss, accueil des inscriptions,
        // volet d'aperçu des courriels...) donne au clic un autre sens que
        // « ouvrir la fiche » : sa liste garde le geste d'Odoo.
        useSubEnv({
            bfOuvertureStandard: this.openRecord === ListController.prototype.openRecord,
        });
    },
});

patch(ListRenderer.prototype, {
    /**
     * La ligne mène-t-elle à une fiche qu'un nouvel onglet peut rouvrir ?
     * Rend "fiche" (la fiche de la ligne), "action" (la fenêtre que la méthode de
     * la ligne rend, liste blanche) ou false : on laisse alors faire Odoo.
     */
    bfPeutOuvrirDansUnOnglet(record) {
        const { list, archInfo } = this.props;
        const config = this.env.config || {};
        const commun =
            // Un id négatif est un enregistrement fabriqué (industries de la liste
            // Applications : id = -1), qu'aucune adresse ne rouvre.
            Number.isInteger(record.resId) &&
            record.resId > 0 &&
            this.env.bfOuvertureStandard === true &&
            // Un moteur de rendu qui surcharge onCellClicked donne au clic un autre
            // sens (base_import_module) : le clic du milieu, qui ne passe pas par
            // lui, ne doit pas le contourner.
            this.onCellClicked === ListRenderer.prototype.onCellClicked &&
            !this.isX2Many &&
            !this.env.inDialog &&
            config.actionType === "ir.actions.act_window" &&
            !archInfo.noOpen &&
            !list.model.useSampleModel &&
            // Comme Odoo : en édition multiple, seule une ligne COCHÉE passe en
            // édition au clic ; les autres s'ouvrent (Contacts, par exemple).
            !(list.model.multiEdit && record.selected) &&
            !this.isInlineEditable(record) &&
            !list.editedRecord;
        if (!commun) {
            return false;
        }
        const ouverture = archInfo.openAction;
        if (ouverture) {
            const permises = METHODES_SANS_EFFET[record.resModel] || [];
            return ouverture.type === "object" && permises.includes(ouverture.action)
                ? "action"
                : false;
        }
        // Sans vue formulaire, le clic simple n'ouvre rien : l'onglet
        // retomberait sur la première vue de l'action.
        return (config.views || []).some(([, type]) => type === "form") ? "fiche" : false;
    },

    bfSocietesActives() {
        const societe = this.env.services?.company;
        if (!societe || Object.keys(societe.allowedCompanies || {}).length < 2) {
            return undefined;
        }
        return societe.activeCompanyIds;
    },

    /**
     * Ouvre la fiche dans un nouvel onglet ; rend false si rien n'a été ouvert,
     * pour que l'appelant laisse le clic à Odoo.
     */
    bfOuvrirDansUnOnglet(record) {
        const mode = this.bfPeutOuvrirDansUnOnglet(record);
        if (mode === "action") {
            return this.bfOuvrirLActionDansUnOnglet(record);
        }
        if (mode !== "fiche") {
            return false;
        }
        const url = urlDeLaFiche(router.current, record.resId, this.bfSocietesActives());
        if (!url) {
            return false;
        }
        browser.open(new URL(url, browser.location.origin).href, "_blank", "noopener");
        return true;
    },

    /**
     * L'adresse vient du serveur (la méthode de la ligne), donc après un aller-
     * retour : l'onglet s'ouvre TOUT DE SUITE, pendant le geste de l'usager (sinon
     * le navigateur peut le bloquer), puis reçoit son adresse.
     */
    bfOuvrirLActionDansUnOnglet(record) {
        const onglet = browser.open("", "_blank");
        if (!onglet) {
            return false;
        }
        onglet.opener = null;
        const societes = this.bfSocietesActives();
        const { action: methode } = this.props.archInfo.openAction;
        this.env.services.orm
            .call(record.resModel, methode, [[record.resId]], { context: record.context })
            .then((action) => {
                const url = urlDeLAction(action, societes);
                if (url) {
                    onglet.location.href = new URL(url, browser.location.origin).href;
                } else {
                    onglet.close();
                }
            })
            .catch(() => onglet.close());
        return true;
    },

    bfCibleALaLigne(ev) {
        return !ev.target?.closest?.(CIBLES_A_ELLES);
    },

    async onCellClicked(record, column, ev) {
        if (
            (ev.ctrlKey || ev.metaKey) &&
            !ev.shiftKey &&
            !ev.altKey &&
            !ev.target.special_click &&
            this.bfCibleALaLigne(ev) &&
            this.bfOuvrirDansUnOnglet(record)
        ) {
            return;
        }
        return super.onCellClicked(...arguments);
    },

    /** Sans ceci, Windows lance le défilement automatique au clic du milieu. */
    onBfRowMouseDown(record, ev) {
        if (ev.button === 1 && this.bfCibleALaLigne(ev) && this.bfPeutOuvrirDansUnOnglet(record)) {
            ev.preventDefault();
        }
    },

    onBfRowAuxClick(record, ev) {
        if (ev.button === 1 && this.bfCibleALaLigne(ev) && this.bfOuvrirDansUnOnglet(record)) {
            ev.preventDefault();
        }
    },
});
