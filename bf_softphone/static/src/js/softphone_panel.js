/** @odoo-module **/
import { Component, useState, useEffect, useRef, onWillUnmount } from "@odoo/owl";
import { useService } from "@web/core/utils/hooks";
import { _t } from "@web/core/l10n/translation";
import { deserializeDateTime } from "@web/core/l10n/dates";

const luxonNow = () => luxon.DateTime.local();
import { GreetingRecorder, blobToGreeting } from "./softphone_greeting";
import { formatNumber, initials, avatarHue } from "./softphone_format";

// Touches du clavier, avec les lettres d'un vrai téléphone.
const PAD = [["1", ""], ["2", "ABC"], ["3", "DEF"], ["4", "GHI"], ["5", "JKL"],
    ["6", "MNO"], ["7", "PQRS"], ["8", "TUV"], ["9", "WXYZ"], ["*", ""], ["0", "+"], ["#", ""]];

export class SoftphonePanel extends Component {
    static template = "bf_softphone.Panel";
    static props = { close: { type: Function, optional: true } };

    setup() {
        this.phone = useService("bf_softphone");
        this.action = useService("action");
        // ⚠️ useState(...) est OBLIGATOIRE ici. `phone.state` est un objet
        // `reactive()` du service : le lire directement donne les bonnes valeurs
        // au PREMIER rendu, mais n'ABONNE PAS le composant. Sans abonnement, le
        // passage « ça sonne » → « en communication » ne redessine rien : le
        // panneau restait sur l'écran d'appel entrant et le bouton Raccrocher
        // n'apparaissait jamais (signalé en ces termes : « je ne peux pas
        // raccrocher »). Les rendus qu'on observait venaient par accident d'un
        // AUTRE état réactif (this.ui / this.local) qui, lui, était abonné.
        this.state = useState(this.phone.state);
        // `dtmf` garde la trace des touches envoyées pendant l'appel : sans
        // retour visuel, on ne sait pas si le menu a reçu le 2 ou le 22.
        this.local = useState({
            dial: "", results: [], history: [], padOpen: false, dtmf: "",
            // Messagerie
            tab: "dial", vm: [], vmLoaded: false, recording: false, greetingBusy: false,
            // Collègues et transfert
            colleagues: [], colleaguesLoaded: false, pbx: true, transferOpen: false,
            // Transfert annoncé, réglages du son
            transferMode: "direct", audio: null,
            // Panneau : Récents, message ouvert, horloge de l'appel
            historyLoaded: false, vmOpen: false, now: Date.now(),
        });
        this.padKeys = PAD;
        this.formatNumber = formatNumber;
        this.initials = initials;
        this.dialInput = useRef("dialInput");
        this.notification = useService("notification");
        this._searchTimer = null;
        this._recorder = null;

        // Récents : relus à l'ouverture de l'onglet et après chaque appel.
        useEffect(
            (tab, inCall) => { if (tab === "recents" && !inCall) this.loadHistory(); },
            () => [this.local.tab, this.state.inCall],
        );
        // Horloge de l'appel : une seconde, seulement pendant l'appel.
        useEffect(
            (inCall) => {
                if (!inCall) return;
                this.local.now = Date.now();
                const t = setInterval(() => { this.local.now = Date.now(); }, 1000);
                return () => clearInterval(t);
            },
            () => [this.state.inCall],
        );
        // Le clavier prend le focus : on tape le numéro sans viser le champ.
        // ⚠️ Seulement si le focus n'est pas déjà ailleurs dans Odoo : à la fin
        // d'une sonnerie ou d'un appel, le panneau ne doit pas arracher le
        // curseur à un courriel ou une note en cours.
        this.rootRef = useRef("root");
        useEffect(
            (tab, busy, el) => {
                if (tab !== "dial" || busy || !el) return;
                const actif = document.activeElement;
                const libre = !actif || actif === document.body
                    || (this.rootRef.el && this.rootRef.el.contains(actif));
                if (libre) el.focus({ preventScroll: true });
            },
            () => [this.local.tab, this.state.ringing || this.state.inCall, this.dialInput.el],
        );
        // La liste se relit quand on ouvre l'onglet ET à chaque avis du bus
        // (message arrivé, écouté ailleurs, retiré).
        useEffect(
            (tick, tab) => { if (tab === "voicemail") this.loadVoicemail(); },
            () => [this.state.vmTick, this.local.tab],
        );
        // Présence : relue toutes les dix secondes, et seulement tant que la
        // liste est à l'écran (onglet Collègues ou choix d'un transfert).
        useEffect(
            (tab, transferOpen, inCall) => {
                const visible = (tab === "colleagues" && !inCall) || (transferOpen && inCall);
                if (!visible) return;
                this.loadColleagues();
                // 4 s : assez vif pour voir un collègue sonner et l'intercepter.
                const t = setInterval(() => this.loadColleagues(), 4000);
                return () => clearInterval(t);
            },
            () => [this.local.tab, this.local.transferOpen, this.state.inCall],
        );
        useEffect(
            (inCall) => { if (!inCall) this.local.transferOpen = false; },
            () => [this.state.inCall],
        );
        // Une consultation démarrée ferme le choix du collègue.
        useEffect(
            (consulting) => { if (consulting) this.local.transferOpen = false; },
            () => [this.state.consulting],
        );
        useEffect(
            (tab) => { if (tab === "settings") this.loadSettings(); },
            () => [this.local.tab],
        );
        onWillUnmount(() => { if (this._recorder) this._recorder.cancel(); });
    }

