/** @odoo-module **/

import { registry } from "@web/core/registry";
import { Component, useState, onWillStart } from "@odoo/owl";
import { useService } from "@web/core/utils/hooks";
import { _t } from "@web/core/l10n/translation";

function toISODate(date) {
    const y = date.getFullYear();
    const m = String(date.getMonth() + 1).padStart(2, "0");
    const d = String(date.getDate()).padStart(2, "0");
    return `${y}-${m}-${d}`;
}

function daysAgo(n) {
    const d = new Date();
    d.setDate(d.getDate() - n);
    return toISODate(d);
}

const PRESETS = [
    { key: "7d", label: _t("7 days"), from: () => daysAgo(7), to: () => toISODate(new Date()) },
    { key: "30d", label: _t("30 days"), from: () => daysAgo(30), to: () => toISODate(new Date()) },
    { key: "90d", label: _t("90 days"), from: () => daysAgo(90), to: () => toISODate(new Date()) },
    { key: "year", label: _t("This year"), from: () => new Date().getFullYear() + "-01-01", to: () => toISODate(new Date()) },
    { key: "all", label: _t("All time"), from: () => false, to: () => false },
];

export class BfEmailDashboard extends Component {
    static template = "bf_email_management.Dashboard";
    static props = ["*"];

    setup() {
        this.orm = useService("orm");
        this.action = useService("action");
        this.notification = useService("notification");
        this.presets = PRESETS;

        const defaultPreset = PRESETS[1]; // 30 jours
        this.state = useState({
            data: null,
            loading: true,
            preset: defaultPreset.key,
            dateFrom: defaultPreset.from(),
            dateTo: defaultPreset.to(),
            // Filtre de société À PART, « Toutes » par défaut. Il ne
            // suit pas le sélecteur de sociétés d'Odoo : cocher une seule
            // société en haut à droite ne doit pas faire disparaître le
            // courrier des autres d'ici sans qu'on l'ait choisi.
            companyIds: [],
        });

        onWillStart(async () => {
            await this.loadDashboardData();
        });
    }

    async loadDashboardData() {
        this.state.loading = true;
        try {
            const args = [];
            const kwargs = {};
            if (this.state.dateFrom) kwargs.date_from = this.state.dateFrom;
            if (this.state.dateTo) kwargs.date_to = this.state.dateTo;
            if (this.state.companyIds.length) kwargs.company_ids = this.state.companyIds;
            this.state.data = await this.orm.call(
                "bf.email.dashboard",
                "get_dashboard_data",
                args,
                kwargs,
            );
        } catch (error) {
            console.error("Error loading email dashboard data:", error);
        }
        this.state.loading = false;
    }

    async refresh() {
        await this.loadDashboardData();
    }

    // ---- Date range ----

    async selectPreset(key) {
        const preset = PRESETS.find((p) => p.key === key);
        if (!preset) return;
        this.state.preset = key;
        this.state.dateFrom = preset.from();
        this.state.dateTo = preset.to();
        await this.loadDashboardData();
    }

    async onDateFromChange(ev) {
        this.state.dateFrom = ev.target.value || false;
        this.state.preset = "custom";
        await this.loadDashboardData();
    }

    async onDateToChange(ev) {
        this.state.dateTo = ev.target.value || false;
        this.state.preset = "custom";
        await this.loadDashboardData();
    }

    // ---- Société ----

    async selectCompany(companyId) {
        if (!companyId) {
            this.state.companyIds = [];
        } else {
            const ids = new Set(this.state.companyIds);
            if (ids.has(companyId)) {
                ids.delete(companyId);
            } else {
                ids.add(companyId);
            }
            this.state.companyIds = [...ids];
        }
        await this.loadDashboardData();
    }

    isCompanySelected(companyId) {
        return this.state.companyIds.includes(companyId);
    }

    // Texte des gabarits par `_t` : un littéral dans une expression OWL
    // (`t-esc="x or '…'"`) n'est jamais extrait au catalogue, il restait en français.
    neverReadTitle(count) {
        return _t("%s never read", count);
    }

    sentBarTitle(count) {
        return _t("Sent emails: %s", count);
    }

    receivedBarTitle(count) {
        return _t("Received emails: %s", count);
    }

    get companyArgs() {
        return this.state.companyIds.length ? this.state.companyIds : false;
    }

    // ---- Écarts avec la période précédente ----

    /**
     * Écart en pour cent avec la période précédente, ou null quand il n'y a
     * rien à comparer (« Tout », ou une période précédente vide).
     */
    delta(current, previous) {
        // Sous 10, l'écart en pour cent ne veut rien dire (« +7737 % » sur une
        // base dont l'historique est coupé) : on se tait.
        if (previous === undefined || previous === null || previous < 10) return null;
        return Math.round(((current - previous) / previous) * 100);
    }

    deltaLabel(value) {
        if (value === null) return "";
        return (value > 0 ? "+" : "") + value + " %";
    }

    get periodLabel() {
        if (this.state.preset === "all") return _t("all dates");
        if (this.state.dateFrom && this.state.dateTo) {
            return `${this.formatDateLabel(this.state.dateFrom)} \u2014 ${this.formatDateLabel(this.state.dateTo)}`;
        }
        if (this.state.dateFrom) return `depuis ${this.formatDateLabel(this.state.dateFrom)}`;
        return "";
    }

