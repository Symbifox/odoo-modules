/** @odoo-module **/

import { patch } from "@web/core/utils/patch";
import { useService } from "@web/core/utils/hooks";
import { useState, useEffect } from "@odoo/owl";
import { registry } from "@web/core/registry";

// ⚠️ `SoftphoneLauncher` n'est pas exporté par son module : on le reprend au
// registre `main_components`, où il s'inscrit sous la forme
// `{ Component: SoftphoneLauncher }`.
const entree = registry.category("main_components").get("BfSoftphone", null);
const Lanceur = entree && entree.Component;

if (Lanceur) {
    patch(Lanceur.prototype, {
        setup() {
            super.setup(...arguments);
            this.bfAbsence = useState({ lines: [] });
            this.bfAbsenceOrm = useService("orm");
            useEffect(
                () => {
                    this.bfAbsenceLoad();
                },
                () => [this.state.partnerId]
            );
        },

        get bfAbsenceVisible() {
            return this.bfAbsence.lines.length > 0;
        },

        async bfAbsenceLoad() {
            this.bfAbsence.lines = [];
            const partnerId = this.state.partnerId;
            if (!partnerId || typeof partnerId !== "number") {
                return;
            }
            try {
                const res = await this.bfAbsenceOrm.call(
                    "bf.partner.absence",
                    "hint_for_thread",
                    ["res.partner", partnerId]
                );
                this.bfAbsence.lines = (res && res.lines) || [];
            } catch {
                this.bfAbsence.lines = [];
            }
        },
    });
}
