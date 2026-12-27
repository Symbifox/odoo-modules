/** @odoo-module **/

import { registry } from "@web/core/registry";
import { Component, useState, onWillStart } from "@odoo/owl";
import { useService } from "@web/core/utils/hooks";
import { _t } from "@web/core/l10n/translation";

// Préférences d'affichage seulement (filtres, horizon). Elles vivent dans ce
// navigateur : perdues, l'écran repart des valeurs par défaut, rien de plus.
const CLE_PREFS = "bf_echeancier.prefs";
const FILTRES_DEFAUT = {
    travail: true, perso: true, hebergement: true, routine: true, moi: false,
};

function lirePrefs() {
    try {
        const brut = window.localStorage.getItem(CLE_PREFS);
        return brut ? JSON.parse(brut) : {};
    } catch {
        return {};
    }
}

function ecrirePrefs(prefs) {
    try {
        window.localStorage.setItem(CLE_PREFS, JSON.stringify(prefs));
    } catch {
        // Navigation privée ou stockage bloqué : l'écran marche sans.
    }
}

/** "2026-09-28" → Date locale. `new Date("2026-09-28")` lirait minuit UTC,
 *  soit la veille au soir à Montréal. */
function jourLocal(iso) {
    const [a, m, j] = iso.split("-").map(Number);
    return new Date(a, m - 1, j);
}

/**
 * Ce qui s'en vient : les routines des semaines à venir, sur un seul axe.
 *
 * Le serveur calcule les occurrences (bf.echeancier.get_agenda) ; l'écran ne
 * fait que filtrer et regrouper. Une occurrence « prévue » n'existe pas encore
 * en base : l'ouvrir mène à la fiche qui la portera.
 */
export class Echeancier extends Component {
    static template = "bf_echeancier.Agenda";
    static props = ["*"];

    setup() {
        this.orm = useService("orm");
        this.action = useService("action");
        const prefs = lirePrefs();
        this.state = useState({
            data: null,
            loading: true,
            error: null,
            horizon: prefs.horizon || 8,
            filtres: { ...FILTRES_DEFAUT, ...(prefs.filtres || {}) },
        });
        this.formatJour = new Intl.DateTimeFormat("fr-CA", {
            weekday: "short", day: "numeric", month: "short",
        });
        this.formatCourt = new Intl.DateTimeFormat("fr-CA", {
            day: "numeric", month: "short",
        });
        onWillStart(() => this.load());
    }

    async load() {
        this.state.loading = true;
        this.state.error = null;
        try {
            this.state.data = await this.orm.call(
                "bf.echeancier", "get_agenda", [], { weeks: this.state.horizon },
            );
        } catch (e) {
            this.state.error = e?.data?.message || e?.message || String(e);
        } finally {
            this.state.loading = false;
        }
    }

    // ------------------------------------------------------------ filtres
    garde(item) {
        const f = this.state.filtres;
        if (item.perso ? !f.perso : !f.travail) {
            return false;
        }
        if (!f[item.source]) {
            return false;
        }
        return !(f.moi && !item.moi);
    }

    basculer(cle) {
        this.state.filtres[cle] = !this.state.filtres[cle];
        this._sauver();
    }

    async changerHorizon(n) {
        if (n === this.state.horizon) {
            return;
        }
        this.state.horizon = n;
        this._sauver();
        await this.load();
    }

    _sauver() {
        ecrirePrefs({ horizon: this.state.horizon, filtres: { ...this.state.filtres } });
    }

    // ------------------------------------------------------------- données
    get enRetard() {
        return (this.state.data?.en_retard || []).filter((i) => this.garde(i));
    }

    get semaines() {
        const aujourdhui = this.state.data?.aujourdhui;
        return (this.state.data?.semaines || []).map((s, index) => {
            const items = s.items.filter((i) => this.garde(i));
            const jours = [];
            for (const item of items) {
                let jour = jours.at(-1);
                if (!jour || jour.date !== item.date) {
                    jour = { date: item.date, items: [], estAujourdhui: item.date === aujourdhui };
                    jours.push(jour);
                }
                jour.items.push(item);
            }
            return { ...s, index, items, jours };
        });
    }

    get chargeMax() {
        return Math.max(0, ...this.semaines.map((s) => s.items.length));
    }

    get total() {
        return this.semaines.reduce((n, s) => n + s.items.length, 0);
    }

    // ------------------------------------------------------------- libellés
    libelleJour(iso) {
        return this.formatJour.format(jourLocal(iso));
    }

    libelleSemaine(semaine) {
        const debut = this.formatCourt.format(jourLocal(semaine.debut));
        const fin = this.formatCourt.format(jourLocal(semaine.fin));
        return _t("Du %(debut)s au %(fin)s", { debut, fin });
    }

    reperesSemaine(semaine) {
        if (semaine.index === 0) {
            return _t("cette semaine");
        }
        if (semaine.index === 1) {
            return _t("semaine prochaine");
        }
        return _t("semaine %(n)s", { n: semaine.numero });
    }

    largeurCharge(semaine) {
        const max = this.chargeMax;
        return max ? Math.round((100 * semaine.items.length) / max) : 0;
    }

    estLaPlusChargee(semaine) {
        return semaine.items.length > 0 && semaine.items.length === this.chargeMax;
    }

    libelleSource(item) {
        return item.source === "hebergement" ? _t("Hébergement") : _t("Routine");
    }

    libelleRetard(item) {
        return item.jours_retard === 1
            ? _t("1 jour de retard")
            : _t("%(n)s jours de retard", { n: item.jours_retard });
    }

    // ------------------------------------------------------------- gestes
    ouvrir(item) {
        this.action.doAction({
            type: "ir.actions.act_window",
            res_model: item.res_model,
            res_id: item.res_id,
            views: [[false, "form"]],
            target: "current",
        });
    }
}

registry.category("actions").add("bf_echeancier.agenda", Echeancier);
