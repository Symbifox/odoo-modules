/** @odoo-module **/
/*
 * Listes d'écoute et radio d'équipe, côté client.
 *
 * Deux actions client, lancées par les boutons du formulaire d'une liste :
 * - « Écouter » : le serveur rend les pistes de la liste RÉSOLUES pour qui écoute
 *   (les autres sont sautées, sans titre) ; elles vont au bout de la file, la
 *   première jouée.
 * - « Ajouter ma file » / « la piste en cours » / « Proposer » : les RÉFÉRENCES
 *   de la file partent au serveur, qui les revérifie pour qui les ajoute.
 */
import { _t } from "@web/core/l10n/translation";
import { registry } from "@web/core/registry";

const RECHARGER = { type: "ir.actions.client", tag: "soft_reload" };

/** Verser des pistes résolues au bout de la file ; la première ajoutée joue. Rend le nombre ajouté. */
export function verserPistes(lecteur, pistes) {
    let ajoutees = 0;
    for (const piste of Array.isArray(pistes) ? pistes : []) {
        if (piste && lecteur.ajouter(piste, { lancer: !ajoutees })) {
            ajoutees++;
        }
    }
    return ajoutees;
}

/** Les références à envoyer : toute la file, ou la piste en cours seulement. */
export function referencesDeLaFile(etat, quoi) {
    const pistes = quoi === "courante" ? [etat.pistes[etat.index]] : etat.pistes;
    return pistes.filter((p) => p && p.ref).map((p) => p.ref);
}

export async function ecouterListe(env, action) {
    const { orm, notification } = env.services;
    const lecteur = env.services.bf_media_player;
    const id = action.params && action.params.playlist_id;
    const { pistes, sautees } = await orm.call("bf.media.playlist", "pistes_pour_moi", [[id]]);
    const ajoutees = verserPistes(lecteur, pistes);
    if (!ajoutees) {
        notification.add(_t("No track of this list is available to you."), { type: "warning" });
    } else if (sautees) {
        notification.add(_t("%(ajoutees)s track(s) added to your queue; %(sautees)s not available to you.",
            { ajoutees, sautees }), { type: "info" });
    }
}

export async function ajouterALaListe(env, action) {
    const { orm, notification } = env.services;
    const lecteur = env.services.bf_media_player;
    const { playlist_id: id, quoi } = action.params || {};
    const refs = referencesDeLaFile(lecteur.etat, quoi);
    if (!refs.length) {
        notification.add(quoi === "courante"
            ? _t("Play a track first: the current track is the one added.")
            : _t("Your queue has no track that can be added to a list."), { type: "warning" });
        return;
    }
    const { ajoutees, refusees } = await orm.call("bf.media.playlist", "ajouter_references", [[id], refs]);
    if (ajoutees) {
        notification.add(refusees
            ? _t("%(ajoutees)s track(s) added; %(refusees)s skipped (already there, over the limit, or not available to you).",
                { ajoutees, refusees })
            : _t("%s track(s) added.", ajoutees), { type: "success" });
    } else {
        notification.add(_t("Nothing added: already there, over the limit, or not available to you."),
            { type: "warning" });
    }
    return RECHARGER;
}

/** Écouter des références (les épisodes d'un balado) : résolues pour qui écoute, la première jouée. */
export async function ecouterReferences(env, action) {
    const lecteur = env.services.bf_media_player;
    const references = (action.params && action.params.references) || [];
    if (!references.length) {
        env.services.notification.add(_t("Nothing left to listen to: you finished every episode."), { type: "info" });
        return;
    }
    const { ajoutees } = await lecteur.ecouterReferences(references);
    if (!ajoutees) {
        env.services.notification.add(_t("This is not available to you."), { type: "warning" });
    }
}

registry.category("actions").add("bf_media_player_ecouter_liste", ecouterListe);
registry.category("actions").add("bf_media_player_ecouter_references", ecouterReferences);
registry.category("actions").add("bf_media_player_ajouter_a_liste", ajouterALaListe);
