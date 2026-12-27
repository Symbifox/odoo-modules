/** @odoo-module **/
/*
 * Le partage d'une piste : un LIEN interne qui porte sa référence, jamais son
 * adresse. Qui clique passe par /bf_media_player/ecouter, qui pose un témoin de
 * deux minutes et renvoie au client web ; au chargement, le service lit le
 * témoin, l'efface, fait résoudre la référence SOUS LES DROITS de qui a cliqué
 * et met la piste en file. Le navigateur refuse le son sans geste : une
 * notification offre « Écouter ».
 */
import { _t } from "@web/core/l10n/translation";
import { decoderReference } from "./file_ecoute";

export const TEMOIN_PARTAGE = "bf_media_player_ecouter";

/** La valeur du témoin de partage dans `document.cookie`, sinon null. */
export function lireTemoin(cookies) {
    for (const morceau of String(cookies || "").split(";")) {
        const [nom, ...reste] = morceau.trim().split("=");
        if (nom === TEMOIN_PARTAGE) {
            return reste.join("=");
        }
    }
    return null;
}

/**
 * Accueillir une piste partagée, s'il y en a une. Le témoin est effacé AVANT
 * la résolution : un rechargement ne la remet pas en file une seconde fois.
 */
export async function accueillirPartage(lecteur, { cookies, effacer, notifier }) {
    const texte = lireTemoin(cookies);
    if (texte === null) {
        return null;
    }
    effacer();
    const ref = decoderReference(texte);
    const bilan = ref
        ? await lecteur.ecouterReferences([ref], { lancer: false })
        : { ajoutees: 0, refusees: 1, index: -1 };
    if (bilan.ajoutees && bilan.index >= 0) {
        const piste = lecteur.etat.pistes[bilan.index];
        notifier(_t("Shared track added to your queue: %s", piste.titre), {
            type: "info",
            buttons: [{
                name: _t("Listen"),
                primary: true,
                onClick: () => lecteur.jouerPiste(bilan.index),
            }],
        });
    } else {
        notifier(_t("This shared track is not available to you."), { type: "warning" });
    }
    return bilan;
}