    // ---------- collègues et transfert ----------
    async loadColleagues() {
        try {
            const r = await this.phone.colleagues();
            this.local.colleagues = r.colleagues || [];
            this.local.pbx = !!r.pbx;
        } catch (e) {
            this.local.colleagues = [];
            this.local.pbx = false;
        }
        this.local.colleaguesLoaded = true;
    }

    presenceLabel(c) {
        return {
            busy: _t("On a call"),
            ringing: _t("Phone ringing"),
            available: _t("Phone ready"),
            mobile: _t("Reachable on mobile"),
            offline: _t("Phone offline"),
        }[c.presence] || _t("Presence unknown");
    }

    presenceClass(c) {
        return {
            busy: "text-danger",
            ringing: "text-warning",
            available: "text-success",
            mobile: "text-info",
        }[c.presence] || "text-muted";
    }

    avatarUrl(c) { return `/web/image/res.users/${c.id}/avatar_128`; }

    callColleague(c) {
        if (this.state.inCall) return;
        // Un collègue qui sonne : on intercepte son appel (**poste, PickupChan
        // au PBX) au lieu de l'appeler.
        this.phone.callNumber(c.presence === "ringing" ? `**${c.ext}` : c.ext);
    }
    get pickupTitle() { return _t("Answer this call from here"); }

    toggleTransfer() { this.local.transferOpen = !this.local.transferOpen; }

    transferTo(c) {
        // « Annoncer d'abord » : l'appelant attend, on parle au collègue, puis
        // on relie les deux (transfert accompagné).
        const fait = this.local.transferMode === "announce"
            ? this.phone.startConsult(c.ext, c.name)
            : this.phone.transfer(c.ext, c.name);
        if (fait) this.local.transferOpen = false;
    }

    // ---------- attente, transfert annoncé, réglages ----------
    hold() { this.phone.toggleHold(); }
    completeTransfer() { this.phone.completeTransfer(); }
    cancelConsult() { this.phone.cancelConsult(); }
    mergeConsult() { this.phone.mergeConsult(); }
    get hangupAllTitle() { return _t("Hang up for everyone"); }
    get dropConsultTitle() {
        return _t("Hang up on %s; you stay with the caller",
            this.state.consultName || this.state.consultNumber);
    }
    setTransferMode(mode) { this.local.transferMode = mode; }

    get holdTitle() {
        return this.state.onHold ? _t("Resume the call") : _t("Put the call on hold");
    }

    async loadSettings() {
        this.local.audio = await this.phone.listAudioDevices();
        this.phone.refreshDnd();
    }

    async allowNames() {
        this.local.audio = await this.phone.allowDeviceNames();
    }

    setAudio(kind, ev) {
        this.phone.setAudioPref(kind, ev.target.value);
        if (this.local.audio) this.local.audio.prefs[kind] = ev.target.value;
    }

    deviceLabel(d, index) {
        return d.label || _t("Device %s", index + 1);
    }

    async setDnd(origin, ev) {
        try {
            await this.phone.setDnd(origin, ev.target.value);
        } catch (e) {
            this.notification.add(_t("The setting was not saved."), { type: "danger" });
        }
    }

    // ---------- messagerie vocale ----------
    showTab(tab) { this.local.tab = tab; }

    get voicemailTabLabel() {
        return this.state.voicemail
            ? _t("Voicemail (%s)", this.state.voicemail) : _t("Voicemail");
    }

    async loadVoicemail() {
        try { this.local.vm = await this.phone.voicemailList(); }
        catch (e) { this.local.vm = []; }
        this.local.vmLoaded = true;
    }

