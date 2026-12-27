/** @odoo-module **/
/*
 * Dans la file d'écoute, pour la rédaction du babillard : « Publier au
 * babillard » ouvre une publication Musique déjà remplie (titre, piste). Le
 * serveur revérifie à l'enregistrement que l'auteur peut écouter la piste.
 */
import { onWillStart } from "@odoo/owl";
import { user } from "@web/core/user";
import { patch } from "@web/core/utils/patch";
import { useService } from "@web/core/utils/hooks";
import { LecteurSystray } from "@bf_media_player/lecteur_systray";

patch(LecteurSystray.prototype, {
    setup() {
        super.setup(...arguments);
        this.action = useService("action");
        this.bfRedacteur = false;
        onWillStart(async () => {
            this.bfRedacteur = await user.hasGroup("bf_babillard.group_babillard_redacteur");
        });
    },

    bfPublier(piste) {
        // La file couvrirait le formulaire (et son bouton Enregistrer).
        this.menu.close();
        return this.action.doAction({
            type: "ir.actions.act_window",
            res_model: "bf.babillard.post",
            views: [[false, "form"]],
            target: "current",
            context: {
                default_type_publication: "musique",
                default_name: piste.titre,
                default_piste_ref: piste.ref,
                default_piste_titre: piste.titre,
            },
        });
    },
});
