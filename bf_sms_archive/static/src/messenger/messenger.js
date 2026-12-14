/** @odoo-module **/
import { Component, useState, useRef, onWillStart, onWillUnmount, onPatched } from "@odoo/owl";
import { registry } from "@web/core/registry";
import { useService } from "@web/core/utils/hooks";
import { Dropdown } from "@web/core/dropdown/dropdown";
import { DropdownItem } from "@web/core/dropdown/dropdown_item";
import { _t } from "@web/core/l10n/translation";
import { user } from "@web/core/user";

const MODEL = "sms.archive.thread";
const PAGE = 50;
const MAX_MEDIA = 3;

// Alphabet GSM 7 bits (miroir de sms.archive.message côté serveur) : sert au
// compteur du composeur. Hors de ces tables → UCS-2 (enveloppe de 70 car.).
const GSM7_BASIC = new Set(
    "@£$¥èéùìòÇ\nØø\rÅåΔ_ΦΓΛΩΠΨΣΘΞ\x1bÆæßÉ !\"#¤%&'()*+,-./" +
    "0123456789:;<=>?¡" +
    "ABCDEFGHIJKLMNOPQRSTUVWXYZÄÖÑÜ§¿" +
    "abcdefghijklmnopqrstuvwxyzäöñüà"
);
const GSM7_EXT = new Set("^{}\\[~]|€");
const SMS_GSM7_LEN = 160;
const SMS_UCS2_LEN = 70;

// Exporté pour le panneau du systray (static/src/systray/sms_panel.js),
// qui le monte tel quel avec `inPanel`. Pas de `static props` : l'action
// cliente lui passe celles du gestionnaire d'actions, qu'il faudrait toutes
// déclarer.
export class SmsMessenger extends Component {
    static template = "bf_sms_archive.Messenger";
    static components = { Dropdown, DropdownItem };

    setup() {
        this.orm = useService("orm");
        this.notification = useService("notification");
        this.action = useService("action");
        this.busService = useService("bus_service");

        this.messagesRef = useRef("messages");
        this.fileInputRef = useRef("fileInput");

        this.state = useState({
            threads: [],
            lines: [],
            activeThreadId: null,
            activeThread: null,
            conversation: [],
            hasMore: false,
            loadingThreads: false,
            loadingConv: false,
            sending: false,
            search: "",
            archived: false,
            composeBody: "",
            selectedLineId: null,
            attachments: [],
            newConvMode: false,
            newConvPhone: "",
            newConvResults: [],
            newConvPartnerId: false,
            // multi-select (bulk archive)
            selectMode: false,
            selectedIds: [],
            // poster sur une tâche : sélection de messages + sélecteur de tâche
            msgSelectMode: false,
            selectedMsgIds: [],
            taskPickerOpen: false,
            taskTargets: [],
            taskSearch: "",
            taskGroups: [],
            taskPosting: false,
            // Suivi automatique : une LISTE de tâches depuis la 5.13.0. Un fil
            // peut nourrir plusieurs dossiers à la fois.
            autoTaskIds: [],
            autoTaskNames: [],
            // Rattachement d'une bulle : le message dont le sélecteur est ouvert,
            // et les fiches proposées (toute fiche à chatter, pas que les tâches).
            bubbleLinkFor: null,
            bubbleSearch: "",
            bubbleGroups: [],
            bubbleBusy: false,
            // link unknown number to an Odoo contact
            linkMode: false,
            linkSearch: "",
            linkResults: [],
            // filter by line + in-conversation search
            lineFilter: false,
            convSearch: "",
            convSearchMode: false,
            // sound on inbound
            soundOn: localStorage.getItem("bf_sms_sound") !== "0",
            // UI density: simple (default, decluttered) vs advanced (legacy full toolbars)
            advanced: localStorage.getItem("bf_sms_ui_advanced") === "1",
            // Web Push (notifications mobiles, navigateur fermé)
            pushSupported: "serviceWorker" in navigator && "PushManager" in window,
            pushReady: false,
        });

        this.tz = false;  // user timezone (resolved server-side via bf_timezone)
        this._audioCtx = null;
        this._busCb = (payload) => this._onBusMessage(payload);
        // Read-state pings (no beep): just refresh the thread list / badges.
        this._readCb = () => { if (!this.state.archived) { this.loadThreads(); } };
        // Set when a freshly opened/sent conversation must snap to the bottom
        // once the DOM has actually been patched (handled in onPatched).
        this._scrollPending = false;

        onWillStart(async () => {
            this._purgeUnscopedDrafts();
            const cfg = await this.orm.call(MODEL, "get_messenger_config", []);
            this.tz = cfg.tz || false;
            this._vapidKey = cfg.vapid_public_key || "";
            await Promise.all([this.loadLines(), this.loadThreads()]);
            // Le client est déjà abonné au canal de son partenaire (bus core) ; on
            // se contente d'écouter le type de notification.
            this.busService.subscribe("sms.archive/new", this._busCb);
            this.busService.subscribe("sms.archive/read", this._readCb);
            this._requestNotifyPermission();
            // Web Push : réveille le téléphone navigateur fermé (indépendant du
            // bus). Non bloquant — n'empêche jamais l'ouverture de la messagerie.
            this._setupPush();
        });

        onWillUnmount(() => {
            this.busService.unsubscribe("sms.archive/new", this._busCb);
            this.busService.unsubscribe("sms.archive/read", this._readCb);
            // Le panneau monte et démonte la messagerie à chaque
            // ouverture ; un contexte audio non fermé s'ajouterait à chaque fois.
            this._audioCtx?.close?.().catch?.(() => {});
            this._audioCtx = null;
        });

        // Scroll the open conversation to the latest message AFTER the DOM has
        // been patched with it — a microtask fires too early (old layout).
        onPatched(() => {
            if (this._scrollPending) {
                this._scrollPending = false;
                this._scrollToBottom();
            }
        });
    }

    // ── Data loading ───────────────────────────────────────────

