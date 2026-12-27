/** @odoo-module **/

import { patch } from "@web/core/utils/patch";
import { BfDashboard } from "@bf_home/js/bf_dashboard";

patch(BfDashboard.prototype, {
    openHourBankAlerts() {
        this._doAction("action_open_hour_bank_alerts");
    },
    openHourBanksUnset() {
        this._doAction("action_open_hour_banks_unset");
    },
});
