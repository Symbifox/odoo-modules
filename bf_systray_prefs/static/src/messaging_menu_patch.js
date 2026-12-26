/** @odoo-module **/
// La bulle de messagerie.
//
// 1. Un canal mis en sourdine sort de la liste de la bulle, sauf s'il porte une
//    mention : Odoo le retire déjà du badge, mais le laissait trôner en tête de
//    liste avec ses non-lus (des milliers sur une base réelle). Le geste
//    est celui d'Odoo, « Mettre en sourdine » sur le canal ; il se défait de même.
//    Dans l'appli Discussion, où la bulle sert de navigation au téléphone, rien
//    n'est retiré : un canal en sourdine doit rester joignable.
// 2. « Tout marquer lu » : chaque fil non lu passe par le même chemin que la
//    coche de la ligne (`markAsRead` d'Odoo), boîte de réception comprise.
import { patch } from "@web/core/utils/patch";
import { MessagingMenu } from "@mail/core/public_web/messaging_menu";

function horsBulle(thread) {
    return (
        thread.model === "discuss.channel" &&
        thread.channel_type === "channel" &&
        // Le canal lui-même, pas « Ne pas déranger » global : `isMuted` d'Odoo
        // prend aussi la sourdine générale, qui viderait la bulle de tous les canaux.
        Boolean(thread.mute_until_dt) &&
        !thread.needactionMessages.length &&
        !thread.message_needaction_counter
    );
}

patch(MessagingMenu.prototype, {
    get threads() {
        const threads = super.threads;
        if (this.env.inDiscussApp) {
            return threads;
        }
        try {
            return threads.filter((thread) => !horsBulle(thread));
        } catch {
            return threads;
        }
    },

    get bfUnreadThreads() {
        return this.threads.filter((thread) => thread.isUnread);
    },

    bfMarkAllRead() {
        for (const thread of this.bfUnreadThreads) {
            try {
                this.markAsRead(thread);
            } catch {
                // Un fil qui refuse ne retient pas les autres.
            }
        }
    },
});
