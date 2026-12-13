/* bf_securetransfer — public download page.
 *
 * Small progressive enhancements only; the page works without JS — except the
 * message encrypted in the sender's browser, which can only
 * be decrypted here, with the key of the link's anchor.
 *
 * Expected DOM (page_download template):
 *   #st-password-input   password gate field (focused on load)
 *   #st-report-form      abuse report form; confirmation text in data-confirm
 *   #st-zk               encrypted message: data-reveal-url, data-csrf
 *     #st-zk-reveal        the button that fetches and decrypts it
 *     #st-zk-message       where the text lands (textContent, never HTML)
 *     #st-zk-err-*         messages shown on failure (translated by the page)
 *
 * (Copying the share link happens on the sender's upload SUCCESS screen —
 * #st-share-url / #st-copy in st_upload.js — not here.)
 */
(function () {
    "use strict";

    /* La clé vit dans l'ancre du lien, que le navigateur n'envoie jamais au
     * serveur. Les portes (mot de passe, code) se franchissent par des
     * formulaires POST suivis d'une redirection : l'ancre ajoutée à l'adresse
     * du formulaire est reprise par le navigateur après la redirection
     * (RFC 9110, 10.2.2), et la clé arrive ainsi jusqu'à la page du message. */
    function keepAnchorThroughForms() {
        var hash = window.location.hash || "";
        if (!window.stZk || !window.stZk.keyFromHash()) {
            return;
        }
        var forms = document.querySelectorAll("form[action]");
        for (var i = 0; i < forms.length; i++) {
            var action = forms[i].getAttribute("action") || "";
            if (action.indexOf("#") === -1 && forms[i].id !== "st-report-form") {
                forms[i].setAttribute("action", action + hash);
            }
        }
    }

    function show(id) {
        var node = document.getElementById(id);
        if (node) {
            node.hidden = false;
        }
    }

    // La clé du message chiffré, gardée dans l'onglet (sessionStorage, jamais
    // envoyée au serveur) le temps de franchir les portes : l'entente de
    // confidentialité passe par des pages qui ne la reportent pas, et la
    // ramènerait sans elle. Effacée à l'affichage du message, ou à la
    // fermeture de l'onglet.
    function zkSlot() {
        var parts = window.location.pathname.split("/");
        return parts[1] === "s" && parts[2] ? "st_zk_key:" + parts[2] : null;
    }

    function rememberZkKey() {
        var slot = zkSlot();
        var key = window.stZk && window.stZk.keyFromHash();
        if (!slot || !key) {
            return;
        }
        try {
            window.sessionStorage.setItem(slot, key);
        } catch (e) { /* stockage refusé : l'ancre reste la seule voie */ }
    }

    function storedZkKey() {
        var slot = zkSlot();
        try {
            var key = slot && window.sessionStorage.getItem(slot);
            return window.stZk.validKey(key) ? key : null;
        } catch (e) {
            return null;
        }
    }

    function forgetZkKey() {
        var slot = zkSlot();
        try {
            if (slot) { window.sessionStorage.removeItem(slot); }
        } catch (e) { /* ignore */ }
    }

    function initZk() {
        var box = document.getElementById("st-zk");
        if (!box) {
            return;
        }
        var button = document.getElementById("st-zk-reveal");
        var out = document.getElementById("st-zk-message");
        if (!window.stZk || !window.stZk.available()) {
            show("st-zk-err-crypto");
            if (button) { button.hidden = true; }
            return;
        }
        var key = window.stZk.keyFromHash() || storedZkKey();
        if (!key) {
            // Sans clé, on ne demande RIEN au serveur : un message qui ne
            // s'ouvre qu'une fois serait consommé pour rien.
            show("st-zk-err-nokey");
            if (button) { button.hidden = true; }
            return;
        }
        button.addEventListener("click", function () {
            button.disabled = true;
            var body = new URLSearchParams();
            body.append("csrf_token", box.getAttribute("data-csrf") || "");
            window.fetch(box.getAttribute("data-reveal-url"), {
                method: "POST",
                credentials: "same-origin",
                headers: { "Content-Type": "application/x-www-form-urlencoded" },
                body: body.toString(),
            }).then(function (response) {
                return response.json().catch(function () { return {}; });
            }).then(function (payload) {
                if (!payload || !payload.ciphertext) {
                    forgetZkKey();
                    show("st-zk-err-gone");
                    button.hidden = true;
                    return null;
                }
                return window.stZk.open(payload.ciphertext, key).then(function (text) {
                    forgetZkKey();
                    out.textContent = text;
                    out.hidden = false;
                    button.hidden = true;
                    show("st-zk-done");
                    // La clé n'a plus rien à faire dans la barre d'adresse ni
                    // dans l'historique du navigateur.
                    try {
                        window.history.replaceState(null, "",
                            window.location.pathname + window.location.search);
                    } catch (e) { /* ignore */ }
                }, function () {
                    forgetZkKey();
                    show("st-zk-err-key");
                    button.hidden = true;
                });
            }).catch(function () {
                show("st-zk-err-network");
                button.disabled = false;
            });
        });
    }

    function init() {
        keepAnchorThroughForms();
        rememberZkKey();

        var password = document.getElementById("st-password-input");
        if (password) {
            password.focus();
        }

        var reportForm = document.getElementById("st-report-form");
        if (reportForm) {
            reportForm.addEventListener("submit", function (event) {
                var message = reportForm.getAttribute("data-confirm")
                    || "Report this transfer as abusive?";
                if (!window.confirm(message)) {
                    event.preventDefault();
                }
            });
        }

        initZk();
    }

    if (document.readyState === "loading") {
        document.addEventListener("DOMContentLoaded", init);
    } else {
        init();
    }
})();
