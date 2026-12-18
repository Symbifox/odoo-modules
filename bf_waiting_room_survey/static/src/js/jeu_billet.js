/* Le jeu sur le billet : la question que l'écran pose,
 * des boutons pour y répondre, puis le verdict et le score du jour.
 *
 * Même règle que le reste de la page : tout ce qui vient du serveur est posé
 * par `textContent`. Et le serveur n'envoie la bonne réponse qu'une fois la
 * manche close : ce que la page ne reçoit pas, elle ne peut pas le montrer.
 *
 * Le rythme : toutes les 3 s quand la salle a un jeu
 * qui se répond, toutes les 30 s sinon ; rien quand la page est cachée ; plus
 * rien du tout après un 404 (billet purgé, salle archivée) ou une visite close.
 */
(function () {
    "use strict";

    var VIF_MS = 3000;
    var LENT_MS = 30000;

    var racine = document.querySelector(".bf-billet");
    var zone = racine && racine.querySelector('[data-champ="jeu"]');
    if (!zone || !racine.dataset.jeton) { return; }
    var jeton = encodeURIComponent(racine.dataset.jeton);

    var signature = "";
    var compteur = null;
    var prochain = null;
    var enCours = false;
    var arrete = false;
    var rythme = VIF_MS;
    var erreur = "";
    var derniersMots = {};
    var mancheVue = null;

    function element(balise, classe, texte) {
        var n = document.createElement(balise);
        if (classe) { n.className = classe; }
        if (texte !== undefined && texte !== null) { n.textContent = texte; }
        return n;
    }

    function vider() {
        while (zone.firstChild) { zone.removeChild(zone.firstChild); }
    }

    function lettre(rang) { return String.fromCharCode(65 + rang); }

    function figer() {
        zone.querySelectorAll("button").forEach(function (b) { b.disabled = true; });
    }

    function poser(etat, envoi) {
        // Un refus ne survit pas à sa manche.
        var id = etat.manche ? etat.manche.id : null;
        if (id !== mancheVue) { erreur = ""; mancheVue = id; }
        // ⚠️ Le temps restant n'entre pas dans la signature : il change à
        // chaque sondage, et reconstruire le bloc perdait un appui en cours et
        // faisait relire toute la question aux lecteurs d'écran.
        var m = etat.manche;
        var cle = JSON.stringify([m && Object.assign({}, m, { reste_ms: null }), etat.score, erreur]);
        if (cle === signature) { return; }
        signature = cle;
        if (compteur) { window.clearInterval(compteur); compteur = null; }
        vider();
        var mots = etat.mots || {};
        derniersMots = mots;
        if (!m && !etat.score) { zone.hidden = true; return; }
        zone.hidden = false;

        var tete = element("div", "bf-billet-jeu-tete");
        tete.appendChild(element("span", null, etat.score || mots.jeu || ""));
        var reste = element("span", "bf-billet-jeu-reste");
        tete.appendChild(reste);
        zone.appendChild(tete);
        if (!m) { return; }

        zone.appendChild(element("p", "bf-billet-jeu-question", m.question));
        var liste = element("div", "bf-billet-choix");
        (m.choix || []).forEach(function (texte, rang) {
            var bouton = element("button", "bf-billet-bouton", texte);
            bouton.type = "button";
            bouton.dataset.lettre = lettre(rang);
            if (m.repondu === rang) { bouton.classList.add("est-choisie"); }
            if (!m.ouverte && (m.bonne || []).indexOf(rang) >= 0) { bouton.classList.add("est-bonne"); }
            if (m.repartition) {
                bouton.appendChild(element("span", "bf-billet-jeu-pct", m.repartition[rang] + " %"));
            }
            if (m.ouverte && m.repondu === null) {
                bouton.addEventListener("click", function () { repondre(m.id, rang); });
            } else {
                bouton.disabled = true;
            }
            liste.appendChild(bouton);
        });
        zone.appendChild(liste);

        if (m.ouverte) {
            if (m.repondu !== null) {
                zone.appendChild(element("p", "bf-billet-jeu-note", mots.envoyee));
            }
            // Compté depuis l'ENVOI de la demande, pas sa réception : un serveur
            // lent repoussait sinon la fin locale au-delà de la fin réelle, et
            // les boutons restaient actifs pendant que l'écran révélait.
            var fin = (envoi || Date.now()) + (m.reste_ms || 0);
            var tic = function () {
                var s = Math.max(0, Math.ceil((fin - Date.now()) / 1000));
                reste.textContent = s + " " + (mots.secondes || "s");
                // À zéro, le serveur refuse : les boutons se coupent tout de
                // suite plutôt qu'au sondage suivant.
                if (s === 0) { figer(); }
            };
            tic();
            compteur = window.setInterval(tic, 1000);
        } else if (m.genre === "opinion") {
            zone.appendChild(element("p", "bf-billet-jeu-verdict est-juste", mots.merci));
        } else if (m.juste) {
            zone.appendChild(element("p", "bf-billet-jeu-verdict est-juste", mots.juste));
        } else {
            var justes = (m.bonne || []).map(function (r) { return (m.choix || [])[r]; });
            zone.appendChild(element("p", "bf-billet-jeu-verdict", mots.faux + " " + justes.join(" · ")));
        }
        if (!m.ouverte && m.explication) {
            zone.appendChild(element("p", "bf-billet-jeu-note", m.explication));
        }
        if (erreur) {
            zone.appendChild(element("p", "bf-billet-jeu-note", erreur));
        }
    }

    function planifier(ms) {
        if (prochain) { window.clearTimeout(prochain); }
        prochain = arrete ? null : window.setTimeout(sonder, ms);
    }

    function sonder() {
        // Appelé aussi hors rythme (après une réponse) : une seule chaîne.
        if (prochain) { window.clearTimeout(prochain); }
        prochain = null;
        if (arrete || enCours) { return; }
        if (document.hidden) { return; }  // reprend au retour de la page
        enCours = true;
        var envoi = Date.now();
        fetch("/attente/billet/" + jeton + "/jeu", {
            credentials: "same-origin",
            headers: { "Accept": "application/json" },
        }).then(function (r) {
            // Un 404 peut être passager (une mise à jour du serveur) : on ralentit
            // au lieu de s'arrêter pour de bon.
            if (r.status === 404) { rythme = LENT_MS; throw new Error("billet inconnu"); }
            if (!r.ok) { throw new Error("jeu " + r.status); }
            return r.json();
        }).then(function (etat) {
            enCours = false;
            poser(etat, envoi);
            if (etat.fin) { arrete = true; return; }
            rythme = (etat.jeu || etat.manche) ? VIF_MS : LENT_MS;
            planifier(rythme);
        }).catch(function () {
            enCours = false;
            planifier(rythme);
        });
    }

    function repondre(manche, rang) {
        figer();
        fetch("/attente/billet/" + jeton + "/jeu/repondre", {
            method: "POST",
            credentials: "same-origin",
            headers: { "Content-Type": "application/json", "Accept": "application/json" },
            body: JSON.stringify({ manche: manche, choix: rang }),
        }).then(function (r) {
            // 409 : déjà répondu (un double appui) ; l'état le dira. Tout autre
            // refus (manche close entre-temps) : on le dit, l'état fait le reste.
            erreur = (r.ok || r.status === 409) ? "" : (derniersMots.erreur || "");
        }).catch(function () {
            erreur = derniersMots.erreur || "";
        }).then(function () {
            signature = "";
            sonder();
        });
    }

    document.addEventListener("visibilitychange", function () {
        if (!document.hidden && !prochain && !enCours) { sonder(); }
    });

    sonder();
})();
