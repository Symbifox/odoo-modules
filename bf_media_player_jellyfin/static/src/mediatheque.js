/** @odoo-module **/
/*
 * La médiathèque : chercher dans le Jellyfin de l'organisation et verser dans
 * la file du lecteur. Les adresses viennent signées du serveur : le client ne
 * les fabrique jamais.
 */
import { Component, onWillStart, useState } from "@odoo/owl";
import { _t } from "@web/core/l10n/translation";
import { registry } from "@web/core/registry";
import { rpc } from "@web/core/network/rpc";
import { useService } from "@web/core/utils/hooks";
import { PREFIXES } from "@bf_media_player/file_ecoute";
import { duree } from "@bf_media_player/lecteur_systray";

export const PREFIXE_JELLYFIN = "/bf_media_player/jellyfin/";
if (!PREFIXES.includes(PREFIXE_JELLYFIN)) {
    PREFIXES.push(PREFIXE_JELLYFIN);
}

/** Verse des pistes dans la file : la première joue, les autres suivent. */
export function verser(lecteur, pistes, { lancer = true } = {}) {
    let premiere = lancer;
    let versees = 0;
    for (const piste of pistes) {
        if (lecteur.ajouter({ titre: piste.titre, url: piste.url, ref: piste.ref }, { lancer: premiere })) {
            versees += 1;
            premiere = false;
        }
    }
    return versees;
}

/** Une copie mélangée (Fisher-Yates) : chaque ordre a la même chance. */
export function melange(liste, hasard = Math.random) {
    const copie = [...liste];
    for (let i = copie.length - 1; i > 0; i--) {
        const j = Math.floor(hasard() * (i + 1));
        [copie[i], copie[j]] = [copie[j], copie[i]];
    }
    return copie;
}

export class Mediatheque extends Component {
    static template = "bf_media_player_jellyfin.Mediatheque";
    static props = ["*"];

    setup() {
        this.lecteur = useService("bf_media_player");
        this.notification = useService("notification");
        this.duree = duree;
        this.state = useState({
            charge: true,
            serveurs: [],
            serveurId: false,
            terme: "",
            cherche: "",
            albums: [],
            pistes: [],
            album: null,
            artiste: null,
            encore: false,
        });
        this.requete = 0;
        onWillStart(() => this.charger());
    }

    async charger({ album = null, artiste = null, plus = false } = {}) {
        const numero = ++this.requete;
        this.state.charge = true;
        const fiche = album || artiste;
        try {
            const resultat = await rpc("/bf_media_player/jellyfin/chercher", {
                serveur_id: this.state.serveurId || null,
                terme: fiche ? "" : plus ? this.state.cherche : this.state.terme,
                album: album ? { id: album.id, signature: album.signature } : null,
                artiste: artiste ? { id: artiste.id, signature: artiste.signature } : null,
                debut: plus ? this.state.albums.length : 0,
            });
            // Une réponse plus ancienne que la dernière demande ne remplace rien.
            if (numero !== this.requete) {
                return;
            }
            if (plus) {
                const connus = new Set(this.state.albums.map((a) => a.id));
                this.state.albums.push(...resultat.albums.filter((a) => !connus.has(a.id)));
                this.state.encore = resultat.encore;
                return;
            }
            Object.assign(this.state, {
                serveurs: resultat.serveurs,
                serveurId: resultat.serveur_id,
                albums: resultat.albums,
                pistes: resultat.pistes,
                album,
                artiste,
                encore: resultat.encore,
                cherche: fiche ? "" : this.state.terme,
            });
        } finally {
            if (numero === this.requete) {
                this.state.charge = false;
            }
        }
    }

    onChercher(ev) {
        ev.preventDefault();
        return this.charger();
    }

    choisirServeur(ev) {
        this.state.serveurId = parseInt(ev.target.value, 10) || false;
        this.state.terme = "";
        return this.charger();
    }

    ouvrirAlbum(album) {
        return this.charger({ album });
    }

    ouvrirArtiste(artiste) {
        return this.charger({ artiste });
    }

    plusDAlbums() {
        return this.charger({ plus: true });
    }

    async melangerBibliotheque() {
        const resultat = await rpc("/bf_media_player/jellyfin/chercher", {
            serveur_id: this.state.serveurId || null,
            melanger: true,
        });
        const n = verser(this.lecteur, resultat.pistes);
        if (!n) {
            this.notification.add(_t("No track to play in this library."), { type: "warning" });
        }
    }

    retour() {
        return this.charger();
    }

    jouer(piste) {
        verser(this.lecteur, [piste]);
    }

    ajouter(piste) {
        if (verser(this.lecteur, [piste], { lancer: false })) {
            this.notification.add(_t("Added to the queue: %s", piste.nom), { type: "info" });
        }
    }

    jouerTout() {
        verser(this.lecteur, this.state.pistes);
    }

    jouerMelange() {
        verser(this.lecteur, melange(this.state.pistes));
    }

    ajouterTout() {
        const n = verser(this.lecteur, this.state.pistes, { lancer: false });
        if (n) {
            this.notification.add(_t("%s track(s) added to the queue", n), { type: "info" });
        }
    }

    get titre() {
        if (this.state.album) {
            return this.state.album.nom;
        }
        if (this.state.artiste) {
            return this.state.artiste.nom;
        }
        return this.state.cherche ? _t("Results for “%s”", this.state.cherche) : _t("Recently added");
    }
}

registry.category("actions").add("bf_media_player_jellyfin.mediatheque", Mediatheque);
