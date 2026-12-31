/** @odoo-module **/
/*
 * Le ruban de la boîte, dans la fiche d'un courriel.
 *
 * La fiche (liste, kanban, « fiche complète », lien direct d'un collègue) avait
 * ses propres boutons d'en-tête, à la manière d'Odoo : douze, dont deux en
 * double, et onze gestes de la boîte manquaient. Elle rend maintenant le MÊME
 * gabarit que l'aperçu (`bf_email_management.EmailRibbon`) : mêmes boutons,
 * libellés, icônes et raccourcis, et la même préférence de repli.
 *
 * Le gabarit appelle des méthodes par leur nom (`runAction`, `markHandled`,
 * `quickReroute`…). La boîte les tient pour une liste et une sélection ; ce
 * composant les tient pour UNE ligne, celle de la fiche. Chaque geste passe
 * par le même `inbox_run_action` que la boîte, puis relit la fiche.
 *
 * La fiche d'un courriel d'autrui (zone admin) reste en lecture seule : le
 * serveur ne rend pas de ruban (`can_act` faux) et ce composant n'affiche rien.
 */

import {
    Component,
    onMounted,
    onWillStart,
    onWillUnmount,
    onWillUpdateProps,
    useExternalListener,
    useState,
} from "@odoo/owl";
import { registry } from "@web/core/registry";
import { useService } from "@web/core/utils/hooks";
import { useHotkey } from "@web/core/hotkeys/hotkey_hook";
import { rpc } from "@web/core/network/rpc";
import { _t } from "@web/core/l10n/translation";
import { standardWidgetProps } from "@web/views/widgets/standard_widget_props";
import { useRecordObserver } from "@web/model/relational_model/utils";
import {
    loadSettings,
    persistSettings,
    formatRelativeDate,
    claimKeys,
    releaseKeys,
    ownsKeys,
} from "./bf_email_ui_common";

// Même plafond que la boîte ; ici, une seule ligne part à la fois.
const ERREUR = (err) => (err && err.data && err.data.message) || (err && err.message) || err;

export class BfEmailFormRibbon extends Component {
    static template = "bf_email_management.FormRibbon";
    static props = { ...standardWidgetProps };

    setup() {
        this.orm = useService("orm");
        this.action = useService("action");
        this.notification = useService("notification");
        // `ribbonInForm` cache au gabarit partagé ce qui n'a pas de sens ici
        // (« Ouvrir la fiche complète » : on y est).
        this.ribbonInForm = true;
        this.state = useState({
            preview: null,
            acting: false,
            settings: loadSettings(),
            genAvailable: false,
            genChatAvailable: false,
            genLoading: false,
            genSending: false,
            genText: null,
            genKind: null,
            attachmentsOpen: false,
        });
        // Le courriel VISÉ, noté tout de suite : OWL ne remplace `this.props`
        // qu'après `onWillUpdateProps`, et une réponse en vol ne doit jamais
        // écrire le ruban d'un courriel sur un autre.
        this._cible = this.props.record.resId;
        this._signature = this._signatureDe(this.props.record);
        onWillStart(async () => {
            await Promise.all([this._load(), this._loadGenAvailability()]);
        });
        // Odoo garde le MÊME composant quand la fiche passe
        // à un autre courriel (« suivant », « Nouveau ») ; sans ceci, le ruban
        // gardait l'en-tête, l'état et le droit d'agir du courriel précédent.
        onWillUpdateProps((next) => {
            if (next.record.resId !== this._cible) {
                this._cible = next.record.resId;
                this._signature = this._signatureDe(next.record);
                this.state.preview = null;
                this.state.attachmentsOpen = false;
                this.state.genLoading = false;
                this.closeGen();
                // Pas d'`await` : le pager et la fiche se rendent sans attendre
                // le ruban, qui arrive quand sa lecture revient.
                this._load(next.record.resId);
            }
        });
        // Même courriel, fiche modifiée et enregistrée (statut, contact,
        // dossier) : le ruban se relit, sinon sa pastille et ses gestes datent.
        useRecordObserver((record) => {
            if (record.resId !== this._cible) return;
            const sig = this._signatureDe(record);
            if (sig !== this._signature) {
                this._signature = sig;
                this._load(record.resId);
            }
        });
        // Les touches de la boîte suivent la pile `claimKeys` : le panneau du
        // systray ouvert par-dessus la fiche les prend, et la fiche se tait.
        onMounted(() => claimKeys(this));
        onWillUnmount(() => releaseKeys(this));
        // « ! » (Pourriel) : hors de la liste blanche des raccourcis d'Odoo,
        // câblé à la main comme dans la boîte. Pas dans un champ en saisie,
        // pas sous une fenêtre ouverte.
        useExternalListener(window, "keydown", (ev) => {
            if (ev.key !== "!" || ev.ctrlKey || ev.metaKey || ev.altKey) return;
            if (ev.repeat || ev.defaultPrevented || !ownsKeys(this)) return;
            const cible = ev.target;
            if (cible && (cible.isContentEditable || ["INPUT", "TEXTAREA", "SELECT"].includes(cible.tagName))) return;
            if (document.querySelector(".modal.show, .o_dialog")) return;
            ev.preventDefault();
            this.reportSpam();
        });

        // Les touches de la boîte. Odoo ne les déclenche pas dans un champ
        // en saisie, ni quand une fenêtre est ouverte par-dessus la fiche.
        useHotkey("r", () => this.runAction("reply"));
        useHotkey("shift+r", () => this.runAction("reply_all"));
        useHotkey("f", () => this.runAction("forward"));
        useHotkey("e", () => this.markHandled());
        useHotkey("y", () => this.quickReroute(null));
        useHotkey("h", () => this.runAction("snooze"));
        useHotkey("t", () => this.runAction("activity"));
        useHotkey("m", () => this.toggleMute());
        useHotkey("b", () => this.markNoise());
        useHotkey("l", () => this.copyLink());
        useHotkey("o", () => this.openSourceRecord());
    }