    async loadLines() {
        this.state.lines = await this.orm.call(MODEL, "get_lines", []);
        if (!this.state.selectedLineId && this.state.lines.length) {
            const def = this.state.lines.find((l) => l.is_default) || this.state.lines[0];
            this.state.selectedLineId = def.id;
        }
    }

    async loadThreads() {
        this.state.loadingThreads = true;
        try {
            this.state.threads = await this.orm.call(MODEL, "get_messenger_threads", [], {
                archived: this.state.archived,
                search: this.state.search || false,
                line_id: this.state.lineFilter || false,
            });
        } finally {
            this.state.loadingThreads = false;
        }
    }

    onThreadClick(t) {
        if (this.state.selectMode) {
            this.toggleSelected(t.id);
        } else {
            this.openThread(t.id);
        }
    }

    async openThread(threadId) {
        // Save the in-progress draft of the thread we're leaving.
        this._saveDraft(this.state.activeThreadId, this.state.composeBody);
        this.state.activeThreadId = threadId;
        this.state.newConvMode = false;
        this.state.linkMode = false;
        this.state.convSearch = "";
        this.state.convSearchMode = false;
        this.state.msgSelectMode = false;
        this.state.selectedMsgIds = [];
        this.state.taskPickerOpen = false;
        this.closeBubbleLink();
        this.state.loadingConv = true;
        try {
            const res = await this.orm.call(MODEL, "get_conversation", [threadId], {
                limit: PAGE,
            });
            this.state.activeThread = res.thread;
            this.state.conversation = res.messages;
            this.state.hasMore = res.has_more;
            this.state.composeBody = this._loadDraft(threadId);
            // The thread was just marked read server-side → reflect locally.
            const t = this.state.threads.find((x) => x.id === threadId);
            if (t) {
                t.unread_count = 0;
            }
            this._scrollPending = true;
        } finally {
            this.state.loadingConv = false;
        }
        // Non bloquant : sert au libellé du bouton « → Tâche » et à l'état du suivi.
        this._loadTaskTargets();
    }

    async _loadTaskTargets() {
        try {
            const res = await this.orm.call(MODEL, "messenger_task_targets", [
                this.state.activeThreadId,
            ]);
            this.state.taskTargets = res.tasks || [];
            this.state.autoTaskIds = res.auto_task_ids || [];
            this.state.autoTaskNames = res.auto_task_names || [];
        } catch {
            this.state.taskTargets = [];
            this.state.autoTaskIds = [];
            this.state.autoTaskNames = [];
        }
    }

    async loadMore() {
        if (!this.state.conversation.length) {
            return;
        }
        const beforeId = this.state.conversation[0].id;
        const res = await this.orm.call(MODEL, "get_conversation", [this.state.activeThreadId], {
            before_id: beforeId,
            limit: PAGE,
        });
        this.state.conversation = [...res.messages, ...this.state.conversation];
        this.state.hasMore = res.has_more;
    }

    // ── Search / filters ───────────────────────────────────────

    async onSearchInput(ev) {
        this.state.search = ev.target.value;
        await this.loadThreads();
    }

    async toggleArchived() {
        this.state.archived = !this.state.archived;
        this.state.activeThreadId = null;
        this.state.activeThread = null;
        this.state.conversation = [];
        await this.loadThreads();
    }

    async archiveActive() {
        if (!this.state.activeThreadId) {
            return;
        }
        await this.orm.call(MODEL, "messenger_set_archived", [
            this.state.activeThreadId,
            !this.state.archived,
        ]);
        this.notification.add(
            this.state.archived ? _t("Conversation unarchived") : _t("Conversation archived"),
            { type: "success" }
        );
        this.state.activeThreadId = null;
        this.state.activeThread = null;
        this.state.conversation = [];
        await this.loadThreads();
    }

    // ── Multi-select (bulk archive) ────────────────────────────

    toggleSelectMode() {
        this.state.selectMode = !this.state.selectMode;
        this.state.selectedIds = [];
    }

    toggleUiMode() {
        this.state.advanced = !this.state.advanced;
        localStorage.setItem("bf_sms_ui_advanced", this.state.advanced ? "1" : "0");
    }

    toggleSelected(id) {
        const i = this.state.selectedIds.indexOf(id);
        if (i === -1) {
            this.state.selectedIds.push(id);
        } else {
            this.state.selectedIds.splice(i, 1);
        }
    }

    isSelected(id) {
        return this.state.selectedIds.includes(id);
    }

    async bulkArchive() {
        if (!this.state.selectedIds.length) {
            return;
        }
        await this.orm.call(MODEL, "messenger_bulk_archive", [
            this.state.selectedIds,
            !this.state.archived,
        ]);
        const n = this.state.selectedIds.length;
        this.notification.add(
            this.state.archived
                ? _t("%s conversation(s) unarchived", n)
                : _t("%s conversation(s) archived", n),
            { type: "success" }
        );
        this.state.selectMode = false;
        this.state.selectedIds = [];
        await this.loadThreads();
    }

    // ── Poster sur une tâche ───────────────────────────────────
    // Le sorcier existe depuis toujours, mais son seul point d'entrée était le menu
    // Actions de la vue liste des messages : il fallait quitter la Messagerie, ouvrir le
    // fil en vue liste, cocher, puis passer par le menu. Tout ce bloc sert à faire le même
    // geste sans sortir de la conversation.

    toggleMsgSelectMode() {
        this.state.msgSelectMode = !this.state.msgSelectMode;
        this.state.selectedMsgIds = [];
    }

    toggleMsgSelected(id) {
        const i = this.state.selectedMsgIds.indexOf(id);
        if (i === -1) {
            this.state.selectedMsgIds.push(id);
        } else {
            this.state.selectedMsgIds.splice(i, 1);
        }
    }

    isMsgSelected(id) {
        return this.state.selectedMsgIds.includes(id);
    }

    /** Surlignage : uniquement pendant la sélection, pour ne pas marquer le fil au repos. */
    isMsgHighlighted(id) {
        return this.state.msgSelectMode && this.isMsgSelected(id);
    }

