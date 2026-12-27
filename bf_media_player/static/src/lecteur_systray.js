/** @odoo-module **/
import { Component, useState } from "@odoo/owl";
import { Dropdown } from "@web/core/dropdown/dropdown";
import { useDropdownState } from "@web/core/dropdown/dropdown_hooks";
import { registry } from "@web/core/registry";
import { useService } from "@web/core/utils/hooks";
import { _t } from "@web/core/l10n/translation";
import { browser } from "@web/core/browser/browser";
import { lienDePartage } from "./file_ecoute";

export function duree(secondes) {
    if (!Number.isFinite(secondes) || secondes < 0) {
        return "0:00";
    }
    const s = Math.floor(secondes);
    const h = Math.floor(s / 3600);
    const m = Math.floor((s % 3600) / 60);
    const ss = String(s % 60).padStart(2, "0");
    return h ? `${h}:${String(m).padStart(2, "0")}:${ss}` : `${m}:${ss}`;
}

/**
 * Le bouton n'apparaît qu'une fois la file non vide : pas d'icône de plus
 * dans la barre pour qui n'écoute rien. bf_systray_prefs, s'il est installé,
 * permet aussi de le masquer.
 */
export class LecteurSystray extends Component {
    static template = "bf_media_player.LecteurSystray";
    static components = { Dropdown };
    static props = {};

    setup() {
        this.lecteur = useService("bf_media_player");
        this.notification = useService("notification");
        this.orm = useService("orm");
        this.action = useService("action");
        // Pilotable : une action qui change d'écran (un pont) referme la file.
        this.menu = useDropdownState();
        this.etat = useState(this.lecteur.etat);
        this.duree = duree;
    }

    get piste() {
        return this.etat.pistes[this.etat.index] || null;
    }

    get titreBouton() {
        const piste = this.piste;
        if (!piste) {
            return _t("Media player");
        }
        return this.etat.enLecture
            ? _t("Playing: %s", piste.titre)
            : _t("Paused: %s", piste.titre);
    }

    get libelleBasculer() {
        return this.etat.enLecture ? _t("Pause") : _t("Play");
    }

    /**
     * Copier le lien de partage d'une piste. Le lien ne donne aucun droit :
     * chacun l'ouvre sous les siens, et ce qui lui est fermé ne joue pas.
     */
    async partager(piste) {
        const lien = lienDePartage(piste.ref);
        if (!lien) {
            return;
        }
        try {
            await browser.navigator.clipboard.writeText(lien);
            this.notification.add(
                _t("Link copied. Only people who can open this track will be able to listen to it."),
                { type: "success" });
        } catch {
            // Presse-papiers refusé (page non sécurisée, permission) : le lien, à copier à la main.
            this.notification.add(lien, { title: _t("Link to share"), sticky: true });
        }
    }

    get aDesReferences() {
        return this.etat.pistes.some((p) => p.ref);
    }

    /** Une liste neuve, à soi, faite de la file : le serveur ne garde que ce qu'on peut écouter. */
    async enregistrerListe() {
        const refs = this.etat.pistes.filter((p) => p.ref).map((p) => p.ref);
        const bilan = await this.orm.call("bf.media.playlist", "creer_depuis_file", [refs]);
        this.menu.close();
        if (bilan.refusees) {
            this.notification.add(
                _t("%(ajoutees)s track(s) saved; %(refusees)s could not be (not available to you, or a duplicate).",
                    { ajoutees: bilan.ajoutees, refusees: bilan.refusees }), { type: "warning" });
        }
        return this.action.doAction({
            type: "ir.actions.act_window",
            res_model: "bf.media.playlist",
            res_id: bilan.id,
            views: [[false, "form"]],
            target: "current",
        });
    }

    ouvrirListes() {
        this.menu.close();
        return this.action.doAction("bf_media_player.action_bf_media_playlist");
    }

    onChercher(ev) {
        this.lecteur.chercher(Number(ev.target.value));
    }

    onVolume(ev) {
        this.lecteur.reglerVolume(Number(ev.target.value));
    }
}

registry.category("systray").add("bf_media_player", { Component: LecteurSystray }, { sequence: 35 });
