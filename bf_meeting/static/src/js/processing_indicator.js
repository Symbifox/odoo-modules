/** @odoo-module **/
/**
 * Pastille « en traitement » sur le menu Comptes rendus.
 *
 * Le service compte les fiches en traitement et pose le résultat sur <body> :
 * une classe, et le chiffre dans une variable CSS. La feuille de style fait le
 * reste, par l'attribut `data-menu-xmlid` que la barre d'Odoo porte déjà, au
 * bureau comme dans le menu latéral du téléphone. Aucun gabarit de la barre
 * n'est hérité : une erreur ici ne peut pas la casser.
 */
import { registry } from "@web/core/registry";
import { user } from "@web/core/user";

// Le bus annonce chaque changement ; ce délai n'est que le filet.
const POLL_MS = 5 * 60 * 1000;
const DEBOUNCE_MS = 500;

export const bfMeetingProcessingService = {
    dependencies: ["orm", "bus_service"],

    start(env, { orm, bus_service }) {
        const state = { running: 0, failed: 0 };
        let timer = null;

        function apply() {
            const total = state.running + state.failed;
            const body = document.body;
            body.classList.toggle("o_bf_meeting_processing", total > 0);
            body.classList.toggle("o_bf_meeting_processing_failed", state.failed > 0);
            if (total > 0) {
                body.style.setProperty("--bf-meeting-processing-count", `"${total}"`);
            } else {
                body.style.removeProperty("--bf-meeting-processing-count");
            }
        }

        async function refresh() {
            try {
                const counts = await orm.silent.call(
                    "meeting.record", "bf_processing_counts", []);
                state.running = (counts && counts.running) || 0;
                state.failed = (counts && counts.failed) || 0;
            } catch {
                // Un voyant qui ne sait pas s'éteint : jamais de chiffre périmé.
                state.running = 0;
                state.failed = 0;
            }
            apply();
        }

        function refreshSoon() {
            clearTimeout(timer);
            timer = setTimeout(refresh, DEBOUNCE_MS);
        }

        user.hasGroup("bf_meeting.group_meeting_user").then((member) => {
            if (!member) {
                return;
            }
            bus_service.subscribe("bf_meeting.processing", refreshSoon);
            bus_service.start();
            refresh();
            setInterval(refresh, POLL_MS);
        }).catch(() => {});

        return { state, refresh };
    },
};

registry.category("services").add("bf_meeting_processing", bfMeetingProcessingService);
