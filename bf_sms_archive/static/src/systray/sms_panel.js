/** @odoo-module **/

import { Component, onMounted, useState } from "@odoo/owl";
import { browser } from "@web/core/browser/browser";
import { useHotkey } from "@web/core/hotkeys/hotkey_hook";
import { useBus, useService } from "@web/core/utils/hooks";
import { user } from "@web/core/user";
import { SmsMessenger } from "@bf_sms_archive/messenger/messenger";

// Copie du cadre de bf_email_systray (bf_email_panel.js) : bf_sms_archive
// doit rester installable sans bf_email_management. Les deux cadres se
// règlent pareil (bornes, poignée, Échap, pleine page) ; seules les clés
// de stockage et le contenu changent.

// Taille retenue dans ce navigateur, PAR USAGER : sur un poste partagé,
// la personne suivante n'hérite pas de la taille d'une autre. Au-dessus
// du défaut de la base.
export function storageKey() {
    return `bf_sms_systray_panel:${user.userId}`;
}
export const MIN_PCT = 40;
export const MAX_PCT = 100;
export const DEFAULT_PCT = 85;
// Hauteur de la barre de navigation d'Odoo : le panneau se pose dessous.
const NAVBAR_PX = 46;
const GAP_PX = 8;

export function clampPct(value, fallback) {
    const n = Math.round(Number(value));
    if (!Number.isFinite(n)) {
        return fallback;
    }
    return Math.min(MAX_PCT, Math.max(MIN_PCT, n));
}

function isEditable(el) {
    return (
        el instanceof HTMLElement &&
        (/^(input|textarea|select)$/i.test(el.tagName) || el.isContentEditable) &&
        !el.matches("input[type=checkbox], input[type=radio]")
    );
}

/**
 * La messagerie SMS en panneau, ancrée au coin supérieur droit, sous le bouton
 * qui l'ouvre.
 *
 * Montée par le service `overlay` en séquence 40, sous celle des boîtes de
 * dialogue (50) : les assistants que la messagerie ouvre (rattacher à une
 * fiche, poster sur une tâche) passent PAR-DESSUS le panneau.
 *
 * Le contenu est `SmsMessenger`, le composant que sert l'action cliente
 * `sms_archive_messenger` : le panneau n'est qu'un cadre.
 */
export class SmsPanel extends Component {
    static template = "bf_sms_archive.SmsPanel";
    static components = { SmsMessenger };
    static props = {
        close: Function,
        defaultWidthPct: Number,
        defaultHeightPct: Number,
    };

    setup() {
        this.action = useService("action");
        this.state = useState({ ...this._storedSize(), ready: false });
        this.drag = null;

        // Le cadre paraît tout de suite ; la messagerie se monte ensuite. Sans
        // ce palier, rien ne s'affiche avant que ses appels de départ (lignes,
        // fils, réglages) soient revenus : OWL attend le onWillStart de chaque
        // enfant avant de peindre le parent, et sur un lien lent c'est long.
        onMounted(() => {
            this.state.ready = true;
        });

        // Échap pendant la frappe QUITTE le champ, il ne ferme pas le panneau :
        // le service de raccourcis d'Odoo laisse passer Échap dans un champ
        // éditable (hotkey_service.js, `singleKey !== "escape"`), et le
        // brouillon d'une nouvelle conversation, les pièces jointes et les
        // recherches ne sont gardés nulle part. Second Échap : fermeture.
        //
        // Une dialogue ouverte par-dessus prend l'élément actif de
        // l'interface : ce raccourci ne lui est alors plus proposé, Échap
        // ferme la dialogue d'abord.
        useHotkey("escape", ({ target }) => this.onEscape(target));

        // La messagerie navigue : ouvrir la fiche d'un contact ou une tâche
        // rend une action `target: "current"`. Le panneau vit dans le service
        // `overlay`, qu'Odoo ne vide pas : il resterait posé sur une page qui
        // a changé dessous. `ACTION_MANAGER:UPDATE` ne part que pour une vraie
        // navigation (la branche `target: "new"` retourne avant), donc une
        // dialogue ne ferme pas le panneau.
        useBus(this.env.bus, "ACTION_MANAGER:UPDATE", () => this.props.close());
    }

