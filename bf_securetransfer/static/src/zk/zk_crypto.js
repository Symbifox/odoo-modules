/** @odoo-module **/
/**
 * « Message seul » à connaissance nulle : chiffrement dans le
 * navigateur. Même format que `models/zk.py` et `static/src/js/st_zk_crypto.js`
 * (page publique) : « v1.<iv>.<chiffré> », base64url sans remplissage, AES-GCM
 * 256, iv de 12 octets, données associées fixes.
 *
 * `zkStore` garde la clé de chaque assistant ouvert, dans la mémoire de cet
 * onglet seulement : ni champ, ni stockage du navigateur, ni journal. Une page
 * rechargée la perd, et c'est voulu.
 */

const AAD = new TextEncoder().encode("bf_securetransfer:zk:v1");

export const zkStore = new Map();

export function cryptoAvailable() {
    return Boolean(window.isSecureContext && window.crypto && window.crypto.subtle);
}

export function b64u(bytes) {
    let bin = "";
    for (const b of bytes) {
        bin += String.fromCharCode(b);
    }
    return btoa(bin).replace(/\+/g, "-").replace(/\//g, "_").replace(/=+$/, "");
}

export function unb64u(text) {
    const t = text.replace(/-/g, "+").replace(/_/g, "/");
    const bin = atob(t + "=".repeat((4 - (t.length % 4)) % 4));
    return Uint8Array.from(bin, (c) => c.charCodeAt(0));
}

export function newKey() {
    return b64u(window.crypto.getRandomValues(new Uint8Array(32)));
}

export function newRef() {
    return b64u(window.crypto.getRandomValues(new Uint8Array(12)));
}

export async function seal(plaintext, keyB64) {
    const key = await window.crypto.subtle.importKey(
        "raw", unb64u(keyB64), { name: "AES-GCM" }, false, ["encrypt"]
    );
    const iv = window.crypto.getRandomValues(new Uint8Array(12));
    const sealed = new Uint8Array(
        await window.crypto.subtle.encrypt(
            { name: "AES-GCM", iv, additionalData: AAD },
            key,
            new TextEncoder().encode(plaintext)
        )
    );
    return `v1.${b64u(iv)}.${b64u(sealed)}`;
}
