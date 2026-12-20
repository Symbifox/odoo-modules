/** @odoo-module **/
/**
 * Retirer le lien montré une fois de tout ce que l'onglet garde de l'action.
 *
 * Le client web d'Odoo 18 garde deux copies de l'action en cours
 * (`web/static/src/webclient/actions/action_service.js`) :
 * - l'objet lui-même, que le fil d'Ariane réaffiche (`params`) ;
 * - sa copie JSON (`_originalAction`), prise avant l'exécution et écrite dans
 *   `sessionStorage["current_action"]` au montage de l'écran. Elle y restait
 *   jusqu'à l'action suivante, lien complet compris.
 *
 * L'écran appelle ceci dans `setup()`, après avoir lu le lien et avant le
 * montage : la copie rangée ne porte plus le lien. Le reste de l'action
 * (étiquette, transfert, nom) est gardé : le fil d'Ariane et le bouton
 * « Ouvrir le transfert » en ont besoin. Un rechargement ne relit pas cette
 * clé pour une action client (il repart de l'adresse, qui n'a jamais porté le
 * lien) : il affiche, comme avant, que le lien n'est plus dans la page.
 */
export function forgetShownLink(action) {
    if (!action) {
        return;
    }
    if (action.params) {
        action.params.url = "";
    }
    if (typeof action._originalAction === "string") {
        try {
            const copie = JSON.parse(action._originalAction);
            if (copie && copie.params) {
                copie.params.url = "";
            }
            action._originalAction = JSON.stringify(copie);
        } catch {
            // Illisible : rien n'est rangé plutôt qu'une copie avec le lien.
            delete action._originalAction;
        }
    }
}
