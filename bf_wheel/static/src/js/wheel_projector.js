/** @odoo-module **/

import { Component, onMounted, onWillStart, onWillUnmount, useState } from "@odoo/owl";
import { registry } from "@web/core/registry";
import { useService } from "@web/core/utils/hooks";
import { _t } from "@web/core/l10n/translation";

const RAYON = 100;          // unités du dessin, pas des pixels
const RAYON_TEXTE = 0.63;   // où l'étiquette se pose sur le rayon
const TOURS = 6;            // tours complets avant de s'arrêter
export const DUREE = 4500;  // durée de la rotation, en millisecondes
// Le rythme auquel l'écran relit les présents pendant que la salle scanne.
export const CADENCE_PRESENCE = 3000;

const ENCRE_FONCEE = "#2d3031";
const ENCRE_CLAIRE = "#ffffff";

/** Luminance relative d'une couleur, selon la formule de la WCAG. */
function luminance(hex) {
    const canaux = [1, 3, 5].map((i) => {
        const v = parseInt(hex.slice(i, i + 2), 16) / 255;
        return v <= 0.04045 ? v / 12.92 : Math.pow((v + 0.055) / 1.055, 2.4);
    });
    return 0.2126 * canaux[0] + 0.7152 * canaux[1] + 0.0722 * canaux[2];
}

/**
 * L'encre d'une étiquette, en dernier recours.
 *
 * Le serveur envoie l'encre avec chaque candidat, et c'est la sienne qui vaut.
 * Ce repli n'existe que pour qu'une étiquette ne reste JAMAIS sans encre : un
 * `fill` vide retombe au noir, illisible sur une part foncée.
 */
export function encre(couleur) {
    if (!couleur || !/^#[0-9a-f]{6}$/i.test(couleur)) {
        return ENCRE_CLAIRE;
    }
    const l = luminance(couleur);
    const contrasteClair = 1.05 / (l + 0.05);
    const contrasteFonce = (l + 0.05) / (luminance(ENCRE_FONCEE) + 0.05);
    return contrasteClair >= contrasteFonce ? ENCRE_CLAIRE : ENCRE_FONCEE;
}

// La place d'une étiquette le long du rayon, en unités du dessin : du moyeu
// (rayon 12) au bord (100), centrée à RAYON_TEXTE, moins une marge de chaque côté.
const PLACE_ETIQUETTE = 70;
// La largeur moyenne d'un caractère, en fraction du corps (Lexend, gras).
const CHASSE = 0.6;
const CORPS_MIN = 3;

/**
 * Le corps et le texte d'une étiquette, pour qu'elle tienne dans sa part.
 *
 * 🔴 Un prénom et un nom (« Léonie Bérubé-Sanchez ») débordaient de la roue au
 * corps 7 : coupés au bord, et le début mangé côté gauche. Mesuré au navigateur,
 * invisible aux essais Python. Le corps descend jusqu'à ce que le mot
 * tienne ; sous le corps minimal, le texte s'abrège d'une ellipse.
 */
export function etiquette(label, corpsMax) {
    const texte = String(label || "");
    const corps = Math.min(corpsMax, PLACE_ETIQUETTE / (Math.max(texte.length, 1) * CHASSE));
    if (corps >= CORPS_MIN) {
        return { corps: Math.round(corps * 100) / 100, texte };
    }
    const garde = Math.max(1, Math.floor(PLACE_ETIQUETTE / (CORPS_MIN * CHASSE)) - 1);
    return { corps: CORPS_MIN, texte: texte.slice(0, garde).trimEnd() + "…" };
}

/** Un point du cercle, l'angle comptant depuis midi, dans le sens des aiguilles. */
function point(angle, rayon) {
    const rad = ((angle - 90) * Math.PI) / 180;
    return [rayon * Math.cos(rad), rayon * Math.sin(rad)];
}

/**
 * Les parts de la roue, chacune proportionnelle à son poids.
 *
 * Un seul candidat ne se dessine pas en « part » : un arc de 360 degrés a le
 * même point de départ et d'arrivée, et le chemin SVG se referme sur rien. Ce
 * cas-là rend un disque plein.
 */
export function parts(candidats) {
    const total = candidats.reduce((somme, c) => somme + (c.weight || 1), 0) || 1;
    let debut = 0;
    return candidats.map((candidat, index) => {
        const angle = (360 * (candidat.weight || 1)) / total;
        const fin = debut + angle;
        const milieu = debut + angle / 2;
        const [x1, y1] = point(debut, RAYON);
        const [x2, y2] = point(fin, RAYON);
        const grand = angle > 180 ? 1 : 0;
        const chemin = candidats.length === 1
            ? `M 0 ${-RAYON} A ${RAYON} ${RAYON} 0 1 1 0 ${RAYON} A ${RAYON} ${RAYON} 0 1 1 0 ${-RAYON} Z`
            : `M 0 0 L ${x1.toFixed(3)} ${y1.toFixed(3)} `
              + `A ${RAYON} ${RAYON} 0 ${grand} 1 ${x2.toFixed(3)} ${y2.toFixed(3)} Z`;
        debut = fin;
        const ecrit = etiquette(candidat.label, angle >= 24 ? 7 : 5);
        return {
            index,
            label: candidat.label,
            texte: ecrit.texte,
            corps: ecrit.corps,
            weight: candidat.weight || 1,
            color: candidat.color || "#29abe2",
            textColor: candidat.text_color || encre(candidat.color),
            chemin,
            milieu,
            part: angle,
            // Une étiquette posée le long du rayon se lit du centre vers le bord.
            // La rotation du texte s'ajoute à celle de la part : à droite de l'axe
            // il faut -90, à gauche +90, sinon le mot sort à l'envers. (Mesuré :
            // les quatre étiquettes se lisaient tête en bas avec la règle inverse.)
            sensTexte: milieu > 180 ? 90 : -90,
        };
    });
}

