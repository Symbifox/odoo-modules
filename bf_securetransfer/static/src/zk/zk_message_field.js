/** @odoo-module **/
/**
 * Le message de l'assistant d'envoi sécurisé.
 *
 * Sans fichier, c'est un « message seul » : le texte reste dans ce composant,
 * il est chiffré à chaque frappe et seul le chiffré (`zk_ciphertext`) part au
 * serveur ; `message` reste vide. Avec des fichiers, c'est le mot
 * d'accompagnement d'avant, en clair dans `message`.
 */
import { Component, onMounted, useEffect, useState } from "@odoo/owl";
import { _t } from "@web/core/l10n/translation";
import { registry } from "@web/core/registry";
import { standardFieldProps } from "@web/views/fields/standard_field_props";

import { cryptoAvailable, newKey, newRef, seal, zkStore } from "./zk_crypto";

export class ZkMessageField extends Component {
    static template = "bf_securetransfer.ZkMessageField";
    static props = { ...standardFieldProps, placeholder: { type: String, optional: true } };

    setup() {
        const record = this.props.record;
        this.state = useState({ text: record.data[this.props.name] || "", error: "" });
        this.seq = 0;
        this.ref = record.data.zk_ref || "";
        if (!this.ref || !zkStore.has(this.ref)) {
            this.ref = cryptoAvailable() ? newRef() : "";
        }
        if (this.ref && !zkStore.has(this.ref)) {
            zkStore.set(this.ref, { key: newKey(), pending: Promise.resolve() });
        }
        // Après le montage : une mise à jour du modèle pendant le rendu du
        // formulaire le ferait se redessiner en plein rendu.
        onMounted(() => {
            if (this.ref && record.data.zk_ref !== this.ref) {
                record.update({ zk_ref: this.ref });
            }
        });
        // Les fichiers changent le sens du champ : on rejoue la synchronisation.
        useEffect(
            () => {
                this.sync();
            },
            () => [this.hasFiles]
        );
    }

    get hasFiles() {
        // Les pièces cochées de la fiche d'origine comptent aussi : avec elles,
        // l'envoi porte des fichiers, et le serveur lit le message en clair
        // comme mot d'accompagnement. Les oublier ici chiffrerait le texte et
        // le ferait disparaître sans un mot.
        const data = this.props.record.data;
        return ["attachment_ids", "origin_attachment_ids"].some((name) => {
            const files = data[name];
            return Boolean(files && files.count);
        });
    }

    get entry() {
        return this.ref ? zkStore.get(this.ref) : null;
    }

    onInput(ev) {
        this.state.text = ev.target.value;
        this.sync();
    }

    sync() {
        const record = this.props.record;
        const text = this.state.text;
        const n = ++this.seq;
        const entry = this.entry;
        if (this.hasFiles) {
            const job = record.update({ [this.props.name]: text, zk_ciphertext: false });
            if (entry) {
                entry.pending = job;
            }
            return job;
        }
        if (!entry) {
            this.state.error = _t(
                "This page cannot encrypt the message (it is not served over a secure connection). Attach a file, or open Odoo over HTTPS."
            );
            return record.update({ [this.props.name]: false, zk_ciphertext: false });
        }
        const job = (async () => {
            const ciphertext = text.trim() ? await seal(text, entry.key) : false;
            if (n !== this.seq) {
                return;
            }
            await record.update({ [this.props.name]: false, zk_ciphertext: ciphertext });
        })();
        entry.pending = job;
        return job;
    }
}

registry.category("fields").add("st_zk_message", {
    component: ZkMessageField,
    displayName: "Secure message (encrypted in the browser)",
    supportedTypes: ["text"],
    extractProps: ({ attrs }) => ({ placeholder: attrs.placeholder }),
});