    audioUrl(m) { return `/web/content/bf.softphone.voicemail/${m.id}/audio`; }
    get greetingUrl() { return `/bf_softphone/greeting/me?v=${this.state.greetingVersion}`; }

    vmWho(m) { return m.name || m.number || _t("Unknown caller"); }
    vmWhen(m) {
        if (!m.date) return "";
        const d = deserializeDateTime(m.date);
        const jour = this.recentWhen({ date: m.date });
        return d.hasSame(luxonNow(), "day") ? jour : `${jour}, ${d.toLocaleString(luxon.DateTime.TIME_SIMPLE)}`;
    }
    vmLength(m) {
        const s = m.duration || 0;
        return `${Math.floor(s / 60)}:${String(s % 60).padStart(2, "0")}`;
    }

    async onPlay(m) {
        if (m.heard) return;
        m.heard = true;
        try { await this.phone.voicemailMarkHeard(m.id); }
        catch (e) { m.heard = false; }
    }

    async discard(m) {
        if (!window.confirm(_t("Delete this message? It is removed from the PBX and archived in Odoo."))) return;
        await this.phone.voicemailDiscard(m.id);
        this.local.vm = this.local.vm.filter((x) => x.id !== m.id);
    }

    callBack(m) {
        if (!m.number) return;
        this.local.tab = "dial";
        this.phone.callNumber(m.number);
    }

    openAllVoicemail() {
        this.action.doAction("bf_softphone.voicemail_action");
    }

    async _saveGreeting(blob) {
        if (!blob) return;
        this.local.greetingBusy = true;
        try {
            const { base64 } = await blobToGreeting(blob);
            await this.phone.setGreeting(base64);
            this.notification.add(_t("Greeting saved."), { type: "success" });
        } catch (e) {
            const msg = (e && e.data && e.data.message) || (e && e.message) || "";
            this.notification.add(_t("The greeting could not be saved. %s", msg), { type: "danger" });
        } finally {
            this.local.greetingBusy = false;
        }
    }

    async startRecording() {
        if (this.local.recording || this.state.inCall) return;
        this._recorder = new GreetingRecorder(() => this.stopRecording());
        try {
            await this._recorder.start();
            this.local.recording = true;
        } catch (e) {
            this._recorder = null;
            this.notification.add(_t("The microphone is not available."), { type: "warning" });
        }
    }

    async stopRecording() {
        if (!this._recorder) return;
        const rec = this._recorder;
        this._recorder = null;
        this.local.recording = false;
        await this._saveGreeting(await rec.stop());
    }

    async onGreetingFile(ev) {
        const file = ev.target.files && ev.target.files[0];
        ev.target.value = "";
        if (file) await this._saveGreeting(file);
    }

    async clearGreeting() {
        if (!window.confirm(_t("Remove your greeting? Callers will hear the default one."))) return;
        await this.phone.clearGreeting();
    }

    // ---------- composition ----------
    press(k) {
        if (this.state.inCall) {
            // En communication, une touche n'écrit pas un numéro : elle répond
            // au menu d'en face (RFC 4733, le poste est en dtmf_mode=rfc4733).
            this.phone.sendDTMF(k);
            this.local.dtmf = (this.local.dtmf + k).slice(-16);
            return;
        }
        this.local.dial += k;
        this.onSearch();
    }

    togglePad() {
        this.local.padOpen = !this.local.padOpen;
        if (!this.local.padOpen) this.local.dtmf = "";
    }
    del() { this.local.dial = this.local.dial.slice(0, -1); this.onSearch(); }

    call() {
        const n = this.local.dial.trim();
        if (n) this.phone.callNumber(n);
    }
    callNumber(n) { this.phone.callNumber(n); }

    // ---------- libellés traduits du gabarit ----------
    get muteTitle() {
        return this.state.muted ? _t("Unmute microphone") : _t("Mute microphone");
    }
    get dtmfLabel() {
        return _t("Sent: %s", this.local.dtmf);
    }

    answer() { this.phone.answer(); }
    hangup() { this.phone.hangup(); }
    mute() { this.phone.toggleMute(); }

