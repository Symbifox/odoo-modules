/** @odoo-module **/
/*
 * « Écouter » sur une publication Musique. Le widget ne lit que la RÉFÉRENCE de
 * la piste : le lecteur la fait résoudre pour qui clique, sous ses droits. Une
 * piste fermée à cette personne ne joue pas, et la carte le dit.
 */
import { Component, useState } from "@odoo/owl";
import { _t } from "@web/core/l10n/translation";
import { registry } from "@web/core/registry";
import { useService } from "@web/core/utils/hooks";
import { standardFieldProps } from "@web/views/fields/standard_field_props";

export class PisteBabillard extends Component {
    static template = "bf_media_player_babillard.Piste";
    static props = { ...standardFieldProps };

    setup() {
        this.lecteur = useService("bf_media_player");
        this.notification = useService("notification");
        this.etat = useState({ fermee: false, enCours: false });
    }

    get ref() {
        return this.props.record.data[this.props.name] || null;
    }

    get titre() {
        return this.props.record.data.piste_titre || "";
    }

    async ecouter(ev) {
        // Sur une carte du fil, un clic ouvre la publication : pas celui-ci.
        ev.stopPropagation();
        if (!this.ref || this.etat.enCours) {
            return;
        }
        this.etat.enCours = true;
        try {
            const bilan = await this.lecteur.ecouterReferences([this.ref]);
            this.etat.fermee = !bilan.ajoutees;
            if (this.etat.fermee) {
                this.notification.add(_t("This track is not available to you."), { type: "warning" });
            }
        } finally {
            this.etat.enCours = false;
        }
    }
}

registry.category("fields").add("bf_media_player_piste", {
    component: PisteBabillard,
    supportedTypes: ["json"],
});
