/** @odoo-module **/
// Annonce de la messagerie vocale : enregistrer au micro, ou
// convertir un fichier, en un WAV que le PBX joue tel quel.
//
// ⚠️ Asterisk lit un « .wav » comme du PCM 16 bits, 8 kHz, mono. Un autre débit
// se jouerait accéléré ou ralenti, sans erreur ; et l'image Odoo n'a pas de
// ffmpeg pour transcoder. Le navigateur fait donc le travail : il sait décoder
// tout ce qu'il sait lire (webm, ogg, mp3, m4a, wav), et un
// OfflineAudioContext à 8 kHz rééchantillonne proprement.

export const GREETING_RATE = 8000;
export const GREETING_MAX_S = 60;

function encodeWav(samples, rate) {
    const buffer = new ArrayBuffer(44 + samples.length * 2);
    const view = new DataView(buffer);
    const ascii = (off, txt) => {
        for (let i = 0; i < txt.length; i++) view.setUint8(off + i, txt.charCodeAt(i));
    };
    ascii(0, "RIFF");
    view.setUint32(4, 36 + samples.length * 2, true);
    ascii(8, "WAVE");
    ascii(12, "fmt ");
    view.setUint32(16, 16, true);       // taille du bloc fmt
    view.setUint16(20, 1, true);        // PCM
    view.setUint16(22, 1, true);        // mono
    view.setUint32(24, rate, true);
    view.setUint32(28, rate * 2, true); // octets par seconde
    view.setUint16(32, 2, true);        // octets par échantillon
    view.setUint16(34, 16, true);       // bits
    ascii(36, "data");
    view.setUint32(40, samples.length * 2, true);
    for (let i = 0; i < samples.length; i++) {
        const s = Math.max(-1, Math.min(1, samples[i]));
        view.setInt16(44 + i * 2, s < 0 ? s * 0x8000 : s * 0x7fff, true);
    }
    return new Uint8Array(buffer);
}

function toBase64(bytes) {
    let bin = "";
    const step = 0x8000;
    for (let i = 0; i < bytes.length; i += step) {
        bin += String.fromCharCode.apply(null, bytes.subarray(i, i + step));
    }
    return btoa(bin);
}

/**
 * Convertit un Blob audio quelconque en WAV 8 kHz mono 16 bits.
 * Rend { base64, seconds }. Coupe au-delà de GREETING_MAX_S : le serveur
 * refuserait, autant garder le début plutôt que rien.
 */
export async function blobToGreeting(blob) {
    return blobToWav8k(blob, GREETING_MAX_S);
}

/**
 * Même conversion, pour une durée maximale donnée (annonce de fermeture,
 * musique d'attente).
 */
export async function blobToWav8k(blob, maxSeconds) {
    const data = await blob.arrayBuffer();
    const Ctx = window.AudioContext || window.webkitAudioContext;
    const ctx = new Ctx();
    let decoded;
    try {
        decoded = await ctx.decodeAudioData(data);
    } finally {
        try { await ctx.close(); } catch (e) { /* */ }
    }
    const seconds = Math.min(decoded.duration, maxSeconds || GREETING_MAX_S);
    const length = Math.max(1, Math.floor(seconds * GREETING_RATE));
    const offline = new OfflineAudioContext(1, length, GREETING_RATE);
    const src = offline.createBufferSource();
    src.buffer = decoded;   // plusieurs canaux : le contexte mono les mélange
    src.connect(offline.destination);
    src.start(0);
    const rendered = await offline.startRendering();
    const bytes = encodeWav(rendered.getChannelData(0), GREETING_RATE);
    return { base64: toBase64(bytes), seconds };
}

/**
 * Enregistreur au micro. start() demande le micro (la permission est déjà
 * donnée au site pour les appels), stop() rend un Blob. S'arrête de lui-même
 * à GREETING_MAX_S.
 */
export class GreetingRecorder {
    constructor(onAutoStop) {
        this.onAutoStop = onAutoStop;
        this.stream = null;
        this.recorder = null;
        this.chunks = [];
        this.timer = null;
    }

    async start() {
        this.stream = await navigator.mediaDevices.getUserMedia({ audio: true });
        this.chunks = [];
        this.recorder = new MediaRecorder(this.stream);
        this.recorder.ondataavailable = (e) => { if (e.data && e.data.size) this.chunks.push(e.data); };
        this.recorder.start();
        this.timer = setTimeout(() => this.onAutoStop && this.onAutoStop(), GREETING_MAX_S * 1000);
    }

    stop() {
        return new Promise((resolve) => {
            if (this.timer) { clearTimeout(this.timer); this.timer = null; }
            if (!this.recorder || this.recorder.state === "inactive") {
                this._release();
                resolve(null);
                return;
            }
            this.recorder.onstop = () => {
                const type = (this.recorder && this.recorder.mimeType) || "audio/webm";
                const blob = new Blob(this.chunks, { type });
                this._release();
                resolve(blob);
            };
            this.recorder.stop();
        });
    }

    cancel() {
        if (this.timer) { clearTimeout(this.timer); this.timer = null; }
        try { if (this.recorder && this.recorder.state !== "inactive") this.recorder.stop(); } catch (e) { /* */ }
        this._release();
    }

    _release() {
        if (this.stream) {
            this.stream.getTracks().forEach((t) => t.stop());
            this.stream = null;
        }
        this.recorder = null;
    }
}
