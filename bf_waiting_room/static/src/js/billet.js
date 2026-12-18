/* Le billet de quelqu'un, sur son téléphone.
 *
 * Même règle que l'écran : tout ce qui vient du serveur est posé par
 * `textContent`. Et la page ne montre que SA place : le serveur ne lui envoie
 * l'étiquette appelée que si la salle attribue des billets, qui ne désignent
 * personne. Ce qu'elle ne reçoit pas, elle ne peut pas le dire.
 */
(function () {
    "use strict";

    var SONDAGE_MS = 10000;

    var racine = document.querySelector(".bf-billet");
    if (!racine || !racine.dataset.jeton) { return; }
    var jeton = racine.dataset.jeton;

    function champ(nom) {
        return racine.querySelector('[data-champ="' + nom + '"]');
    }

    function vider(noeud) {
        while (noeud && noeud.firstChild) { noeud.removeChild(noeud.firstChild); }
    }

    function element(balise, classe, texte) {
        var n = document.createElement(balise);
        if (classe) { n.className = classe; }
        if (texte !== undefined && texte !== null) { n.textContent = texte; }
        return n;
    }

    function bloc(nom, titre, valeur, classe, note) {
        var zone = champ(nom);
        vider(zone);
        if (valeur === null || valeur === undefined || valeur === "") { return; }
        zone.appendChild(element("p", "bf-attente-titre", titre));
        zone.appendChild(element("div", "bf-billet-valeur" + (classe || ""), valeur));
        if (note) { zone.appendChild(element("div", "bf-billet-note", note)); }
    }

    function poser(etat) {
        champ("salle").textContent = etat.salle;
        champ("heure").textContent = etat.heure;
        champ("mot_billet").textContent = etat.mots.votre_billet;
        champ("etiquette").textContent = etat.etiquette;
        champ("motif").textContent = etat.motif || "";

        var avis = champ("avis");
        avis.hidden = true;
        racine.classList.remove("est-a-vous");

        if (etat.etat === "waiting") {
            bloc("rang", etat.mots.rang, String(etat.rang > 0 ? etat.rang - 1 : 0));
            if (etat.attente.affichee) {
                bloc("attente", etat.mots.attente, etat.attente.texte,
                     etat.attente.connue ? "" : " est-inconnue", etat.attente.note);
            } else {
                vider(champ("attente"));
            }
        } else {
            vider(champ("rang"));
            vider(champ("attente"));
        }

        if (etat.etat === "called" || etat.etat === "serving") {
            racine.classList.add("est-a-vous");
            // ⚠️ `poste` est le poste de CETTE personne. `poste_appel` est
            // celui du dernier appel de la salle : les confondre envoyait les
            // gens au bureau de quelqu'un d'autre.
            avis.textContent = etat.poste
                ? etat.mots.a_vous + " — " + etat.mots.en_service + " " + etat.poste
                : etat.mots.a_vous;
            avis.hidden = false;
        } else if (etat.etat === "no_show") {
            avis.textContent = etat.mots.absente;
            avis.hidden = false;
        } else if (etat.etat === "done" || etat.etat === "left") {
            avis.textContent = etat.mots.close;
            avis.hidden = false;
        }

        if (etat.appel && etat.etat === "waiting") {
            bloc("appel", etat.mots.appel,
                 etat.poste_appel ? etat.appel + " — " + etat.poste_appel : etat.appel);
        } else {
            vider(champ("appel"));
        }
    }

    function sonder() {
        fetch("/attente/billet/" + encodeURIComponent(jeton) + "/etat", {
            credentials: "same-origin",
            headers: { "Accept": "application/json" },
        }).then(function (r) {
            if (!r.ok) { throw new Error("état " + r.status); }
            return r.json();
        }).then(poser).catch(function () { /* on garde le dernier état connu */ });
    }

    sonder();
    window.setInterval(sonder, SONDAGE_MS);
})();