export class WheelProjector extends Component {
    static template = "bf_wheel.Projector";
    static props = ["*"];

    setup() {
        this.orm = useService("orm");
        this.action = useService("action");
        this.notification = useService("notification");
        this.wheelId = this._wheelIdFromAction();
        this.state = useState({
            name: "",
            candidates: [],
            canSpin: false,
            claimEnabled: false,
            removeDrawn: false,
            angle: 0,
            spinning: false,
            winner: null,     // { label, index, spinId }
            claimName: "",
            claimContact: "",
            claimDone: false,
            error: "",
            presence: false,  // { open, url, count, lines } quand la roue tire parmi les présents
        });
        onWillStart(() => this.charger());
        onMounted(() => {
            this.minuterie = setInterval(() => this.rafraichirPresence(), CADENCE_PRESENCE);
        });
        onWillUnmount(() => clearInterval(this.minuterie));
    }

    /**
     * Relit les présents pendant que la salle scanne.
     *
     * 🔴 Jamais pendant un tour ni sous le résultat : la roue qu'on regarde
     * tourner est celle que le serveur a renvoyée avec le tirage, et la
     * redessiner sous l'aiguille ferait mentir le résultat.
     */
    async rafraichirPresence() {
        if (!this.state.presence || this.state.spinning || this.state.winner || this.enLecture) {
            return;
        }
        this.enLecture = true;
        try {
            await this.charger(true);
        } catch {
            // Une relecture manquée n'est pas une panne : la suivante part dans
            // trois secondes. Sans ce filet, une erreur du serveur ouvrait une boîte
            // d'erreur toutes les trois secondes sur l'écran projeté.
        } finally {
            this.enLecture = false;
        }
    }

    get qrSrc() {
        const url = this.state.presence && this.state.presence.url;
        return url
            ? `/report/barcode?barcode_type=QR&width=600&height=600&value=${encodeURIComponent(url)}`
            : "";
    }

    _wheelIdFromAction() {
        const action = this.props.action || {};
        const params = action.params || {};
        return params.wheel_id || (action.context && action.context.active_id) || false;
    }

    get parts() {
        return parts(this.state.candidates);
    }

    get rayonTexte() {
        return -RAYON * RAYON_TEXTE;
    }

    async charger(silencieux = false) {
        if (!this.wheelId) {
            this.state.error = _t("Aucune roue à projeter.");
            return;
        }
        const orm = silencieux ? this.orm.silent : this.orm;
        const data = await orm.call("bf.wheel", "get_display_data", [[this.wheelId]]);
        this.state.name = data.name;
        this.state.canSpin = data.can_spin;
        this.state.claimEnabled = data.claim_enabled;
        this.state.removeDrawn = data.remove_drawn;
        // Un tour a pu partir pendant la lecture : la liste du tirage l'emporte.
        if (!this.state.spinning && !this.state.winner) {
            this.state.candidates = data.candidates;
        }
        this.state.presence = data.presence || false;
    }

    /**
     * Fait tourner. Le serveur tire ; l'écran ne fait que rejoindre son résultat.
     *
     * La liste renvoyée par le tirage REMPLACE celle affichée : entre l'ouverture
     * de l'écran et le bouton, un candidat a pu arriver ou partir, et la roue qu'on
     * regarde doit être celle d'où le résultat est sorti.
     */
    async spin() {
        if (this.state.spinning) {
            return;
        }
        this.state.spinning = true;
        this.state.winner = null;
        this.state.claimDone = false;
        this.state.claimName = "";
        this.state.claimContact = "";
        let resultat;
        try {
            resultat = await this.orm.call("bf.wheel", "action_spin", [[this.wheelId]]);
        } catch (erreur) {
            this.state.spinning = false;
            throw erreur;
        }
        this.state.candidates = resultat.candidates;
        const gagnante = this.parts[resultat.winner_index];
        // La part gagnante doit venir sous l'aiguille, en haut. On ajoute des tours
        // complets à l'angle courant pour que la roue reparte toujours vers l'avant.
        const cible = 360 - gagnante.milieu;
        const base = this.state.angle - (this.state.angle % 360);
        this.state.angle = base + 360 * TOURS + cible;
        setTimeout(() => {
            this.state.spinning = false;
            this.state.winner = {
                label: resultat.winner_label,
                index: resultat.winner_index,
                spinId: resultat.spin_id,
                claimEnabled: resultat.claim_enabled,
            };
        }, DUREE);
    }

    get dureeStyle() {
        return `transition-duration: ${this.state.spinning ? DUREE : 0}ms`;
    }

    async noterPersonne() {
        const nom = (this.state.claimName || "").trim();
        if (!nom) {
            this.notification.add(_t("Il faut au moins un nom."), { type: "warning" });
            return;
        }
        await this.orm.call("bf.wheel.spin", "action_claim", [
            [this.state.winner.spinId], nom, this.state.claimContact || "",
        ]);
        this.state.claimDone = true;
        this.notification.add(_t("Noté au registre."), { type: "success" });
    }

    async fermer() {
        // Le résultat se retire AVANT la relecture : sous un résultat, la relecture
        // garde la liste du tirage, et la roue resterait celle d'avant.
        this.state.winner = null;
        await this.charger();
        this.state.angle = this.state.angle % 360;
    }

    ouvrirRoue() {
        this.action.doAction({
            type: "ir.actions.act_window",
            res_model: "bf.wheel",
            res_id: this.wheelId,
            views: [[false, "form"]],
        });
    }
}

registry.category("actions").add("bf_wheel.projector", WheelProjector);
