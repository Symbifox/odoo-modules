/** @odoo-module **/
/*
 * Le service tient UNE balise audio pour toute la page. Elle n'est rattachée à
 * aucun composant : le client web d'Odoo change d'écran sans recharger la
 * page, et le son continue pendant qu'on navigue. Seul un rechargement (F5)
 * l'arrête ; la file et la position, elles, sont reprises (voir file_ecoute.js).
 */
import { rpc } from "@web/core/network/rpc";
import { _t } from "@web/core/l10n/translation";
import { registry } from "@web/core/registry";
import { user } from "@web/core/user";
import { session } from "@web/session";
import { creerLecteur } from "./file_ecoute";
import { accueillirPartage, TEMOIN_PARTAGE } from "./partage";

export const lecteurService = {
    dependencies: ["notification"],
    start(env, { notification }) {
        // La source n'est posée qu'au moment de jouer : rien ne se télécharge
        // avant qu'on demande à écouter.
        const audio = new Audio();
        const cle = `bf_media_player:${session.db || ""}:${user.userId}`;
        let canal = null;
        try {
            canal = new BroadcastChannel(cle);
        } catch {
            // Navigateur sans BroadcastChannel : chaque onglet reste seul.
        }
        let stockage = null;
        try {
            stockage = window.sessionStorage;
            // L'onglet garde son stockage d'une session à l'autre : la file d'un
            // usager déconnecté ne reste pas lisible par le suivant.
            for (let i = stockage.length - 1; i >= 0; i--) {
                const nom = stockage.key(i);
                if (nom && nom.startsWith("bf_media_player:") && nom !== cle) {
                    stockage.removeItem(nom);
                }
            }
        } catch {
            // Stockage refusé (navigation privée stricte) : file sans reprise.
        }
        const lecteur = creerLecteur({
            audio,
            stockage,
            cle,
            canal,
            mediaSession: navigator.mediaSession || null,
            resoudre: (references) => rpc("/bf_media_player/resoudre", { references }),
            garder: (ref, position, duree, fini) =>
                rpc("/bf_media_player/position", { ref, position, duree, fini }, { silent: true }),
        });
        window.addEventListener("pagehide", () => lecteur.enregistrer());
        accueillirPartage(lecteur, {
            cookies: document.cookie,
            effacer: () => {
                document.cookie = `${TEMOIN_PARTAGE}=; Max-Age=0; path=/; SameSite=Lax`;
            },
            notifier: (message, options) => notification.add(message, options),
        }).catch(() => {
            notification.add(_t("This shared track is not available to you."), { type: "warning" });
        });
        return lecteur;
    },
};

registry.category("services").add("bf_media_player", lecteurService);
