/** @odoo-module **/
// Pomodoro in the systray. The sessions live on the server: the
// countdown is computed from the planned end it returns, corrected by the gap
// between the browser's clock and the server's, so every tab shows the same.
import { Component, onMounted, onWillUnmount, useState } from "@odoo/owl";
import { Dropdown } from "@web/core/dropdown/dropdown";
import { DropdownItem } from "@web/core/dropdown/dropdown_item";
import { deserializeDateTime } from "@web/core/l10n/dates";
import { _t } from "@web/core/l10n/translation";
import { registry } from "@web/core/registry";
import { useService } from "@web/core/utils/hooks";

const MODEL = "bf.metronome.pomodoro";
// Every minute while a session runs (another tab may stop it); every five otherwise.
const POLL_MS = 60000;
const IDLE_POLLS = 5;

export class BfPomodoroSystray extends Component {
    static template = "bf_metronome.PomodoroSystray";
    static components = { Dropdown, DropdownItem };
    static props = [];

    setup() {
        this.orm = useService("orm");
        this.notification = useService("notification");
        this.action = useService("action");
        this.state = useState({ data: null, remaining: 0, busy: false, intention: "", week: null });
        this._idle = 0;
        this._offset = 0;
        this._tick = null;
        this._poll = null;
        this._onVisible = () => {
            if (!document.hidden) {
                this.refresh();
            }
        };
        onMounted(() => {
            this.refresh();
            this._tick = setInterval(() => this._onTick(), 1000);
            this._poll = setInterval(() => this._onPoll(), POLL_MS);
            document.addEventListener("visibilitychange", this._onVisible);
        });
        onWillUnmount(() => {
            clearInterval(this._tick);
            clearInterval(this._poll);
            document.removeEventListener("visibilitychange", this._onVisible);
        });
    }

    get running() {
        return this.state.data && this.state.data.running;
    }

    get phaseLabels() {
        return {
            focus: _t("Focus"),
            short_break: _t("Short break"),
            long_break: _t("Long break"),
        };
    }

    get nextLabel() {
        const next = this.state.data && this.state.data.next_phase;
        return this.phaseLabels[next || "focus"];
    }

    get week() {
        return this.state.week;
    }

    _onPoll() {
        if (this.running || ++this._idle >= IDLE_POLLS) {
            this._idle = 0;
            this.refresh();
        }
    }

    async loadWeek() {
        this.refresh();
        this.state.week = await this.orm.call(MODEL, "bf_pomodoro_week", []);
    }

    formatHours(value) {
        const minutes = Math.round((value || 0) * 60);
        return `${Math.floor(minutes / 60)} h ${String(minutes % 60).padStart(2, "0")}`;
    }

    get display() {
        const s = Math.max(0, Math.ceil(this.state.remaining / 1000));
        return `${String(Math.floor(s / 60)).padStart(2, "0")}:${String(s % 60).padStart(2, "0")}`;
    }

    _apply(data) {
        this._offset = Date.now() - deserializeDateTime(data.server_now).toMillis();
        this.state.data = data;
        this._computeRemaining();
        for (const done of data.just_done || []) {
            this._announce(done);
        }
    }

    _computeRemaining() {
        const running = this.running;
        this.state.remaining = running
            ? deserializeDateTime(running.date_planned_stop).toMillis() - (Date.now() - this._offset)
            : 0;
    }

    _onTick() {
        if (!this.running) {
            return;
        }
        this._computeRemaining();
        if (this.state.remaining <= 0 && !this.state.busy) {
            // The server closes the session at its planned end and says so once.
            this.refresh();
        }
    }

    async refresh() {
        if (this.state.busy) {
            return;
        }
        this.state.busy = true;
        try {
            this._apply(await this.orm.call(MODEL, "bf_pomodoro_state", []));
        } finally {
            this.state.busy = false;
        }
    }

    async start(phase) {
        this._askPermission();
        const next = phase || (this.state.data && this.state.data.next_phase) || "focus";
        const intention = next === "focus" ? this.state.intention.trim() : "";
        this._apply(await this.orm.call(MODEL, "bf_pomodoro_start", [phase || false, intention || false]));
        if (next === "focus") {
            this.state.intention = "";
        }
    }

    onIntentionKeydown(ev) {
        if (ev.key === "Enter") {
            ev.preventDefault();
            this.start("focus");
        }
    }

    async answer(sessionId, done) {
        await this.orm.call(MODEL, "bf_pomodoro_answer", [sessionId, done]);
    }

    async stop() {
        this._apply(await this.orm.call(MODEL, "bf_pomodoro_stop", []));
    }

    openSettings() {
        this.action.doAction("base.action_res_users_my");
    }

    openWeeks() {
        this.action.doAction("bf_metronome.action_bf_metronome_week");
    }

    _askPermission() {
        if (window.Notification && Notification.permission === "default") {
            Notification.requestPermission();
        }
    }

    _announce(done) {
        const focus = done.phase === "focus";
        let message = focus ? _t("Focus done. Time for a break.") : _t("Break over. Ready to focus?");
        const buttons = [];
        let close = () => {};
        if (focus && done.intention) {
            message = _t("Focus done: “%s”. Done?", done.intention);
            buttons.push(
                { name: _t("Done"), primary: true, onClick: () => { this.answer(done.id, true); close(); } },
                { name: _t("Not yet"), onClick: () => { this.answer(done.id, false); close(); } },
            );
        }
        buttons.push({
            name: _t("Start: %s", this.nextLabel),
            primary: !buttons.length,
            onClick: () => { this.start(); close(); },
        });
        close = this.notification.add(message, {
            title: _t("Pomodoro"),
            type: "info",
            sticky: true,
            buttons,
        });
        if (window.Notification && Notification.permission === "granted" && document.hidden) {
            new Notification(_t("Pomodoro"), { body: message, tag: "bf-pomodoro" });
        }
        this._beep();
    }

    _beep() {
        try {
            const Ctx = window.AudioContext || window.webkitAudioContext;
            if (!Ctx) {
                return;
            }
            const ctx = new Ctx();
            const osc = ctx.createOscillator();
            const gain = ctx.createGain();
            osc.frequency.value = 880;
            gain.gain.setValueAtTime(0.15, ctx.currentTime);
            gain.gain.exponentialRampToValueAtTime(0.001, ctx.currentTime + 0.6);
            osc.connect(gain).connect(ctx.destination);
            osc.start();
            osc.stop(ctx.currentTime + 0.6);
            osc.onended = () => ctx.close();
        } catch {
            // No sound is not an error.
        }
    }
}

registry.category("systray").add("bf_metronome.Pomodoro", { Component: BfPomodoroSystray }, { sequence: 3 });
