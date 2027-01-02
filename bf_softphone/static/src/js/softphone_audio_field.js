/** @odoo-module **/
// Champ « audio pour le PBX » : on dépose un fichier
// audio quelconque (MP3, M4A, OGG, WAV…) et il est converti dans le navigateur
// en WAV 8 kHz mono 16 bits, la seule forme qu'Asterisk joue telle quelle.
// L'image Odoo n'a pas de ffmpeg : sans cette conversion, il fallait fournir
// soi-même un WAV 8 kHz. Sert à l'annonce de fermeture et à la musique d'attente.
import { registry } from "@web/core/registry";
import { _t } from "@web/core/l10n/translation";
import { BinaryField, binaryField } from "@web/views/fields/binary/binary_field";
import { blobToWav8k } from "./softphone_greeting";

export class SoftphoneAudioField extends BinaryField {
    static props = {
        ...BinaryField.props,
        maxSeconds: { type: Number, optional: true },
    };

    async update({ data, name }) {
        if (!data) {
            return super.update({ data, name });
        }
        let wav;
        try {
            const bin = atob(data);
            const bytes = new Uint8Array(bin.length);
            for (let i = 0; i < bin.length; i++) bytes[i] = bin.charCodeAt(i);
            wav = await blobToWav8k(new Blob([bytes]), this.props.maxSeconds || 90);
        } catch {
            this.notification.add(_t("This file could not be read as audio."), { type: "danger" });
            return;
        }
        const base = (name || "audio").replace(/\.[^.]+$/, "");
        return super.update({ data: wav.base64, name: base + ".wav" });
    }
}

registry.category("fields").add("bf_softphone_audio8k", {
    ...binaryField,
    component: SoftphoneAudioField,
    extractProps: (fieldInfo, dynamicInfo) => ({
        ...binaryField.extractProps(fieldInfo, dynamicInfo),
        acceptedFileExtensions: "audio/*",
        maxSeconds: fieldInfo.options.max_seconds,
    }),
});
