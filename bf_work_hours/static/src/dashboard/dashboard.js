/** @odoo-module **/
// Working time (bf_work_hours): the overview, the app's entry once the first
// screen is answered. The person's own figures, never a colleague's;
// figures with their band, never a judgement: no score, no threshold, no colour
// that says good or bad. The server decides what is shown (bf.work.dashboard).
import { Component, onWillStart, useState } from "@odoo/owl";
import { _t } from "@web/core/l10n/translation";
import { registry } from "@web/core/registry";
import { useService } from "@web/core/utils/hooks";

// Colour follows the source, never its rank: a fixed slot per source, in the
// validated categorical order. A source this list does not know is "other".
const SOURCE_SLOTS = ["presence", "calendar", "terminal", "gen", "email", "note", "meeting_report", "timer"];

export function formatHours(hours) {
    const minutes = Math.round((hours || 0) * 60);
    if (minutes < 60) {
        return `${minutes} min`;
    }
    return `${Math.floor(minutes / 60)} h ${String(minutes % 60).padStart(2, "0")}`;
}

/** A round top for an axis in hours: 2, 4, 5, 10, 20, 40... above the highest value. */
export function niceTop(value) {
    if (!value || value <= 0) {
        return 1;
    }
    const steps = [1, 2, 4, 5, 6, 8, 10, 12, 16, 20, 25, 30, 40, 50, 60, 80, 100];
    return steps.find((step) => step >= value) || Math.ceil(value / 20) * 20;
}

export class WorkDashboard extends Component {
    static template = "bf_work_hours.Dashboard";
    static props = ["*"];

    setup() {
        this.orm = useService("orm");
        this.actionService = useService("action");
        this.state = useState({ tip: null, busy: false });
        this.formatHours = formatHours;
        onWillStart(async () => {
            this.data = await this.orm.call("bf.work.dashboard", "bf_dashboard_data", []);
        });
    }

    // ------------------------------------------------------------ sentences
    // Whole sentences with their figures in them: a translation may need another order.

    bandText(figures) {
        return _t("Between %(low)s and %(high)s", { low: formatHours(figures.low), high: formatHours(figures.high) });
    }

    get sameDaysText() {
        // Complete days only: today is not over.
        return _t("Monday to yesterday: %(now)s; the same days last week: %(before)s", {
            now: formatHours(this.data.week_now.done.hours),
            before: formatHours(this.data.week_now.before.hours),
        });
    }

    renewHours() {
        return this.actionService.doAction({
            type: "ir.actions.client",
            tag: "bf_work_hours.consent",
            target: "current",
            name: _t("Before you turn it on"),
            params: { scope: "insights", mode: "renew" },
        });
    }

    get averageText() {
        return _t("Average of %(count)s day(s) with some work", { count: this.data.average.days });
    }

    get backToBackText() {
        return _t("Meetings without a 10-minute break: %(count)s", { count: this.data.indicators.back_to_back });
    }

    get outsideText() {
        return _t("Outside working hours: %(hours)s", { hours: formatHours(this.data.indicators.outside_hours) });
    }

    get heatNote() {
        return _t(
            "Average minutes in each hour, by weekday, over %(count)s day(s) of the last 4 weeks. The stronger the colour, the more of the hour.",
            { count: this.data.heat.days }
        );
    }

    // ------------------------------------------------------------ the weeks

    get weekTop() {
        const weeks = this.data.weeks || [];
        return niceTop(Math.max(0, ...weeks.map((w) => Math.max(w.high, w.entered || 0))));
    }

    pct(value, top) {
        return `${Math.max(0, Math.min(100, ((value || 0) / top) * 100))}%`;
    }

    weekTip(week) {
        const lines = [
            _t("Week of %(date)s", { date: week.label }) + (week.current ? ` (${_t("so far")})` : ""),
            _t("Reconstructed: %(hours)s", { hours: formatHours(week.hours) }),
            this.bandText(week),
            _t("Days with some work: %(count)s", { count: week.days }),
        ];
        if (this.data.entered) {
            lines.push(_t("Entered in timesheets: %(hours)s", { hours: formatHours(week.entered) }));
        }
        return lines;
    }