    // ---------- recherche de contacts (débounce) ----------
    onSearch() {
        const term = this.local.dial.trim();
        if (this._searchTimer) clearTimeout(this._searchTimer);
        if (term.length < 2 || /^[0-9*#+\s]+$/.test(term)) { this.local.results = []; return; }
        this._searchTimer = setTimeout(async () => {
            try { this.local.results = await this.phone.searchContacts(term); }
            catch (e) { this.local.results = []; }
        }, 250);
    }
    pickContact(c) {
        this.local.results = [];
        this.phone.callNumber(c.number);
    }

    // ---------- historique ----------
    async loadHistory() {
        try {
            const rows = await this.env.services.orm.call("res.users", "softphone_recent_calls", [], { limit: 40 });
            this.local.history = rows.map((r) => ({
                ...r,
                name: r.name || formatNumber(r.number) || _t("Unknown"),
            }));
        } catch (e) { this.local.history = []; }
        this.local.historyLoaded = true;
    }

    recentSub(h) {
        const n = formatNumber(h.number);
        const parts = [];
        if (h.type === "missed") parts.push(_t("Missed"));
        if (n && n !== h.name) parts.push(n);
        if (h.duration && h.type !== "missed") parts.push(this.duree(h.duration));
        return parts.join(" · ");
    }

    recentWhen(h) {
        if (!h.date) return "";
        const d = deserializeDateTime(h.date);
        const now = luxonNow();
        if (d.hasSame(now, "day")) return d.toLocaleString(luxon.DateTime.TIME_SIMPLE);
        if (d.hasSame(now.minus({ days: 1 }), "day")) return _t("Yesterday");
        if (now.diff(d, "days").days < 7) return d.toFormat("ccc");
        return d.toLocaleString({ day: "numeric", month: "short" });
    }

    duree(sec) {
        const m = Math.floor(sec / 60), s = sec % 60;
        return `${m}:${String(s).padStart(2, "0")}`;
    }

    // ---------- présentation ----------
    avatarStyle(name) {
        return `--bf-sp-hue: ${avatarHue(name)}`;
    }
    get peerTitle() {
        return this.state.peerName || formatNumber(this.state.peerNumber) || _t("Unknown caller");
    }
    get peerSub() {
        return this.state.peerName ? formatNumber(this.state.peerNumber) : "";
    }
    get peerInitials() { return initials(this.state.peerName); }
    get peerImage() { return `/web/image/res.partner/${this.state.partnerId}/avatar_128`; }
    get peerAvatarStyle() { return this.avatarStyle(this.state.peerName || this.state.peerNumber); }
    get openContactTitle() { return _t("Open the contact"); }
    get callTimer() {
        const debut = this.state.talkingSince;
        if (!debut) return _t("Calling…");
        return this.duree(Math.max(0, Math.floor((this.local.now - debut) / 1000)));
    }
    get muteLabel() { return _t("Mute"); }
    get unmuteLabel() { return _t("Unmute"); }
    get holdLabel() { return _t("Hold"); }
    get resumeLabel() { return _t("Resume"); }
    get dialHint() {
        const f = formatNumber(this.local.dial);
        return f !== this.local.dial.trim() ? f : "";
    }

    onDialKey(ev) {
        if (ev.key === "Enter") { ev.preventDefault(); this.call(); }
        else if (ev.key === "Escape" && this.local.dial) {
            ev.preventDefault(); ev.stopPropagation();
            // Le champ aussi, tout de suite : sinon une frappe arrivée avant le
            // rendu suivant s'ajoutait à l'ancien numéro (t-model relit le DOM).
            ev.target.value = "";
            this.local.dial = ""; this.local.results = [];
        }
    }

    callRecent(h) { if (h.number) this.callNumber(h.number); }

    get blockTitle() { return _t("Block this number"); }
    get unblockTitle() { return _t("Unblock this number"); }

    async toggleBlock(h) {
        const orm = this.env.services.orm;
        const qui = h.name || formatNumber(h.number);
        if (h.blocked) {
            await orm.call("res.users", "softphone_unblock_number", [h.number]);
            this.notification.add(_t("%s is no longer blocked.", qui), { type: "info" });
        } else {
            if (!window.confirm(_t("Block %s? Their calls to the business line will no longer ring: they will hear a not-in-service tone.", qui))) return;
            await orm.call("res.users", "softphone_block_number", [h.number]);
            this.notification.add(_t("%s is blocked.", qui), { type: "success" });
        }
        await this.loadHistory();
    }

    toggleVm(m) { this.local.vmOpen = this.local.vmOpen === m.id ? false : m.id; }

    openPartner() {
        if (!this.state.partnerId) return;
        this.action.doAction({
            type: "ir.actions.act_window",
            res_model: "res.partner",
            res_id: this.state.partnerId,
            views: [[false, "form"]],
            target: "current",
        });
    }
}