    get emailId() {
        return this._cible;
    }

    /** Ce qui, changé dans la fiche, change le ruban. */
    _signatureDe(record) {
        const d = (record && record.data) || {};
        const id = (v) => (v && typeof v === "object" ? v.id : v) || false;
        return JSON.stringify([d.status, d.is_handled, d.snoozed_until,
                               id(d.partner_id), d.res_model, d.res_id]);
    }

    get canAct() {
        return Boolean(this.state.preview && this.state.preview.can_act);
    }

    async _load(id = this.emailId) {
        // Seule la DERNIÈRE lecture écrit l'état (fiche changée pendant le vol).
        const jeton = (this._seq = (this._seq || 0) + 1);
        if (!id) {
            this.state.preview = null;
            return;
        }
        let data = null;
        try {
            data = await this.orm.call("bf.email", "form_ribbon_data", [], { email_id: id });
        } catch {
            // Une fiche qu'on lit sans pouvoir y agir : pas de ruban, sans
            // bruit. La fiche elle-même dit déjà pourquoi (bandeau rouge).
            data = null;
        }
        if (jeton === this._seq && id === this._cible) {
            this.state.preview = data;
        }
    }

    async _loadGenAvailability() {
        const [gen, chat] = await Promise.all([
            this.orm.call("bf.email", "inbox_gen_available", []).catch(() => false),
            this.orm.call("bf.email", "inbox_gen_chat_available", []).catch(() => false),
        ]);
        this.state.genAvailable = !!gen;
        this.state.genChatAvailable = !!chat;
    }

    /** Relit le ruban ET la fiche : un geste change l'état, le dossier, le fil. */
    async _reload() {
        await Promise.all([this._load(), this.props.record.load()]);
    }

    async _dispatch(action, { notify, errorPrefix } = {}) {
        if (!this.canAct || this.state.acting) return null;
        this.state.acting = true;
        try {
            // Une modification en cours de la fiche part d'abord, comme le
            // faisaient les boutons d'en-tête d'Odoo.
            // `save()` rend faux sur un champ invalide, sans lever : rien ne
            // part alors, et la saisie reste à l'écran.
            if (!(await this.props.record.save())) return null;
            const result = await this.orm.call(
                "bf.email", "inbox_run_action", [],
                { action, email_ids: [this.emailId] });
            if (notify) {
                this.notification.add(notify, { type: "success" });
            }
            if (result) {
                await this.action.doAction(result, { onClose: () => this._reload() });
            } else {
                await this._reload();
            }
            return result;
        } catch (err) {
            this.notification.add((errorPrefix || _t("Failed: ")) + ERREUR(err),
                                  { type: "danger" });
            return null;
        } finally {
            this.state.acting = false;
        }
    }

    // ------------------------------------------------------------------
    // Les gestes que le gabarit partagé appelle
    // ------------------------------------------------------------------
    async runAction(action) {
        return this._dispatch(action);
    }

    async markHandled() {
        if (!this.state.preview || this.state.preview.is_handled) return;
        await this._dispatch("handle", {
            notify: _t("Email handled."),
            errorPrefix: _t("\"Handled\" failed: "),
        });
    }

    async markUnhandled() {
        await this._dispatch("unhandle", {
            notify: _t("Moved back to the inbox."),
            errorPrefix: _t("\"Back to inbox\" failed: "),
        });
    }

    async dismissAwaiting() {
        await this._dispatch("no_followup", {
            notify: _t("No follow-up for this thread."),
            errorPrefix: _t("\"No follow-up\" failed: "),
        });
    }

