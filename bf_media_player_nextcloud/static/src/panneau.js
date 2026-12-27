/** @odoo-module **/
/*
 * Le panneau Nextcloud passe un fichier au lecteur par sa propre adresse
 * d'aperçu (`/bf_nc_browser/preview` ou `root_preview`). Le lecteur n'admet
 * que des préfixes connus : on ajoute ces deux-là, et seulement eux.
 */
import { patch } from "@web/core/utils/patch";
import { useService } from "@web/core/utils/hooks";
import { NcBrowser } from "@bf_nextcloud_browser/js/nc_browser";
import { PREFIXES } from "@bf_media_player/file_ecoute";

export const PREFIXES_NEXTCLOUD = ["/bf_nc_browser/preview", "/bf_nc_browser/root_preview"];
for (const prefixe of PREFIXES_NEXTCLOUD) {
    if (!PREFIXES.includes(prefixe)) {
        PREFIXES.push(prefixe);
    }
}

// Ce que le navigateur sait lire en arrière-plan. La vidéo n'y joue que son son.
// 🔴 Chaque extension doit avoir un type que bf_nextcloud_browser sert EN LIGNE
// (INLINE_TYPES) : servie en téléchargement, elle passe entière, sans plage. Pas
// de .weba : le serveur ne lui connaît aucun type.
export const EXTENSIONS_ECOUTABLES = new Set([
    "mp3", "ogg", "oga", "opus", "flac", "wav", "m4a", "aac", "mp4", "webm",
]);

export function estEcoutable(entree) {
    if (!entree || entree.is_dir || typeof entree.name !== "string") {
        return false;
    }
    const point = entree.name.lastIndexOf(".");
    return point > 0 && EXTENSIONS_ECOUTABLES.has(entree.name.slice(point + 1).toLowerCase());
}

/**
 * La référence d'un fichier du panneau, tirée des MÊMES paramètres que son
 * adresse d'aperçu : sur une fiche (`model`, `res_id`) ou à la racine.
 */
export function referenceNextcloud(params) {
    const chemin = params && params.rel_path;
    if (typeof chemin !== "string" || !chemin) {
        return null;
    }
    if (params.model === undefined && params.res_id === undefined) {
        return { source: "nextcloud", racine: true, chemin };
    }
    const resId = Number(params.res_id);
    if (typeof params.model !== "string" || !Number.isInteger(resId) || resId <= 0) {
        return null;
    }
    return { source: "nextcloud", model: params.model, res_id: resId, chemin };
}

patch(NcBrowser.prototype, {
    setup() {
        super.setup(...arguments);
        this.bfLecteur = useService("bf_media_player");
    },

    bfEstEcoutable(entree) {
        return estEcoutable(entree);
    },

    bfEcouter(entree) {
        this.bfLecteur.ajouter({
            titre: entree.name,
            url: this._fileUrl(entree, "preview"),
            ref: referenceNextcloud(this._fileParams(entree)),
        });
    },
});