    /**
     * `target` est la cible de la frappe, donc l'élément qui a le focus. Un
     * champ, où qu'il soit, est d'abord quitté : un champ de la page de
     * dessous qui garde le focus coûte un Échap de plus, rien de pire.
     */
    onEscape(target) {
        if (isEditable(target)) {
            target.blur();
            return;
        }
        this.props.close();
    }

    _storedSize() {
        const size = {
            widthPct: clampPct(this.props.defaultWidthPct, DEFAULT_PCT),
            heightPct: clampPct(this.props.defaultHeightPct, DEFAULT_PCT),
        };
        try {
            const saved = JSON.parse(browser.localStorage.getItem(storageKey()) || "{}");
            if (saved.widthPct) {
                size.widthPct = clampPct(saved.widthPct, size.widthPct);
            }
            if (saved.heightPct) {
                size.heightPct = clampPct(saved.heightPct, size.heightPct);
            }
        } catch {
            // préférence illisible : on garde celle de la configuration
        }
        return size;
    }

    _persistSize() {
        try {
            browser.localStorage.setItem(
                storageKey(),
                JSON.stringify({
                    widthPct: this.state.widthPct,
                    heightPct: this.state.heightPct,
                })
            );
        } catch {
            // navigation privée, quota plein : la taille vaut pour la session
        }
    }

    /**
     * Les `min()` gardent le panneau dans la fenêtre même à 100 % : la barre
     * de navigation et la marge sont retranchées dans le calcul, pas dans
     * l'état, pour que la préférence reste exprimée en pourcentage.
     */
    get panelStyle() {
        const w = `min(${this.state.widthPct}vw, calc(100vw - ${2 * GAP_PX}px))`;
        const h = `min(${this.state.heightPct}vh, calc(100vh - ${NAVBAR_PX + GAP_PX}px))`;
        return `top:${NAVBAR_PX}px;right:${GAP_PX}px;width:${w};height:${h};`;
    }

    get sizeLabel() {
        return `${this.state.widthPct} × ${this.state.heightPct} %`;
    }

    get isDefaultSize() {
        return (
            this.state.widthPct === clampPct(this.props.defaultWidthPct, DEFAULT_PCT) &&
            this.state.heightPct === clampPct(this.props.defaultHeightPct, DEFAULT_PCT)
        );
    }

    /**
     * Sortie vers la pleine page. `doAction` émet `ACTION_MANAGER:UPDATE`,
     * donc l'écouteur ferme déjà le panneau ; l'appel explicite reste pour que
     * la fermeture ne dépende pas d'un événement.
     */
    openFullPage() {
        this.action.doAction("bf_sms_archive.sms_messenger_client_action");
        this.props.close();
    }

    resetSize() {
        this.state.widthPct = clampPct(this.props.defaultWidthPct, DEFAULT_PCT);
        this.state.heightPct = clampPct(this.props.defaultHeightPct, DEFAULT_PCT);
        try {
            browser.localStorage.removeItem(storageKey());
        } catch {
            // sans stockage, la remise à zéro ne vaut que pour cette ouverture
        }
    }

    // ----------------------------------------------------------------
    // Poignée du coin inférieur GAUCHE : le panneau est ancré en haut à
    // droite, il grandit donc vers la gauche et vers le bas.
    // ----------------------------------------------------------------
    startResize(ev) {
        const panel = ev.currentTarget.closest(".o_sms_panel");
        if (!panel) {
            return;
        }
        ev.preventDefault();
        const rect = panel.getBoundingClientRect();
        this.drag = { x: ev.clientX, y: ev.clientY, w: rect.width, h: rect.height };
        // La capture garde les événements même si le pointeur sort du panneau.
        ev.currentTarget.setPointerCapture(ev.pointerId);
    }

    onResizeMove(ev) {
        if (!this.drag) {
            return;
        }
        const width = this.drag.w + (this.drag.x - ev.clientX);
        const height = this.drag.h + (ev.clientY - this.drag.y);
        this.state.widthPct = clampPct((width / window.innerWidth) * 100, this.state.widthPct);
        this.state.heightPct = clampPct((height / window.innerHeight) * 100, this.state.heightPct);
    }

    stopResize(ev) {
        if (!this.drag) {
            return;
        }
        this.drag = null;
        if (ev.currentTarget.hasPointerCapture?.(ev.pointerId)) {
            ev.currentTarget.releasePointerCapture(ev.pointerId);
        }
        this._persistSize();
    }
}
