/** @odoo-module **/

import { registry } from "@web/core/registry";
import { Component, useState, onWillStart } from "@odoo/owl";
import { useService } from "@web/core/utils/hooks";
import { ConfirmationDialog } from "@web/core/confirmation_dialog/confirmation_dialog";
import { user } from "@web/core/user";

// Tableau « à faire » des rencontres : trois colonnes, une carte
// par série, un bouton par carte pour la prochaine action.
export const COLUMNS = [
    { key: "prepare", title: "À préparer", icon: "fa-list-alt",
      empty: "Aucun ordre du jour à préparer." },
    { key: "write", title: "À rédiger ou réviser", icon: "fa-file-text-o",
      empty: "Aucun compte rendu à rédiger." },
    { key: "send", title: "À envoyer", icon: "fa-paper-plane-o",
      empty: "Aucun compte rendu à envoyer." },
];

export class MeetingDashboard extends Component {
    static template = "bf_meeting.Dashboard";
    static props = ["*"];

    setup() {
        this.orm = useService("orm");
        this.action = useService("action");
        this.dialog = useService("dialog");
        this.userId = user.userId;
        this.columns = COLUMNS;

        this.state = useState({
            data: null,
            loading: true,
            search: "",
            selected: {},
            groupByProject: false,
            collapsedProjects: {},
            expandedSeries: {},
            onlyMine: true,
        });

        onWillStart(async () => {
            await this.loadData();
        });
    }

    async loadData() {
        this.state.loading = true;
        try {
            this.state.data = await this.orm.call(
                "meeting.dashboard",
                "get_dashboard_data",
                []
            );
            this.state.selected = {};
        } catch (error) {
            console.error("Error loading meeting dashboard:", error);
        }
        this.state.loading = false;
    }

    async refresh() {
        await this.loadData();
    }

    formatDate(iso) {
        if (!iso) return "";
        // Les dates arrivent en UTC sans fuseau (« AAAA-MM-JJ HH:MM:SS ») :
        // les lire comme UTC, puis les rendre au fuseau du navigateur.
        const dt = new Date(iso.replace(" ", "T") + "Z");
        return dt.toLocaleDateString("fr-CA", {
            weekday: "short",
            month: "short",
            day: "2-digit",
            hour: "2-digit",
            minute: "2-digit",
        });
    }

    formatDelay(hours) {
        if (hours === false || hours === null || hours === undefined) return "—";
        if (hours < 48) return `${Math.round(hours)} h`;
        return `${Math.round(hours / 24)} j`;
    }

    cardBorderClass(card) {
        if (card.column === "prepare") return card.days_until <= 2 ? "border-warning" : "";
        if (card.column === "write") return card.days_overdue > 14 ? "border-danger" : "border-warning";
        return "border-info";
    }

    stepClass(status) {
        switch (status) {
            case "done":    return "bf_dot_done";
            case "current": return "bf_dot_current";
            case "skipped": return "bf_dot_skipped";
            case "na":      return "bf_dot_na";
            default:        return "bf_dot_pending";
        }
    }

    stepTitle(step) {
        const suffix = {
            done: " — fait",
            current: " — à faire (clic : ignorer)",
            skipped: " — ignorée (clic : réactiver)",
            na: " — sans objet, la rencontre a eu lieu",
            pending: " — à venir (clic : ignorer)",
        }[step.status] || "";
        return step.full + suffix;
    }

    // ---- Filtering ----

    matchesSearch(card) {
        const q = this.state.search.trim().toLowerCase();
        if (!q) return true;
        return [card.name, card.project_name, card.partner_name, card.resp_name]
            .some((v) => (v || "").toLowerCase().includes(q));
    }

    matchesMine(card) {
        if (!this.state.onlyMine) return true;
        return card.resp_id === this.userId;
    }

    filteredCards(column) {
        const list = (this.state.data.columns || {})[column] || [];
        return list.filter((c) => this.matchesSearch(c) && this.matchesMine(c));
    }

    // Les tuiles suivent la recherche et « Mes responsabilités », comme les cartes.
    displayedKpis() {
        const kpis = { ...this.state.data.kpis };
        for (const col of COLUMNS) {
            kpis[col.key] = this.filteredCards(col.key).length;
        }
        return kpis;
    }

    hiddenCount(column) {
        const total = (this.state.data.column_totals || {})[column] || 0;
        const shown = ((this.state.data.columns || {})[column] || []).length;
        return Math.max(total - shown, 0);
    }

