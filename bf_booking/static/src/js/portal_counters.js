/** @odoo-module */

import { PortalHomeCounters } from "@portal/js/portal";

// La tuile des réservations reste à l'accueil du portail, même à zéro.
PortalHomeCounters.include({
    _getCountersAlwaysDisplayed() {
        return this._super(...arguments).concat(["booking_count"]);
    },
});