    async markNoise() {
        const p = this.state.preview;
        if (!p || p.is_noise || p.direction !== "in") return;
        await this._dispatch("noise", {
            notify: _t("Filed as noise."),
            errorPrefix: _t("\"Noise\" failed: "),
        });
    }

    async unmarkNoise() {
        await this._dispatch("unnoise", { notify: _t("Removed from the noise list.") });
    }

    async toggleMute() {
        const p = this.state.preview;
        if (!p) return;
        await this._dispatch(p.is_muted ? "unmute" : "mute");
    }

    async reportSpam() {
        if (!this.canAct || this.state.acting) return;
        this.state.acting = true;
        try {
            // Une saisie en cours part d'abord : le rechargement à la fermeture
            // l'écraserait sinon.
            if (!(await this.props.record.save())) return;
            const action = await this.orm.call(
                "bf.email", "inbox_run_action", [],
                { action: "spam", email_ids: [this.emailId] });
            if (!action) return;
            // `acting` tient jusqu'à la fenêtre OUVERTE : une touche répétée
            // en ouvrait deux.
            await this.action.doAction(action, {
                onClose: (infos) => {
                    if (infos && infos.message) {
                        this.notification.add(infos.message, { type: "success" });
                    }
                    this._reload();
                },
            });
        } catch (err) {
            this.notification.add(_t("Failed: ") + ERREUR(err), { type: "danger" });
        } finally {
            this.state.acting = false;
        }
    }

    async toggleFlag(id, ev) {
        if (ev) ev.stopPropagation();
        const p = this.state.preview;
        if (!p || !this.canAct) return;
        const avant = !!p.is_flagged;
        p.is_flagged = !avant;
        try {
            await this.orm.call("bf.email", "inbox_run_action", [], {
                action: avant ? "unflag" : "flag", email_ids: [this.emailId],
            });
        } catch (err) {
            p.is_flagged = avant;
            this.notification.add(_t("Failed: ") + ERREUR(err), { type: "danger" });
        }
    }

    flagTitle(m) {
        return m && m.is_flagged
            ? _t("Starred: click to remove the star")
            : _t("Not starred: click to add a star");
    }

    async quickReroute(targetModel) {
        if (!this.canAct || this.state.acting) return;
        const context = { default_bf_email_ids: [[6, 0, [this.emailId]]] };
        if (targetModel) {
            context.default_target_model_hint = targetModel;
        }
        // Un double clic ouvrait deux fenêtres de routage.
        this.state.acting = true;
        try {
            if (!(await this.props.record.save())) return;
            await this.action.doAction({
                type: "ir.actions.act_window",
                name: _t("Import into a chatter"),
                res_model: "bf.email.reroute",
                view_mode: "form",
                views: [[false, "form"]],
                target: "new",
                context,
            }, { onClose: () => this._reload() });
        } finally {
            this.state.acting = false;
        }
    }

    async createRecord(action) {
        await this._dispatch(action);
    }

    get canCreate() {
        const p = this.state.preview || {};
        return {
            lead: Boolean(p.has_crm),
            ticket: Boolean(p.has_helpdesk),
            expense: Boolean(p.has_expense),
        };
    }

    get isRouted() {
        return Boolean(this.state.preview && this.state.preview.res_model);
    }

    get rerouteLabel() {
        return this.isRouted ? _t("Re-route…") : _t("Route…");
    }

    get rerouteTitle() {
        if (!this.isRouted) {
            return _t("File this email in a task, a ticket, a contact… (shortcut Y)");
        }
        const current = this.state.preview && this.state.preview.record_name;
        return current
            ? _t("Move this email out of \"%s\" to another folder (shortcut Y)", current)
            : _t("Move this email to another folder (shortcut Y)");
    }

    get muteTitle() {
        return this.state.preview && this.state.preview.is_muted
            ? _t("Send the thread back to the inbox (shortcut M)")
            : _t("Mute the thread (shortcut M)");
    }

    openSourceRecord() {
        const p = this.state.preview;
        if (!p || !p.res_model || !p.res_id) {
            this.notification.add(_t("This email is not filed on any record."),
                                  { type: "warning" });
            return;
        }
        this.action.doAction({
            type: "ir.actions.act_window",
            res_model: p.res_model,
            res_id: p.res_id,
            views: [[false, "form"]],
            target: "current",
        });
    }

    emailLink(id) {
        return `${window.location.origin}/odoo/action-bf_email_management.action_bf_email_inbox_owl?email_id=${id}`;
    }

