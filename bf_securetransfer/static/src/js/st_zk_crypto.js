/* bf_securetransfer — « message seul » à connaissance nulle.
 *
 * Chiffrement et déchiffrement dans le navigateur, pour les pages publiques
 * (script classique : la page publique ne charge pas le chargeur de modules
 * d'Odoo). Même format que models/zk.py et static/src/zk/zk_crypto.js :
 * « v1.<iv>.<chiffré> », base64url sans remplissage, AES-GCM 256, iv de
 * 12 octets, données associées fixes. Expose window.stZk.
 */
(function () {
    "use strict";

    var AAD = new TextEncoder().encode("bf_securetransfer:zk:v1");
    var KEY_RE = /^[A-Za-z0-9_-]{43}$/;

    function available() {
        return Boolean(window.isSecureContext && window.crypto && window.crypto.subtle);
    }

    function b64u(bytes) {
        var bin = "";
        for (var i = 0; i < bytes.length; i++) {
            bin += String.fromCharCode(bytes[i]);
        }
        return btoa(bin).replace(/\+/g, "-").replace(/\//g, "_").replace(/=+$/, "");
    }

    function unb64u(text) {
        var t = text.replace(/-/g, "+").replace(/_/g, "/");
        var bin = atob(t + "=".repeat((4 - (t.length % 4)) % 4));
        var out = new Uint8Array(bin.length);
        for (var i = 0; i < bin.length; i++) {
            out[i] = bin.charCodeAt(i);
        }
        return out;
    }

    function newKey() {
        return b64u(window.crypto.getRandomValues(new Uint8Array(32)));
    }

    function importKey(keyB64, usage) {
        return window.crypto.subtle.importKey(
            "raw", unb64u(keyB64), { name: "AES-GCM" }, false, [usage]);
    }

    function seal(plaintext, keyB64) {
        var iv = window.crypto.getRandomValues(new Uint8Array(12));
        return importKey(keyB64, "encrypt").then(function (key) {
            return window.crypto.subtle.encrypt(
                { name: "AES-GCM", iv: iv, additionalData: AAD },
                key, new TextEncoder().encode(plaintext));
        }).then(function (sealed) {
            return "v1." + b64u(iv) + "." + b64u(new Uint8Array(sealed));
        });
    }

    function open(ciphertext, keyB64) {
        var parts = (ciphertext || "").split(".");
        if (parts.length !== 3 || parts[0] !== "v1") {
            return Promise.reject(new Error("format"));
        }
        return importKey(keyB64, "decrypt").then(function (key) {
            return window.crypto.subtle.decrypt(
                { name: "AES-GCM", iv: unb64u(parts[1]), additionalData: AAD },
                key, unb64u(parts[2]));
        }).then(function (plain) {
            return new TextDecoder().decode(plain);
        });
    }

    /* La clé de l'ancre du lien (« #<clé> »), ou null. */
    function keyFromHash() {
        var hash = (window.location.hash || "").replace(/^#/, "");
        return KEY_RE.test(hash) ? hash : null;
    }

    window.stZk = {
        available: available,
        newKey: newKey,
        seal: seal,
        open: open,
        keyFromHash: keyFromHash,
        validKey: function (k) { return KEY_RE.test(k || ""); },
    };
})();