    groupedCards(column) {
        const groups = {};
        for (const c of this.filteredCards(column)) {
            const key = c.project_id || 0;
            if (!groups[key]) {
                groups[key] = {
                    project_id: c.project_id,
                    project_name: c.project_name || "(Sans projet)",
                    cards: [],
                };
            }
            groups[key].cards.push(c);
        }
        return Object.values(groups).sort((a, b) =>
            a.project_name.localeCompare(b.project_name)
        );
    }

    toggleProjectCollapse(projectId) {
        const key = projectId || 0;
        this.state.collapsedProjects[key] = !this.state.collapsedProjects[key];
    }

    isProjectCollapsed(projectId) {
        return !!this.state.collapsedProjects[projectId || 0];
    }

    toggleSeries(card) {
        this.state.expandedSeries[card.id] = !this.state.expandedSeries[card.id];
    }

    isSeriesExpanded(card) {
        return !!this.state.expandedSeries[card.id];
    }

    // ---- Selection ----

    toggleSelect(card) {
        if (this.state.selected[card.event_id]) {
            delete this.state.selected[card.event_id];
        } else {
            this.state.selected[card.event_id] = true;
        }
    }

    isSelected(card) {
        return !!this.state.selected[card.event_id];
    }

    selectedCount() {
        return Object.keys(this.state.selected).length;
    }

    clearSelection() {
        this.state.selected = {};
    }

    async dismissSelection() {
        const ids = Object.keys(this.state.selected).map(Number);
        if (!ids.length) return;
        await this.orm.call("meeting.dashboard", "dismiss_events", [ids]);
        await this.loadData();
    }

    // ---- Actions ----

    async runAction(item) {
        const recordId = item.next_action === "link_record"
            ? item.link_record_id
            : item.record_id;
        return this.call(item.next_action, item.event_id, item.agenda_id, recordId);
    }

    async call(key, eventId, agendaId, recordId) {
        const act = await this.orm.call(
            "meeting.dashboard",
            "run_card_action",
            [key, eventId || false, agendaId || false, recordId || false]
        );
        if (act) {
            await this.action.doAction(act);
        }
    }

    // Rattacher le compte rendu `choice` à la rencontre de la carte, ou la
    // rencontre `choice` au compte rendu de la carte.
    linkChoice(card, choice) {
        return choice.kind === "record"
            ? this.call("link_record", card.event_id, false, choice.id)
            : this.call("link_event", choice.id, false, card.record_id);
    }

    createNewRecord(card) {
        return this.call("create_record_new", card.event_id, false, false);
    }

    async openRecord(model, resId) {
        if (!resId) return;
        const act = await this.orm.call(
            "meeting.dashboard",
            "open_record",
            [model, resId]
        );
        return this.action.doAction(act);
    }

    openEvent(card)  { return this.openRecord("calendar.event", card.event_id); }
    openAgenda(card) { return this.openRecord("meeting.agenda", card.agenda_id); }
    openReport(card) { return this.openRecord("meeting.record", card.record_id); }

    rsvpClass(row) {
        return {
            declined: "text-bg-danger",
            pending: "text-bg-warning",
            tentative: "text-bg-secondary",
        }[row.signal] || "text-bg-light";
    }

    rsvpLabel(row) {
        return { declined: "Refus", pending: "Sans réponse", tentative: "Peut-être" }[row.signal] || "";
    }

    relancer(row) {
        this.dialog.add(ConfirmationDialog, {
            title: "Relancer les invités",
            body: `Renvoyer l'invitation de « ${row.name} » aux invités obligatoires qui n'ont pas répondu ?`,
            confirmLabel: "Relancer",
            confirm: async () => {
                await this.call("rsvp_relance", row.event_id, false, false);
                await this.loadData();
            },
            cancel: () => {},
        });
    }

    async dismissEvent(card) {
        if (!card.event_id) return;
        await this.orm.call("meeting.dashboard", "dismiss_event", [card.event_id]);
        await this.loadData();
    }

    async dismissSeries(card) {
        if (!card.series_id) return;
        await this.orm.call("meeting.dashboard", "dismiss_series", [card.series_id]);
        await this.loadData();
    }

    async toggleStepSkip(card, step) {
        // Une étape faite ou sans objet ne s'ignore pas ; une rencontre sans
        // événement n'a nulle part où garder ses étapes ignorées.
        if (step.status === "done" || step.status === "na" || !card.event_id) return;
        await this.orm.call(
            "meeting.dashboard",
            "toggle_step_skip",
            [card.event_id, step.idx]
        );
        await this.loadData();
    }
}

registry.category("actions").add("meeting_dashboard", MeetingDashboard);