    rowClass(msg) {
        const side = msg.direction === "out" ? "o_sms_out" : "o_sms_in";
        return this.state.msgSelectMode ? `${side} o_selectable` : side;
    }

    onBubbleClick(msg) {
        if (this.state.msgSelectMode) {
            this.toggleMsgSelected(msg.id);
        }
    }

    get selectedMsgCount() {
        return this.state.selectedMsgIds.length;
    }

    /** Ids à poster : la sélection si elle existe, sinon toute la conversation chargée. */
    get postScopeIds() {
        if (this.state.selectedMsgIds.length) {
            return this.state.selectedMsgIds.slice();
        }
        return this.state.conversation.map((m) => m.id);
    }

    _rpcError(e) {
        // La charge d'erreur d'un RPC Owl est dans e.data.message, pas e.message.
        return (e && e.data && e.data.message) || (e && e.message) || _t("Unexpected error");
    }

    async openTaskPicker() {
        if (!this.state.activeThreadId) {
            return;
        }
        try {
            const res = await this.orm.call(MODEL, "messenger_task_targets", [
                this.state.activeThreadId,
            ]);
            this.state.taskTargets = res.tasks || [];
            this.state.autoTaskIds = res.auto_task_ids || [];
            this.state.autoTaskNames = res.auto_task_names || [];
            // Une seule tâche déjà rattachée : c'est de très loin le cas courant, on poste
            // sans rien demander. Le sélecteur ne sert qu'aux cas ambigus.
            if (this.state.taskTargets.length === 1) {
                await this.postToTask(this.state.taskTargets[0].id);
                return;
            }
            this.state.taskSearch = "";
            this.state.taskGroups = [];
            this.state.taskPickerOpen = true;
            if (!this.state.taskTargets.length) {
                await this._searchTasks("");
            }
        } catch (e) {
            this.notification.add(this._rpcError(e), { type: "danger" });
        }
    }

    closeTaskPicker() {
        this.state.taskPickerOpen = false;
    }

    async onTaskSearchInput(ev) {
        this.state.taskSearch = ev.target.value;
        await this._searchTasks(this.state.taskSearch);
    }

    /** Le sélecteur cherche désormais TOUTE fiche à chatter, pas seulement les
     *  tâches : le sorcier le fait depuis la 5.8.0, et les deux chemins qui ne
     *  visaient pas le même ensemble était la première source de « pourquoi je
     *  ne trouve pas mon ticket ici ». Sous deux caractères on retombe sur les
     *  tâches récentes, que `messenger_search_targets` ne renvoie pas. */
    async _searchTasks(term) {
        const query = (term || "").trim();
        try {
            if (query.length < 2) {
                const tasks = await this.orm.call(MODEL, "messenger_search_tasks", [query]);
                this.state.taskGroups = tasks.length
                    ? [{
                          model: "project.task",
                          model_label: _t("Recent tasks"),
                          icon: "fa fa-tasks",
                          results: tasks.map((t) => ({
                              id: t.id, name: t.name, detail: t.project_name || "",
                          })),
                      }]
                    : [];
                return;
            }
            this.state.taskGroups = await this.orm.call(
                MODEL, "messenger_search_targets", [query]
            );
        } catch (e) {
            this.state.taskGroups = [];
            this.notification.add(this._rpcError(e), { type: "danger" });
        }
    }

    async postToTask(taskId) {
        return this.postToTarget("project.task", taskId);
    }

    /** Poste la sélection courante (ou tout le fil) sur n'importe quelle fiche
     *  à chatter, et rafraîchit les badges des bulles concernées. */
    async postToTarget(resModel, resId) {
        if (!this.state.activeThreadId || this.state.taskPosting) {
            return;
        }
        this.state.taskPosting = true;
        try {
            const res = await this.orm.call(
                MODEL,
                "messenger_post_to_target",
                [this.state.activeThreadId, resModel, resId],
                { message_ids: this.postScopeIds }
            );
            this._applyLinks(res.links);
            this.notification.add(
                _t('%(count)s message(s) posted to "%(name)s"', {
                    count: res.count,
                    name: res.name,
                }),
                { type: "success" }
            );
            this.state.taskPickerOpen = false;
            this.state.msgSelectMode = false;
            this.state.selectedMsgIds = [];
            // Rattacher à une tâche l'ajoute aux tâches du fil : le libellé du
            // bouton « → Tâche » deviendrait faux sans ce rechargement.
            if (resModel === "project.task") {
                this._loadTaskTargets();
            }
        } catch (e) {
            this.notification.add(this._rpcError(e), { type: "danger" });
        } finally {
            this.state.taskPosting = false;
        }
    }

    /** Recopie dans les bulles chargées les rattachements renvoyés par le serveur.
     *  Recharger la conversation entière ferait sauter le défilement. */
    _applyLinks(linkMap) {
        if (!linkMap) {
            return;
        }
        for (const msg of this.state.conversation) {
            if (Object.prototype.hasOwnProperty.call(linkMap, msg.id)) {
                msg.links = linkMap[msg.id];
            }
        }
    }

    // ── Rattachement depuis une bulle ──────────────────────────

    openBubbleLink(msg) {
        this.state.bubbleLinkFor = msg.id;
        this.state.bubbleSearch = "";
        this._showBubbleDefaults();
    }

    /** Les fiches déjà rattachées au fil sont le premier réflexe : les
     *  proposer d'emblée évite de retaper un nom qu'on vient de choisir.
     *  Ne touche pas à la saisie : la vider ici effaçait chaque première
     *  lettre tapée, et le champ ne gardait jamais rien. */
    _showBubbleDefaults() {
        this.state.bubbleGroups = this.state.taskTargets.length
            ? [{
                  model: "project.task",
                  model_label: _t("Tasks of this conversation"),
                  icon: "fa fa-tasks",
                  results: this.state.taskTargets.map((t) => ({
                      id: t.id,
                      name: t.name,
                      detail: t.project_name || "",
                  })),
              }]
            : [];
    }