    formatDateLabel(dateStr) {
        if (!dateStr) return "";
        const parts = dateStr.split("-");
        return `${parts[2]}/${parts[1]}/${parts[0]}`;
    }

    // ---- Navigation helpers ----

    async _doAction(methodName, args) {
        const action = await this.orm.call(
            "bf.email.dashboard",
            methodName,
            args || [],
        );
        this.action.doAction(action);
    }

    openUnread() { this._doAction("action_view_unread"); }
    openReceived() { this._doAction("action_view_received", [this.state.dateFrom, this.state.dateTo, this.companyArgs]); }
    openSent() { this._doAction("action_view_sent", [this.state.dateFrom, this.state.dateTo, this.companyArgs]); }
    openCategory(category, direction = false) { this._doAction("action_view_by_category", [category, this.state.dateFrom, this.state.dateTo, this.companyArgs, direction]); }
    // Les tuiles du haut ouvrent la BOÎTE sur le dossier qu'elles
    // comptent ; le chiffre de la tuile est celui que le clic affiche.
    openInboxActive() { this._doAction("action_view_inbox_active", [this.companyArgs]); }
    openAwaitingReply() { this._doAction("action_view_awaiting_reply", [this.companyArgs]); }
    openClientsWaiting() { this._doAction("action_view_clients_waiting", [this.companyArgs]); }
    openFollowups() { this._doAction("action_view_followups", [this.companyArgs]); }
    openUnroutedOrphans() { this._doAction("action_view_unrouted_orphans", [this.companyArgs]); }
    openInvitations() { this._doAction("action_view_invitations"); }

    openSenderEmails(sender) {
        this._doAction("action_view_sender", [sender, this.state.dateFrom, this.state.dateTo, this.companyArgs]);
    }

    openPartner(partnerId) {
        this.action.doAction({
            type: "ir.actions.act_window",
            res_model: "res.partner",
            res_id: partnerId,
            views: [[false, "form"]],
        });
    }

    formatAge(hours) {
        if (!hours) return "";
        if (hours < 24) return Math.round(hours) + " h";
        return Math.round(hours / 24) + " j";
    }

    openAllEmails() {
        this.action.doAction({
            type: "ir.actions.act_window",
            name: _t("All emails"),
            res_model: "bf.email",
            views: [[false, "list"], [false, "kanban"], [false, "form"]],
        });
    }

    openPartnerEmails(partnerId) {
        this._doAction("action_view_partner", [partnerId, this.state.dateFrom, this.state.dateTo, this.companyArgs]);
    }

    // ---- Formatters ----

    formatHours(hours) {
        if (!hours || hours === 0) return "-";
        if (hours < 1) return Math.round(hours * 60) + " min";
        if (hours < 24) return hours.toFixed(1) + " h";
        return _t("%s d", (hours / 24).toFixed(1));
    }

    // Infobulles : écrites ici pour passer par `_t` (une chaîne dans une
    // expression de gabarit n'est jamais traduite).
    previousPeriodTitle(value) {
        return _t("Previous period: %s", value);
    }

    responseTimeTitle(rt) {
        return _t(
            "Average: %(avg)s (pulled up by a few late replies). 90% of replies go out in under %(p90)s.",
            { avg: this.formatHours(rt.avg_hours), p90: this.formatHours(rt.p90_hours) }
        );
    }

    getCategoryLabel(cat) {
        const labels = {
            client: _t("Client"),
            internal: _t("Internal"),
            vendor: _t("Vendor"),
            notification: _t("Notification"),
            monitoring: _t("Monitoring"),
            marketing: _t("Marketing"),
            uncategorized: _t("Uncategorized"),
        };
        return labels[cat] || cat;
    }

    getCategoryIcon(cat) {
        const icons = {
            client: "fa-user",
            internal: "fa-building",
            vendor: "fa-truck",
            notification: "fa-bell",
            monitoring: "fa-heartbeat",
            marketing: "fa-bullhorn",
            uncategorized: "fa-question-circle",
        };
        return icons[cat] || "fa-envelope";
    }

    getCategoryClass(cat) {
        const cls = {
            client: "text-bg-info",
            internal: "text-bg-success",
            vendor: "text-bg-warning",
            notification: "text-bg-secondary",
            monitoring: "text-bg-dark",
            marketing: "text-bg-primary",
        };
        return cls[cat] || "text-bg-light";
    }

    getMaxDailyVolume() {
        if (!this.state.data || !this.state.data.daily_volume) return 1;
        let max = 0;
        for (const d of this.state.data.daily_volume) {
            const total = (d.received || 0) + (d.sent || 0);
            if (total > max) max = total;
        }
        return max || 1;
    }

    getBarHeight(value, max) {
        if (!max || !value) return 0;
        return Math.round((value / max) * 100);
    }

    formatDay(dateStr) {
        if (!dateStr) return "";
        const parts = dateStr.split("-");
        return parts[2] + "/" + parts[1];
    }
}

registry.category("actions").add("bf_email_dashboard", BfEmailDashboard);
