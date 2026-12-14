/** @odoo-module **/
import { Component, useState, onWillStart, onWillDestroy } from "@odoo/owl";
import { browser } from "@web/core/browser/browser";
import { Dropdown } from "@web/core/dropdown/dropdown";
import { DropdownItem } from "@web/core/dropdown/dropdown_item";
import { registry } from "@web/core/registry";
import { useService } from "@web/core/utils/hooks";
import { user } from "@web/core/user";
import { _t } from "@web/core/l10n/translation";
import { DEFAULT_PCT, SmsPanel } from "@bf_sms_archive/systray/sms_panel";

// Préférence de mode retenue dans ce navigateur, PAR USAGER (poste
// partagé), au-dessus du défaut de la base. Mêmes deux modes, mêmes mots que le
// bouton Courriels (bf_email_systray).
function modeKey() {
    return `bf_sms_systray_mode:${user.userId}`;
}
const MODES = ["panneau", "page"];
const MESSENGER_TAG = "sms_archive_messenger";

class SmsSystray extends Component {
    static template = "bf_sms_archive.Systray";
    static components = { Dropdown, DropdownItem };

    setup() {
        this.orm = useService("orm");
        this.action = useService("action");
        this.busService = useService("bus_service");
        this.overlay = useService("overlay");
        this.ui = useService("ui");
        this.state = useState({
            total: 0,
            visible: false,
            // Défaut de la base, remplacé par la préférence de la personne si
            // elle en a posé une.
            mode: "panneau",
            widthPct: DEFAULT_PCT,
            heightPct: DEFAULT_PCT,
            open: false,
        });
        this._busCb = () => this.refresh();
        this._removePanel = null;

        // Rien n'est attendu ici. Le client web n'affiche rien tant que
        // tous ses composants n'ont pas fini leur onWillStart ; le droit puis le
        // compte des non-lus, en chaîne, retardaient tout l'écran. Le mode retenu
        // par ce navigateur s'applique tout de suite ; celui de la base arrive
        // avec les réglages, et le mode retenu garde le dernier mot.
        onWillStart(() => {
            const saved = this._storedMode();
            if (saved) {
                this.state.mode = saved;
            }
            this._start();
        });

        // onWillDestroy et non onWillUnmount : il passe aussi pour un composant
        // détruit avant d'avoir été monté, qui sinon resterait abonné au bus.
        onWillDestroy(() => {
            this._gone = true;
            this.busService.unsubscribe("sms.archive/new", this._busCb);
            this.busService.unsubscribe("sms.archive/read", this._busCb);
            this.closePanel();
        });
    }

    async _start() {
        const visible = await user.hasGroup("bf_sms_archive.group_sms_user");
        if (this._gone) {
            return;
        }
        this.state.visible = visible;
        if (!visible) {
            return;
        }
        // Abonnement au canal partenaire assuré par le bus core ; on écoute juste le type.
        this.busService.subscribe("sms.archive/new", this._busCb);
        // …et le ping « lu » pour décrémenter le badge dès qu'on lit un message.
        this.busService.subscribe("sms.archive/read", this._busCb);
        await Promise.all([this.refresh(), this._loadConfig()]);
    }

    async refresh() {
        try {
            const res = await this.orm.call("sms.archive.thread", "get_unread_summary", []);
            this.state.total = res.total || 0;
        } catch {
            // pas de droit / modèle indisponible : reste discret
        }
    }

    _storedMode() {
        try {
            const raw = browser.localStorage.getItem(modeKey());
            return MODES.includes(raw) ? raw : null;
        } catch {
            return null;
        }
    }

    // Un seul aller-retour, jamais attendu au montage. S'il échoue (serveur plus
    // vieux que ce fichier, droits inattendus), le bouton garde ses défauts.
    async _loadConfig() {
        try {
            const cfg = await this.orm.call("sms.archive.thread", "systray_config", []);
            if (cfg && !this._gone) {
                this.state.mode = MODES.includes(cfg.mode) ? cfg.mode : "panneau";
                this.state.widthPct = cfg.width_pct || DEFAULT_PCT;
                this.state.heightPct = cfg.height_pct || DEFAULT_PCT;
            }
        } catch {
            // réglages inaccessibles : le bouton marche quand même
        }
        const saved = this._storedMode();
        if (saved) {
            this.state.mode = saved;
        }
    }

    get isPanelMode() {
        return this.state.mode === "panneau";
    }

    get buttonTitle() {
        return this.isPanelMode
            ? _t("SMS messaging: opens a panel")
            : _t("SMS messaging: opens full page");
    }

    /** La page Messagerie est-elle déjà à l'écran ? */
    get _messengerIsCurrent() {
        return this.action.currentController?.action?.tag === MESSENGER_TAG;
    }

    // ----------------------------------------------------------------
    // Ouvertures
    // ----------------------------------------------------------------

    onOpen() {
        if (this.isPanelMode) {
            this.togglePanel();
        } else {
            this.openFullPage();
        }
    }

    openFullPage() {
        this.closePanel();
        this.action.doAction("bf_sms_archive.sms_messenger_client_action");
    }

    togglePanel() {
        if (this._removePanel) {
            this.closePanel();
            return;
        }
        this.openPanel();
    }

    openPanel() {
        // Sur un téléphone, un panneau à 40 % n'a pas de sens : pleine page,
        // comme avant. (La PWA SMS a sa propre entrée, elle n'est pas touchée.)
        if (this.ui.isSmall) {
            this.openFullPage();
            return;
        }
        // La messagerie est déjà la page courante : un panneau par-dessus
        // monterait une seconde messagerie, donc un second abonnement au bus,
        // deux bips et deux avis de bureau par texto reçu.
        if (this._messengerIsCurrent) {
            return;
        }
        this.closePanel();
        this._removePanel = this.overlay.add(
            SmsPanel,
            {
                close: () => this.closePanel(),
                defaultWidthPct: this.state.widthPct,
                defaultHeightPct: this.state.heightPct,
            },
            // Sous la séquence des dialogues (50), qui doivent s'ouvrir
            // par-dessus : la messagerie en ouvre elle-même.
            {
                sequence: 40,
                onRemove: () => {
                    this._removePanel = null;
                    this.state.open = false;
                },
            }
        );
        this.state.open = true;
    }

    closePanel() {
        this._removePanel?.();
    }

    // ----------------------------------------------------------------
    // Préférence de mode, par personne
    // ----------------------------------------------------------------

    setMode(mode) {
        if (!MODES.includes(mode)) {
            return;
        }
        // Passer en pleine page alors qu'un panneau est ouvert laisserait le
        // panneau derrière, sans plus rien pour le refermer au clic.
        if (mode !== "panneau") {
            this.closePanel();
        }
        this.state.mode = mode;
        try {
            browser.localStorage.setItem(modeKey(), mode);
        } catch {
            // sans stockage, le choix ne vaut que pour cette session
        }
    }
}

export const systrayItem = { Component: SmsSystray };
registry.category("systray").add("bf_sms_archive.Systray", systrayItem, { sequence: 25 });