    closeBubbleLink() {
        this.state.bubbleLinkFor = null;
        this.state.bubbleSearch = "";
        this.state.bubbleGroups = [];
    }

    async onBubbleSearchInput(ev) {
        this.state.bubbleSearch = ev.target.value;
        const term = this.state.bubbleSearch.trim();
        if (term.length < 2) {
            this._showBubbleDefaults();
            return;
        }
        try {
            const groups = await this.orm.call(
                MODEL, "messenger_search_targets", [term]
            );
            // Une réponse lente ne remplace pas celle d'une saisie plus récente.
            if (this.state.bubbleSearch.trim() === term) {
                this.state.bubbleGroups = groups;
            }
        } catch (e) {
            this.state.bubbleGroups = [];
            this.notification.add(this._rpcError(e), { type: "danger" });
        }
    }

    /** Rattache UN message, celui de la bulle, sans toucher à la sélection. */
    async linkBubbleTo(resModel, resId) {
        const messageId = this.state.bubbleLinkFor;
        if (!messageId || this.state.bubbleBusy) {
            return;
        }
        this.state.bubbleBusy = true;
        try {
            const res = await this.orm.call(
                MODEL,
                "messenger_post_to_target",
                [this.state.activeThreadId, resModel, resId],
                { message_ids: [messageId] }
            );
            this._applyLinks(res.links);
            this.notification.add(_t('Message linked to "%s"', res.name), {
                type: "success",
            });
            this.closeBubbleLink();
            if (resModel === "project.task") {
                this._loadTaskTargets();
            }
        } catch (e) {
            this.notification.add(this._rpcError(e), { type: "danger" });
        } finally {
            this.state.bubbleBusy = false;
        }
    }

    async unlinkBubble(msg, link) {
        if (this.state.bubbleBusy) {
            return;
        }
        this.state.bubbleBusy = true;
        try {
            const res = await this.orm.call(
                MODEL,
                "messenger_unlink_message",
                [this.state.activeThreadId, msg.id, link.link_id]
            );
            msg.links = res.links || [];
            this.notification.add(
                res.note_removed
                    ? _t("Link removed, along with its chatter note.")
                    : _t("Link removed. The note stays in the chatter."),
                { type: "success" }
            );
        } catch (e) {
            this.notification.add(this._rpcError(e), { type: "danger" });
        } finally {
            this.state.bubbleBusy = false;
        }
    }

    /** Sorcier complet : aperçu, choix libre de la fiche, suivi automatique.
     *  Le sélecteur rapide ci-dessus ne connaît que les tâches ; le sorcier,
     *  lui, atteint n'importe quelle fiche dotée d'un chatter. */
    openTaskWizard() {
        const ids = this.postScopeIds;
        if (!ids.length) {
            return;
        }
        this.state.taskPickerOpen = false;
        this.action.doAction({
            type: "ir.actions.act_window",
            name: _t("Post to a record"),
            res_model: "sms.archive.post.to.task.wizard",
            view_mode: "form",
            views: [[false, "form"]],
            target: "new",
            context: { default_message_ids: [[6, 0, ids]] },
        });
    }

    isFollowed(taskId) {
        return this.state.autoTaskIds.includes(taskId);
    }

    /** Branche ou débranche UNE tâche du suivi. Sans argument : coupe tout,
     *  ce qui garde « arrêter de suivre » à un clic quand plusieurs dossiers
     *  sont branchés. */
    async toggleAutoTask(taskId) {
        if (!this.state.activeThreadId) {
            return;
        }
        try {
            let target = taskId;
            if (target === undefined) {
                target = this.state.autoTaskIds.length
                    ? false
                    : (this.state.taskTargets[0] && this.state.taskTargets[0].id);
                if (!target) {
                    this.notification.add(
                        _t("Link the conversation to a task first."),
                        { type: "warning" }
                    );
                    return;
                }
            }
            const before = this.state.autoTaskIds.slice();
            const res = await this.orm.call(MODEL, "messenger_set_auto_task", [
                this.state.activeThreadId,
                target,
            ]);
            this.state.autoTaskIds = res.auto_task_ids || [];
            this.state.autoTaskNames = res.auto_task_names || [];
            const added = this.state.autoTaskIds.filter((id) => !before.includes(id));
            this.notification.add(
                this.state.autoTaskIds.length === 0
                    ? _t("Automatic follow-up turned off")
                    : added.length
                    ? _t(
                          'The next messages will also go to "%s"',
                          this.state.autoTaskNames[
                              this.state.autoTaskIds.indexOf(added[0])
                          ]
                      )
                    : _t("Follow-up kept on %s task(s)", this.state.autoTaskIds.length),
                { type: "success" }
            );
        } catch (e) {
            this.notification.add(this._rpcError(e), { type: "danger" });
        }
    }

    // ── Libellés du gabarit ────────────────────────────────────
    // Les ternaires et concaténations d'un gabarit OWL ne passent pas par le
    // catalogue : chaque libellé calculé vit ici, derrière _t().

    /** Langue de l'usager au format du navigateur (fr_CA → fr-CA) pour les dates. */
    get locale() {
        return (user.lang || "en_US").replace("_", "-");
    }

    get soundToggleTitle() {
        return this.state.soundOn ? _t("Mute sound") : _t("Turn sound on");
    }

    get soundStateLabel() {
        return this.state.soundOn ? _t("Sound: on") : _t("Sound: off");
    }

    get archivedToggleLabel() {
        return this.state.archived ? _t("Show active") : _t("Show archived threads");
    }

    get archiveActionLabel() {
        return this.state.archived ? _t("Unarchive") : _t("Archive");
    }

    get pinLabel() {
        return this.state.activeThread && this.state.activeThread.is_pinned
            ? _t("Unpin")
            : _t("Pin");
    }

    /** En-tête du sélecteur de tâche. Un seul msgid : « Post » seul, coupé du
     *  compteur par le gabarit, croisait le « Post » d'autres modules. */
    get postCountLabel() {
        return _t("Post %s message(s) to…", this.selectedMsgCount || this.state.conversation.length);
    }

