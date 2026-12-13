/** @odoo-module **/
/**
 * Le formulaire de l'assistant d'envoi sécurisé.
 *
 * Avant d'envoyer, il attend la fin du chiffrement du message ; puis, si Odoo
 * doit envoyer le lien complet, il ajoute la clé au contexte de CET appel
 * seulement (`st_zk_key`). Elle n'est écrite dans aucun champ. En « Je transmets
 * le lien moi-même », elle ne part pas du tout.
 */
import { registry } from "@web/core/registry";
import { FormController } from "@web/views/form/form_controller";
import { formView } from "@web/views/form/form_view";

import { zkStore } from "./zk_crypto";

export class ZkSendFormController extends FormController {
    async beforeExecuteActionButton(clickParams) {
        const record = this.model.root;
        const entry = zkStore.get(record.data.zk_ref);
        if (entry && clickParams.type === "object") {
            await entry.pending;
        }
        const result = await super.beforeExecuteActionButton(clickParams);
        // Un objet neuf à chaque clic : une clé ajoutée au clic précédent ne
        // doit pas repartir avec un envoi où elle n'a rien à faire.
        const context = { ...(clickParams.buttonContext || {}) };
        delete context.st_zk_key;
        const data = record.data;
        if (
            result !== false &&
            entry &&
            clickParams.name === "action_send" &&
            data.zk_ciphertext &&
            !data.zk_manual &&
            data.audience_mode !== "open"
        ) {
            context.st_zk_key = entry.key;
        }
        clickParams.buttonContext = context;
        return result;
    }
}

registry.category("views").add("st_zk_send_form", {
    ...formView,
    Controller: ZkSendFormController,
});
