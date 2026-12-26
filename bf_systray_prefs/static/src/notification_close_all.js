/** @odoo-module **/
// « Tout fermer » sur la pile d'avis flottants.
//
// Tous les avis du locataire passent par le même conteneur d'Odoo : arrivées de
// courriel, rappels d'agenda, SMS, erreurs. Un seul bouton posé ici les couvre
// tous, quel que soit le module qui les émet. Il ferme chaque avis par SA
// fonction `close`, celle que le service remet à l'avis : les `onClose` des
// émetteurs se déclenchent donc comme si on avait fermé chaque avis à la main
// (la file de bf_email oublie ses entrées, le rappel d'agenda ne revient pas).
import { patch } from "@web/core/utils/patch";
import { xml } from "@odoo/owl";
import { _t } from "@web/core/l10n/translation";
import { NotificationContainer } from "@web/core/notifications/notification_container";

const SEUIL = 2;

patch(NotificationContainer, {
    template: xml`
        <div class="o_notification_manager">
            <div t-if="bfCount >= ${SEUIL}" class="o_bf_notif_close_all d-flex justify-content-end">
                <button type="button" class="btn btn-sm btn-light shadow-sm"
                        t-on-click="bfCloseAll" t-esc="bfCloseAllLabel"/>
            </div>
            <t t-foreach="notifications" t-as="notification" t-key="notification">
                <Transition leaveDuration="0" immediate="true" name="'o_notification_fade'" t-slot-scope="transition">
                    <Notification t-props="notification_value.props" className="(notification_value.props.className || '') + ' ' + transition.className"/>
                </Transition>
            </t>
        </div>`,
});

patch(NotificationContainer.prototype, {
    get bfCount() {
        return Object.keys(this.notifications).length;
    },
    get bfCloseAllLabel() {
        return _t("Close all (%s)", this.bfCount);
    },
    bfCloseAll() {
        // Copie d'abord : chaque `close` retire son avis de l'objet parcouru.
        for (const avis of Object.values(this.notifications)) {
            try {
                avis.props.close();
            } catch {
                // Un émetteur qui lève dans son onClose ne retient pas les autres.
            }
        }
    },
});