    get msgSelectLabel() {
        return this.state.msgSelectMode ? _t("Exit selection") : _t("Select messages");
    }

    get autoTaskMenuLabel() {
        return this.state.autoTaskIds.length
            ? _t("Stop following (%s)", this.autoTaskLabel)
            : _t("Follow in the task");
    }

    get postButtonTitle() {
        return this.state.taskTargets.length === 1
            ? _t('Post to "%s"', this.state.taskTargets[0].name)
            : _t("Post to a task");
    }

    get sendingLineTitle() {
        return _t("Sending number");
    }

    ownerTitle(t) {
        return t.owner_name ? _t("Owner: %s", t.owner_name) : "";
    }

    sharedLineTitle(t) {
        return _t("Shared line, owner: %s", t.owner_name);
    }

    followTitle(taskId) {
        return this.isFollowed(taskId)
            ? _t("Stop relaying the next messages here")
            : _t("Also relay the next messages here");
    }

    originTitle(msg) {
        return msg.line_did ? _t("Number: %s", this.formatPhone(msg.line_did)) : "";
    }

    linkChipTitle(lk) {
        return lk.is_auto ? _t("%s · automatic follow-up", lk.model_label) : lk.model_label;
    }

    get autoTaskLabel() {
        const n = this.state.autoTaskIds.length;
        if (!n) {
            return "";
        }
        return n === 1
            ? this.state.autoTaskNames[0]
            : _t("%s tasks", n);
    }

    // ── Contact linking / opening ──────────────────────────────

    openPartner(partnerId) {
        if (!partnerId) {
            return;
        }
        this.action.doAction({
            type: "ir.actions.act_window",
            res_model: "res.partner",
            res_id: partnerId,
            views: [[false, "form"]],
            target: "current",
        });
    }

    toggleLinkMode() {
        this.state.linkMode = !this.state.linkMode;
        this.state.linkSearch = "";
        this.state.linkResults = [];
    }

    async onLinkSearch(ev) {
        const term = ev.target.value;
        this.state.linkSearch = term;
        if (!term || term.length < 2) {
            this.state.linkResults = [];
            return;
        }
        const res = await this.orm.call("res.partner", "name_search", [], {
            name: term,
            limit: 8,
        });
        this.state.linkResults = res.map((r) => ({ id: r[0], name: r[1] }));
    }

    async linkPartner(partnerId) {
        const updated = await this.orm.call(MODEL, "messenger_link_partner", [
            this.state.activeThreadId,
            partnerId,
        ]);
        this.state.activeThread = updated;
        this.state.linkMode = false;
        this.state.linkResults = [];
        this.state.linkSearch = "";
        // Le rattachement inscrit le numéro dans la fiche : on le dit, une
        // écriture chez le contact ne doit pas se faire en silence.
        if (updated.mobile_added) {
            this.notification.add(
                updated.partner_name
                    ? _t("%(phone)s added to the mobile of %(name)s", {
                          phone: updated.phone,
                          name: updated.partner_name,
                      })
                    : _t("%s added to this contact's mobile", updated.phone),
                { type: "success" }
            );
        }
        await this.loadThreads();
    }

    avatarUrl(t) {
        return t && t.partner_id ? `/web/image/res.partner/${t.partner_id}/avatar_128` : null;
    }

    async createPartner() {
        const updated = await this.orm.call(MODEL, "messenger_create_partner", [
            this.state.activeThreadId,
            this.state.linkSearch || "",
        ]);
        this.state.activeThread = updated;
        this.state.linkMode = false;
        this.state.linkSearch = "";
        this.state.linkResults = [];
        await this.loadThreads();
    }

    // ── Read state / pin ───────────────────────────────────────

    async markAllRead() {
        const summary = await this.orm.call(MODEL, "mark_all_read", []);
        await this.loadThreads();
        this.notification.add(summary.total === 0 ? _t("All read") : _t("Marked as read"), {
            type: "success",
        });
    }

    async markActiveUnread() {
        if (!this.state.activeThreadId) {
            return;
        }
        await this.orm.call(MODEL, "messenger_set_thread_read", [this.state.activeThreadId, false]);
        await this.loadThreads();
        this.notification.add(_t("Conversation marked as unread"), { type: "info" });
    }

    async togglePin() {
        if (!this.state.activeThreadId) {
            return;
        }
        const pinned = await this.orm.call(MODEL, "messenger_toggle_pin", [this.state.activeThreadId]);
        if (this.state.activeThread) {
            this.state.activeThread.is_pinned = pinned;
        }
        await this.loadThreads();
    }

    // ── Line filter + in-conversation search ───────────────────

    async onLineFilterChange(ev) {
        const v = ev.target.value;
        this.state.lineFilter = v ? parseInt(v, 10) : false;
        await this.loadThreads();
    }

    toggleConvSearch() {
        this.state.convSearchMode = !this.state.convSearchMode;
        this.state.convSearch = "";
    }

    onConvSearchInput(ev) {
        this.state.convSearch = ev.target.value;
    }

    get visibleMessages() {
        const q = (this.state.convSearch || "").trim().toLowerCase();
        if (!q) {
            return this.state.conversation;
        }
        return this.state.conversation.filter((m) => (m.body || "").toLowerCase().includes(q));
    }

    // ── Drafts (persisted per thread) ──────────────────────────

    // Le brouillon porte l'usager.
    // Sans lui, sur un poste partagé, la personne suivante lisait le texto non
    // envoyé d'un fil commun (ligne partagée).
    _draftKey(id) {
        return `bf_sms_draft_${user.userId}_${id}`;
    }

    /** Les brouillons d'avant 18.0.5.31.0 (`bf_sms_draft_<fil>`) ne disent pas à
     *  qui ils sont : ils sont retirés plutôt que montrés à n'importe qui. */
    _purgeUnscopedDrafts() {
        try {
            const vieux = [];
            for (let i = 0; i < localStorage.length; i++) {
                const k = localStorage.key(i);
                if (/^bf_sms_draft_\d+$/.test(k || "")) {
                    vieux.push(k);
                }
            }
            vieux.forEach((k) => localStorage.removeItem(k));
        } catch {
            // stockage indisponible : rien à retirer
        }
    }