    // ------------------------------------------------------------- the days

    get dayTop() {
        return niceTop(Math.max(0, ...(this.data.days || []).map((d) => d.high)));
    }

    dayTip(day) {
        if (!day.hours && !day.high) {
            return [day.label, _t("No trace")];
        }
        return [
            day.label,
            _t("Reconstructed: %(hours)s", { hours: formatHours(day.hours) }),
            this.bandText(day),
        ];
    }

    /** The sources that appear in the 14 days, in their fixed order. */
    get sourceRows() {
        const seen = new Set();
        for (const day of this.data.days || []) {
            Object.keys(day.sources).forEach((key) => seen.add(key));
        }
        const known = this.data.sources.filter((s) => seen.has(s.key));
        const knownKeys = new Set(known.map((s) => s.key));
        const unknown = [...seen].filter((key) => !knownKeys.has(key)).map((key) => ({ key, label: key }));
        return [...known, ...unknown]
            .map((source) => ({ ...source, slot: SOURCE_SLOTS.indexOf(source.key) + 1 || 0 }))
            .sort((a, b) => (a.slot || 99) - (b.slot || 99));
    }

    get sourceMax() {
        let max = 0;
        for (const day of this.data.days || []) {
            for (const value of Object.values(day.sources)) {
                max = Math.max(max, value);
            }
        }
        return max || 1;
    }

    sourceCellStyle(source, day) {
        const value = day.sources[source.key] || 0;
        if (!value) {
            return "";
        }
        // Lightness carries the amount; a floor so that a few minutes still show.
        const strength = 0.25 + 0.75 * (value / this.sourceMax);
        return `background-color: var(--bf-work-series-${source.slot || "other"}); opacity: ${strength.toFixed(2)};`;
    }

    sourceTip(source, day) {
        const value = day.sources[source.key] || 0;
        return [day.label, `${source.label}: ${value ? formatHours(value) : _t("nothing")}`];
    }

    // ------------------------------------------------------- hours of the day

    heatStyle(minutes) {
        const max = this.data.heat.max || 1;
        if (!minutes) {
            return "";
        }
        // One hue, light to dark: the sequential ramp, 5 steps.
        const step = Math.min(4, Math.floor((minutes / max) * 5));
        return `background-color: var(--bf-work-seq-${step});`;
    }

    heatTip(weekday, hour, minutes) {
        return [
            `${this.data.heat.weekdays[weekday]}, ${hour} h`,
            _t("%(minutes)s min on average", { minutes }),
        ];
    }

    get hoursOfDay() {
        return [...Array(24).keys()];
    }

    // -------------------------------------------------------------- tooltip

    showTip(ev, lines) {
        const host = ev.currentTarget.closest(".o_bf_work_dashboard_card");
        const box = ev.currentTarget.getBoundingClientRect();
        const frame = host.getBoundingClientRect();
        this.state.tip = {
            card: host.dataset.card,
            lines,
            left: Math.max(8, Math.min(frame.width - 200, box.left - frame.left + box.width / 2 - 100)),
            top: box.top - frame.top - 8,
        };
    }

    hideTip() {
        this.state.tip = null;
    }

    // -------------------------------------------------------------- actions

    openDays() {
        return this.actionService.doAction("bf_work_hours.action_bf_work_day_mine");
    }

    openChoices() {
        return this.actionService.doAction("bf_work_hours.action_bf_work_choices");
    }

    async recompute() {
        if (this.state.busy) {
            return;
        }
        this.state.busy = true;
        try {
            const result = await this.orm.call("bf.work.day", "action_bf_recompute", [[]]);
            await this.actionService.doAction(result);
        } finally {
            this.state.busy = false;
        }
    }

    openBlock(block) {
        if (block.action) {
            return this.actionService.doAction(block.action);
        }
    }
}

registry.category("actions").add("bf_work_hours.dashboard", WorkDashboard);
