/** @odoo-module **/

/**
 * L'avis « anciens courriels apparus ».
 *
 * La garde d'ingestion retient un vieux courriel jamais vu au lieu de le
 * laisser entrer seul dans la boîte, puis annonce chaque lot (compte et
 * dossier) sur le canal `bf_email/held`, une fois, et pas en « ne pas
 * déranger ». L'avis reste à l'écran jusqu'à une décision ou sa fermeture ;
 * fermé sans décider, le lot attend dans le dossier « À décider » de la boîte.
 *
 * La charge utile ne porte ni objet ni expéditeur : le bus diffuse au
 * partenaire, et un compte, un dossier et un nombre suffisent à décider.
 */

import { registry } from "@web/core/registry";
import { _t } from "@web/core/l10n/translation";

const bfEmailHeldNoticeService = {
    dependencies: ["bus_service", "notification", "orm"],

    start(env, { bus_service, notification, orm }) {
        const decide = async (lot, decision, close) => {
            close();
            try {
                const n = await orm.call(
                    "bf.email.held", "held_decide",
                    [lot.account_id, lot.folder, decision]);
                notification.add(
                    decision === "add"
                        ? _t("%s email(s) being added, without notice.", n)
                        : _t("%s email(s) ignored.", n),
                    { type: "success" });
            } catch (err) {
                notification.add(
                    _t("Failed: ") + (err.message || err), { type: "danger" });
            }
        };

        bus_service.subscribe("bf_email/held", (payload) => {
            for (const lot of (payload && payload.lots) || []) {
                const periode = lot.date_min
                    ? _t(" (from %s to %s)", lot.date_min, lot.date_max)
                    : "";
                let close = () => {};
                close = notification.add(
                    _t("%s old email(s)%s appeared in %s (%s). They did not enter the inbox.",
                        lot.count, periode, lot.folder, lot.account
                    ),
                    {
                        title: _t("Old emails"),
                        type: "info",
                        sticky: true,
                        buttons: [
                            {
                                name: _t("Add them to the inbox"),
                                primary: true,
                                onClick: () => decide(lot, "add", close),
                            },
                            {
                                name: _t("Leave out"),
                                onClick: () => decide(lot, "ignore", close),
                            },
                        ],
                    }
                );
            }
        });
        bus_service.start();
    },
};

registry.category("services").add("bfEmailHeldNotice", bfEmailHeldNoticeService);