    _saveDraft(id, text) {
        if (!id) {
            return;
        }
        try {
            if (text) {
                localStorage.setItem(this._draftKey(id), text);
            } else {
                localStorage.removeItem(this._draftKey(id));
            }
        } catch {
            // localStorage indisponible (mode privé) — on ignore
        }
    }

    _loadDraft(id) {
        try {
            return localStorage.getItem(this._draftKey(id)) || "";
        } catch {
            return "";
        }
    }

    _clearDraft(id) {
        this._saveDraft(id, "");
    }

    onComposeInput(ev) {
        // Cette méthode existait en DOUBLE dans la classe, et la seconde
        // (plus bas, qui ne faisait que recopier le texte) écrasait celle-ci. Le
        // brouillon ne se gardait qu'en changeant de fil (openThread) : fermer la
        // page, ou le panneau, perdait ce qu'on tapait. Une seule méthode, qui
        // fait les deux.
        this.state.composeBody = ev.target.value;
        // Pendant qu'un autre fil se charge, `activeThreadId` est déjà le
        // nouveau mais le composeur montre encore le texte de l'ancien : rien
        // n'est gardé, sinon le brouillon de l'un passerait dans l'autre. Le
        // brouillon se range sous le fil AFFICHÉ.
        if (this.state.loadingConv) {
            return;
        }
        this._saveDraft(this.state.activeThread?.id, ev.target.value);
    }

    // ── Sound ──────────────────────────────────────────────────

    toggleSound() {
        this.state.soundOn = !this.state.soundOn;
        try {
            localStorage.setItem("bf_sms_sound", this.state.soundOn ? "1" : "0");
        } catch {
            // ignore
        }
    }

    _beep() {
        if (!this.state.soundOn) {
            return;
        }
        try {
            const Ctx = window.AudioContext || window.webkitAudioContext;
            if (!Ctx) {
                return;
            }
            this._audioCtx = this._audioCtx || new Ctx();
            const ctx = this._audioCtx;
            if (ctx.state === "suspended") {
                ctx.resume();
            }
            const osc = ctx.createOscillator();
            const gain = ctx.createGain();
            osc.type = "sine";
            osc.frequency.value = 880;
            gain.gain.setValueAtTime(0.0001, ctx.currentTime);
            gain.gain.exponentialRampToValueAtTime(0.15, ctx.currentTime + 0.01);
            gain.gain.exponentialRampToValueAtTime(0.0001, ctx.currentTime + 0.25);
            osc.connect(gain);
            gain.connect(ctx.destination);
            osc.start();
            osc.stop(ctx.currentTime + 0.26);
        } catch {
            // audio bloqué (autoplay policy) — silencieux
        }
    }

    // ── Compose / send ─────────────────────────────────────────

    startNewConversation() {
        this.state.newConvMode = true;
        this.state.activeThreadId = null;
        this.state.activeThread = null;
        this.state.conversation = [];
        this.state.newConvPhone = "";
        this.state.newConvResults = [];
        this.state.newConvPartnerId = false;
        this.state.composeBody = "";
        this.state.attachments = [];
    }

    async onNewConvInput(ev) {
        const term = ev.target.value;
        this.state.newConvPhone = term;
        this.state.newConvPartnerId = false;  // typing clears any prior pick
        // Une réponse en retard (frappe plus ancienne) ne doit ni écraser la
        // bonne ni rouvrir la liste après un choix.
        const seq = (this._newConvSeq = (this._newConvSeq || 0) + 1);
        if (!term || term.trim().length < 2) {
            this.state.newConvResults = [];
            return;
        }
        // Fiches Odoo ET carnets personnels de l'usager : id 0
        // = une carte de carnet, rien à rattacher au fil.
        const rows = await this.orm.call(MODEL, "messenger_contact_suggestions", [
            term.trim(),
        ], { limit: 8 });
        if (seq !== this._newConvSeq || !this.state.newConvMode) {
            return;
        }
        this.state.newConvResults = rows
            .map((r, i) => ({
                id: r.id || false,
                key: `${r.id || "c"}-${i}`,
                name: r.name,
                phone: r.mobile || r.phone || "",
            }))
            .filter((r) => r.phone);  // SMS needs a number
    }

    pickNewConvContact(r) {
        this._newConvSeq = (this._newConvSeq || 0) + 1;  // jette les réponses en vol
        this.state.newConvPhone = r.phone;
        this.state.newConvPartnerId = r.id;
        this.state.newConvResults = [];
    }

    onLineChange(ev) {
        this.state.selectedLineId = parseInt(ev.target.value, 10);
    }

    triggerFilePicker() {
        if (this.fileInputRef.el) {
            this.fileInputRef.el.click();
        }
    }

    async onFileChange(ev) {
        const files = Array.from(ev.target.files || []);
        for (const file of files) {
            if (this.state.attachments.length >= MAX_MEDIA) {
                this.notification.add(_t("Maximum %s attachments.", MAX_MEDIA), { type: "warning" });
                break;
            }
            const media = await this._readFile(file);
            this.state.attachments.push(media);
        }
        ev.target.value = "";
    }

    removeAttachment(idx) {
        this.state.attachments.splice(idx, 1);
    }

    get isUnicodeBody() {
        // Un seul caractère hors GSM-7 (œ, ç, ’, …, À/È, emoji) bascule tout
        // le message en UCS-2 → enveloppe de 70 caractères par SMS.
        const body = this.state.composeBody || "";
        for (const c of body) {
            if (!GSM7_BASIC.has(c) && !GSM7_EXT.has(c)) {
                return true;
            }
        }
        return false;
    }

