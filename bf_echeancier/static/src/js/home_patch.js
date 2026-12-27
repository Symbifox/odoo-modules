/** @odoo-module **/

import { patch } from "@web/core/utils/patch";
import { BfHome } from "@bf_home/js/home";

// La bande « Ce qui s'en vient » mène à un écran, pas à une liste filtrée :
// une ligne de l'accueil sait ouvrir un modèle et un domaine, pas une action
// client. Ce correctif ajoute ce cas sans toucher bf_home, installé chez cinq
// locataires qui n'ont pas l'échéancier.
patch(BfHome.prototype, {
    openRow(row) {
        if (row.action) {
            this.action.doAction(row.action);
            return;
        }
        return super.openRow(row);
    },
});
