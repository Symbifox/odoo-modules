/** @odoo-module **/
/**
 * Badge d'état qui dit aussi où en est la passe Gen.
 *
 * Posé sur la colonne d'état des listes (`report_state` des comptes rendus,
 * `state` des ordres du jour). La colonne reste celle du champ d'état : elle se
 * trie et se groupe comme avant. Seul l'affichage change :
 *
 * - passe en cours, quel que soit l'état : « Raffinement en cours », en bleu,
 *   avec la roue ;
 * - sur un brouillon seulement, une passe restée sans nouvelle au-delà du
 *   plafond (`refine_in_progress` faux, `refine_state` resté à « queued ») :
 *   « Raffinement interrompu », en orange ; une passe en erreur : « Raffinement
 *   en échec », en rouge. Un compte rendu révisé ou envoyé a été repris depuis :
 *   son vieil échec n'est plus une affaire, il garde son badge d'état.
 *
 * `options="{'passe': 'preremplissage'}"` nomme la passe des ordres du jour
 * (« Pré-remplissage »). Une clé et non un libellé : les libellés passent par
 * `_t` ici, un texte venu de l'arch ne se traduirait pas.
 */
import { _t } from "@web/core/l10n/translation";
import { registry } from "@web/core/registry";
import { BadgeField, badgeField } from "@web/views/fields/badge/badge_field";

export class BfRefineStateBadge extends BadgeField {
    static template = "bf_meeting.RefineStateBadge";
    static props = {
        ...BadgeField.props,
        passe: { type: String, optional: true },
    };

    get refineBadge() {
        const data = this.props.record.data;
        const odj = this.props.passe === "preremplissage";
        if (data.refine_in_progress) {
            return {
                label: odj ? _t("Pré-remplissage en cours") : _t("Raffinement en cours"),
                classes: "text-bg-info",
                icon: "fa-circle-o-notch fa-spin",
            };
        }
        if (data[this.props.name] !== "draft") {
            return null;
        }
        if (data.refine_state === "queued") {
            return {
                label: odj ? _t("Pré-remplissage interrompu") : _t("Raffinement interrompu"),
                classes: "text-bg-warning",
                icon: "fa-pause-circle",
            };
        }
        if (data.refine_state === "error") {
            return {
                label: odj ? _t("Pré-remplissage en échec") : _t("Raffinement en échec"),
                classes: "text-bg-danger",
                icon: "fa-exclamation-triangle",
            };
        }
        return null;
    }
}

export const bfRefineStateBadge = {
    ...badgeField,
    component: BfRefineStateBadge,
    displayName: _t("Badge d'état et passe Gen"),
    // Lus sans colonne à eux : la liste les charge avec la ligne.
    fieldDependencies: [
        { name: "refine_state", type: "selection" },
        { name: "refine_in_progress", type: "boolean" },
    ],
    extractProps(fieldInfo, dynamicInfo) {
        const props = badgeField.extractProps(fieldInfo, dynamicInfo);
        if (fieldInfo.options?.passe) {
            props.passe = fieldInfo.options.passe;
        }
        return props;
    },
};

registry.category("fields").add("bf_refine_state_badge", bfRefineStateBadge);