    get segmentCount() {
        const body = this.state.composeBody || "";
        if (!body) {
            return 1;
        }
        if (this.isUnicodeBody) {
            return Math.max(1, Math.ceil([...body].length / SMS_UCS2_LEN));
        }
        let septets = 0;
        for (const c of body) {
            septets += GSM7_EXT.has(c) ? 2 : 1;
        }
        return Math.max(1, Math.ceil(septets / SMS_GSM7_LEN));
    }

    get willSendAsMms() {
        // Miroir de l'escalade serveur : un texte multi-segments part en un
        // seul MMS si la ligne le permet et qu'aucune pièce jointe n'est déjà
        // présente (auquel cas c'est déjà un MMS).
        if (this.state.attachments.length) {
            return false;
        }
        const line = this.state.lines.find(
            (l) => l.id === this.state.selectedLineId
        );
        return this.segmentCount >= 2 && !!(line && line.mms_enabled);
    }

    get canSend() {
        const hasTarget = this.state.activeThread || this.state.newConvPhone.trim();
        const hasContent = this.state.composeBody.trim() || this.state.attachments.length;
        return !this.state.sending && this.state.selectedLineId && hasTarget && hasContent;
    }

    async send() {
        if (!this.canSend) {
            return;
        }
        this.state.sending = true;
        try {
            let threadId = this.state.activeThreadId;
            let dst = this.state.activeThread ? this.state.activeThread.phone : null;
            if (this.state.newConvMode) {
                dst = this.state.newConvPhone.trim();
                threadId = await this.orm.call(MODEL, "start_conversation", [
                    this.state.selectedLineId,
                    dst,
                ]);
                if (this.state.newConvPartnerId) {
                    await this.orm.call(MODEL, "messenger_link_partner", [
                        threadId, this.state.newConvPartnerId,
                    ]);
                }
            }
            const media = this.state.attachments.map((a) => ({
                filename: a.filename,
                content_type: a.content_type,
                data_b64: a.data_b64,
            }));
            await this.orm.call("sms.archive.message", "action_send", [
                this.state.selectedLineId,
                dst,
                this.state.composeBody,
                media.length ? media : false,
            ]);
            this.state.composeBody = "";
            this._clearDraft(threadId);
            this.state.attachments = [];
            this.state.newConvMode = false;
            this.state.newConvResults = [];
            this.state.newConvPartnerId = false;
            await this.loadThreads();
            if (threadId) {
                await this.openThread(threadId);
            }
        } catch (e) {
            // Le motif d'un refus (pièce trop lourde, ligne sans SMS…) est dans e.data.message.
            this.notification.add(_t("Sending failed: %s", this._rpcError(e)), { type: "danger" });
        } finally {
            this.state.sending = false;
        }
    }

    onComposerKeydown(ev) {
        if (ev.key === "Enter" && !ev.shiftKey) {
            ev.preventDefault();
            this.send();
        }
    }

    // ── Real-time ──────────────────────────────────────────────

    async _onBusMessage(payload) {
        // Un message d'une société décochée ne sonne ni ne s'annonce
        // ici ; la liste et le compteur, relus sous les sociétés cochées, l'ignorent.
        const cochees = user.context.allowed_company_ids || [];
        if (payload.company_id && cochees.length && !cochees.includes(payload.company_id)) {
            return;
        }
        if (payload.kind === "new") {
            this._beep();
        }
        // Refresh the left list (unread bump + reorder) unless searching archived.
        if (!this.state.archived) {
            await this.loadThreads();
        }
        if (payload.thread_id === this.state.activeThreadId) {
            // Append to the open conversation.
            await this.openThread(this.state.activeThreadId);
        } else if (payload.kind === "new") {
            this._notifyInbound(payload);
        }
    }

    _notifyInbound(payload) {
        const title = payload.contact || _t("New SMS");
        this.notification.add(payload.preview || _t("New message"), {
            title,
            type: "info",
        });
        if (window.Notification && Notification.permission === "granted") {
            try {
                new Notification(title, { body: payload.preview || "" });
            } catch {
                // ignore (some browsers require a service worker)
            }
        }
    }

    _requestNotifyPermission() {
        if (window.Notification && Notification.permission === "default") {
            Notification.requestPermission().catch(() => {});
        }
    }

    // ── Web Push (notifications mobiles fiables) ───────────────────────
    // Enregistre le service worker, s'abonne au push du navigateur et pousse
    // l'abonnement au serveur. Contrairement à window.Notification (premier plan
    // seulement), le push est délivré onglet fermé → notif OS sur le téléphone.
    async _setupPush({ prompt = false } = {}) {
        try {
            if (!this.state.pushSupported || !this._vapidKey) {
                return;
            }
            // Ne pas harceler : si l'autorisation n'est pas encore accordée, on
            // n'abonne qu'à la demande explicite (bouton « Activer »).
            if (Notification.permission === "denied") {
                return;
            }
            if (Notification.permission === "default") {
                if (!prompt) {
                    return;
                }
                const perm = await Notification.requestPermission();
                if (perm !== "granted") {
                    return;
                }
            }
            const reg = await navigator.serviceWorker.register(
                "/bf_sms_archive/push-sw.js",
                { scope: "/bf_sms_archive/" },
            );
            await navigator.serviceWorker.ready;
            let sub = await reg.pushManager.getSubscription();
            if (!sub) {
                sub = await reg.pushManager.subscribe({
                    userVisibleOnly: true,
                    applicationServerKey: this._urlB64ToUint8(this._vapidKey),
                });
            }
            const raw = sub.toJSON();
            const ok = await this.orm.call(MODEL, "push_subscribe", [], {
                endpoint: raw.endpoint,
                p256dh: raw.keys && raw.keys.p256dh,
                auth: raw.keys && raw.keys.auth,
                ua: (navigator.userAgent || "").slice(0, 120),
            });
            this.state.pushReady = !!ok;
        } catch (e) {
            // Jamais fatal : la SPA reste utilisable sans push.
            console.warn("[bf_sms] configuration Web Push échouée", e);
        }
    }