    async copyLink() {
        if (!this.emailId || !this.canAct) return;
        const lien = this.emailLink(this.emailId);
        try {
            await navigator.clipboard.writeText(lien);
            this.notification.add(_t("Email link copied."), { type: "success" });
        } catch {
            this.notification.add(lien, { title: _t("Email link"), type: "info", sticky: true });
        }
    }

    // ------------------------------------------------------------------
    // Gen
    // ------------------------------------------------------------------
    async askGen(kind) {
        if (this.state.genLoading) return;
        const id = this.emailId;
        this.state.genLoading = true;
        this.state.genText = null;
        this.state.genKind = kind;
        try {
            const res = await this.orm.call(
                "bf.email", "inbox_gen", [], { kind, email_id: id });
            // La fiche a changé de courriel pendant que Gen lisait : la
            // réponse ne vaut pas pour celui qu'on voit.
            if (id !== this.emailId) return;
            this.state.genText = res.text;
        } catch (err) {
            if (id !== this.emailId) return;
            this.notification.add(_t("Gen: ") + ERREUR(err), { type: "danger" });
            this.state.genKind = null;
        } finally {
            if (id === this.emailId) {
                this.state.genLoading = false;
            }
        }
    }

    closeGen() {
        this.state.genText = null;
        this.state.genKind = null;
    }

    async sendToGen() {
        if (this.state.genSending) return;
        this.state.genSending = true;
        try {
            const res = await rpc("/claude-chat/send-to-gen", {
                model: "bf.email", res_ids: [this.emailId],
            });
            if (res.error) {
                const raisons = {
                    disabled: _t("Gen is turned off on this instance."),
                    unavailable: _t("Gen is not responding right now. Nothing was sent."),
                };
                this.notification.add(
                    raisons[res.error] || _t("Gen could not receive these emails."),
                    { type: "danger" });
                return;
            }
            const r = (res.results || [])[0] || {};
            if (r.error) {
                this.notification.add(
                    _t("%s refused: not found or too many requests in one minute.", 1),
                    { type: "warning" });
                return;
            }
            const fermer = this.notification.add(
                r.existing ? _t("Already with Gen: %s", r.name) : _t("Sent to Gen: %s", r.name),
                {
                    type: "success",
                    autocloseDelay: 10000,
                    buttons: r.session_id ? [{
                        name: _t("Go to record"),
                        primary: true,
                        onClick: () => {
                            fermer();
                            this.action.doAction({
                                type: "ir.actions.client",
                                tag: "claude_chat",
                                params: { gen_session: r.session_id },
                            });
                        },
                    }] : [],
                });
        } catch (err) {
            this.notification.add(_t("Gen: ") + ERREUR(err), { type: "danger" });
        } finally {
            this.state.genSending = false;
        }
    }


    // ------------------------------------------------------------------
    // En-tête compact, comme l'aperçu
    // ------------------------------------------------------------------
    formatDate(iso) {
        return formatRelativeDate(iso, this.state.settings);
    }

    attachmentUrl(att) {
        return `/web/content/${att.id}?download=true`;
    }

    toggleAttachments() {
        this.state.attachmentsOpen = !this.state.attachmentsOpen;
    }

    openPartner() {
        const p = this.state.preview;
        if (!p || !p.partner_id) return;
        this.action.doAction({
            type: "ir.actions.act_window",
            res_model: "res.partner",
            res_id: p.partner_id,
            views: [[false, "form"]],
            target: "current",
        });
    }

    // ------------------------------------------------------------------
    // Repli du ruban : la MÊME préférence que la boîte
    // ------------------------------------------------------------------
    get ribbonCollapsed() {
        return !!this.state.settings.ribbonCollapsed;
    }

    get ribbonClass() {
        return this.ribbonCollapsed
            ? "d-flex gap-1 align-items-center o_bf_email_ribbon o_bf_email_ribbon_compact"
            : "d-flex flex-wrap gap-1 o_bf_email_ribbon";
    }

    get ribbonToggleTitle() {
        return this.ribbonCollapsed
            ? _t("Expand the action ribbon")
            : _t("Collapse the action ribbon into icons");
    }

    toggleRibbon() {
        const next = { ...loadSettings(), ribbonCollapsed: !this.ribbonCollapsed };
        this.state.settings = next;
        persistSettings(next);
    }

    get statusLabel() {
        const p = this.state.preview;
        if (!p) return "";
        // Libellés propres à la pastille : « Read », « Replied »… existent déjà
        // au catalogue, au singulier ET au pluriel (dossiers), donc ambigus.
        if (p.is_snoozed) return _t("Email snoozed");
        if (p.is_handled) return _t("Email handled");
        return {
            new: _t("Email new"),
            read: _t("Email read"),
            replied: _t("Email replied"),
        }[p.status] || "";
    }
}

registry.category("view_widgets").add("bf_email_ribbon", {
    component: BfEmailFormRibbon,
});