    // Handler du bouton « Activer les notifications » (déclenche le prompt).
    async enablePush() {
        await this._setupPush({ prompt: true });
        if (this.state.pushReady) {
            this.notification.add(_t("Notifications enabled on this device."), {
                type: "success",
            });
        } else if (window.Notification && Notification.permission === "denied") {
            this.notification.add(
                _t("Notifications blocked by the browser: allow them again in its settings."),
                { type: "warning" },
            );
        }
    }

    // base64url (clé serveur VAPID) → Uint8Array (applicationServerKey).
    _urlB64ToUint8(base64) {
        const padding = "=".repeat((4 - (base64.length % 4)) % 4);
        const b64 = (base64 + padding).replace(/-/g, "+").replace(/_/g, "/");
        const rawData = atob(b64);
        const out = new Uint8Array(rawData.length);
        for (let i = 0; i < rawData.length; i++) {
            out[i] = rawData.charCodeAt(i);
        }
        return out;
    }

    // ── Helpers ────────────────────────────────────────────────

    _readFile(file) {
        return new Promise((resolve, reject) => {
            const reader = new FileReader();
            reader.onload = () => {
                const result = reader.result;
                resolve({
                    filename: file.name,
                    content_type: file.type || "application/octet-stream",
                    data_b64: String(result).split(",")[1] || "",
                    dataUrl: result,
                    is_image: (file.type || "").startsWith("image/"),
                });
            };
            reader.onerror = reject;
            reader.readAsDataURL(file);
        });
    }

    _scrollToBottom() {
        requestAnimationFrame(() => {
            const el = this.messagesRef.el;
            if (el) {
                el.scrollTop = el.scrollHeight;
            }
        });
    }

    initials(name, phone) {
        const src = (name || phone || "?").trim();
        const parts = src.split(/\s+/).filter(Boolean);
        if (parts.length >= 2) {
            return (parts[0][0] + parts[1][0]).toUpperCase();
        }
        return src.slice(0, 2).toUpperCase();
    }

    threadTitle(t) {
        return t.contact_name || t.partner_name || t.phone || "?";
    }

    formatTime(ms) {
        if (!ms) {
            return "";
        }
        return new Date(ms).toLocaleTimeString(this.locale, {
            hour: "2-digit", minute: "2-digit", timeZone: this.tz || undefined,
        });
    }

    formatDay(ms) {
        if (!ms) {
            return "";
        }
        return new Date(ms).toLocaleDateString(this.locale, {
            weekday: "short", day: "numeric", month: "short", timeZone: this.tz || undefined,
        });
    }

    formatRelative(ms) {
        if (!ms) {
            return "";
        }
        const d = new Date(ms);
        const today = new Date();
        if (d.toDateString() === today.toDateString()) {
            return this.formatTime(ms);
        }
        return d.toLocaleDateString(this.locale, {
            day: "numeric", month: "short", timeZone: this.tz || undefined,
        });
    }

    // Date separator: true when this message starts a new calendar day vs the previous.
    showDaySep(idx) {
        if (idx === 0) {
            return true;
        }
        const list = this.visibleMessages;
        const prev = list[idx - 1];
        const cur = list[idx];
        if (!prev || !cur || !prev.date_ms || !cur.date_ms) {
            return false;
        }
        return new Date(prev.date_ms).toDateString() !== new Date(cur.date_ms).toDateString();
    }

    // ── Origine du message (numéro d'envoi) ────────────────────
    //
    // Dès que l'instance compte plus d'un numéro, chaque bulle rappelle
    // discrètement sur quelle ligne l'échange a eu lieu : c'est ce qui évite de
    // répondre depuis le mauvais numéro. Un seul numéro → aucun bruit.

    get multiLine() {
        if (this.state.lines.length > 1) {
            return true;
        }
        const seen = new Set();
        for (const m of this.state.conversation) {
            if (m.line_id) {
                seen.add(m.line_id);
            }
        }
        return seen.size > 1;
    }

    // Un fil partagé peut contenir des messages tenus sur d'autres lignes, que
    // ce lecteur n'a pas le droit de voir. Le dire vaut mieux que de laisser
    // croire à une conversation complète.
    get hiddenHistoryCount() {
        const t = this.state.activeThread;
        return (t && t.hidden_count) || 0;
    }

    msgOrigin(msg) {
        if (!this.multiLine) {
            return "";
        }
        const parts = [];
        if (msg.line_label) {
            parts.push(msg.line_label);
        } else if (msg.line_did) {
            parts.push(this.formatPhone(msg.line_did));
        }
        if (msg.sent_by) {
            parts.push(msg.sent_by);
        }
        return parts.join(" · ");
    }

    // Ligne du dernier message de la conversation ouverte : sert à prévenir
    // quand on s'apprête à répondre depuis un autre numéro que celui employé.
    get lastConvLineId() {
        for (let i = this.state.conversation.length - 1; i >= 0; i--) {
            if (this.state.conversation[i].line_id) {
                return this.state.conversation[i].line_id;
            }
        }
        return false;
    }

    get lineMismatch() {
        const last = this.lastConvLineId;
        if (!last || !this.state.selectedLineId || this.state.newConvMode) {
            return null;
        }
        if (last === this.state.selectedLineId) {
            return null;
        }
        return this.state.lines.find((l) => l.id === last) || null;
    }

    useConversationLine() {
        const line = this.lineMismatch;
        if (line) {
            this.state.selectedLineId = line.id;
        }
    }

    formatPhone(e164) {
        const d = (e164 || "").replace(/\D/g, "");
        const ten = d.length === 11 && d.startsWith("1") ? d.slice(1) : d;
        if (ten.length !== 10) {
            return e164 || "";
        }
        return `${ten.slice(0, 3)} ${ten.slice(3, 6)}-${ten.slice(6)}`;
    }

    deliveryIcon(msg) {
        if (msg.direction !== "out") {
            return "";
        }
        switch (msg.delivery_state) {
            case "sent":
                return "fa-check";
            case "failed":
                return "fa-exclamation-triangle";
            case "queued":
                return "fa-clock-o";
            default:
                return "";
        }
    }
}

registry.category("actions").add("sms_archive_messenger", SmsMessenger);
