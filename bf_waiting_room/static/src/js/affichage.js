/* L'écran de la salle d'attente : va chercher son état, le pose, recommence.
 *
 * Écrit en JavaScript ordinaire, sans paquet d'actifs et sans OWL. Un écran de
 * salle d'attente tourne des semaines sans être rechargé, souvent sur un
 * téléviseur dont le navigateur a trois ans : moins il y a de couches, moins
 * il y a de choses qui s'arrêtent en silence.
 *
 * ⚠️ Tout ce qui vient du serveur est posé par `textContent`, jamais par
 * `innerHTML`. Une étiquette peut venir d'un module tiers par le pont ; elle
 * n'a aucune raison de pouvoir écrire du HTML dans la page.
 */
(function () {
    "use strict";

    var SONDAGE_MS = 5000;
    var PERTES_AVANT_AVEU = 3;

    var racine = document.querySelector(".bf-attente");
    if (!racine) { return; }
    var jeton = racine.dataset.jeton;
    var pertes = 0;
    var signatureMedia = null;
    var minuterieMedia = null;
    // 🔴 Incrémentée à chaque reconstruction de la rotation. Une réponse du
    // serveur (manche, répartition, palmarès) qui revient APRÈS ne touche plus
    // à rien : sans ce garde, elle relancerait l'ancienne rotation en double.
    var generationMedia = 0;
    // Au-delà, l'ouverture d'une manche est perdue : l'écran révèle quand même.
    var ATTENTE_OUVERTURE_MS = 150000;
    var dernierAppel = null;
    // 🔴 Le premier tour se repère par ce drapeau, pas par `dernierAppel === null` :
    // un écran ouvert sur une file VIDE garde `dernierAppel` nul jusqu'au premier
    // appel, qui passait alors pour « déjà là » et ne carillonnait pas — le
    // premier appel de chaque matin était muet.
    var premierTourFait = false;
    var dernierMots = {};
    var signatureQr = null;
    var audio = null;

    // Le son. Un navigateur ne laisse partir du son qu'après un
    // premier geste sur la page : jusque-là, tout joue muet et l'écran le dit.
    var sonDeverrouille = false;
    var carillonEchoue = false;
    // Le serveur permet-il le son EN CE MOMENT (salle qui l'autorise, ouverte,
    // et serveur joignable) ? Faux tant qu'aucun état n'est arrivé, et dès que
    // l'écran perd le serveur : une vidéo sonore née pendant une panne naît muette.
    var sonPermis = false;
    var videoCourante = null;
    var baisses = 0;
    var VOLUME_NORMAL = 1;
    var VOLUME_BAS = 0.2;
    var ambiance = { element: null, liste: [], rang: 0, signature: null, suspendue: false };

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

    /* --- L'appel qui s'entend -------------------------------------------
     *
     * Le carillon est SYNTHÉTISÉ : deux notes courtes fabriquées par
     * l'oscillateur du navigateur. Aucun fichier, aucune oeuvre, donc aucune
     * redevance — un signal d'appel n'est pas de la musique d'ambiance.
     *
     * ⚠️ Un navigateur refuse de jouer un son tant que personne n'a touché la
     * page. Sur un écran de salle d'attente, personne ne la touche jamais. On
     * le dit plutôt que de laisser croire que le son marche.
     */

    function contexteAudio() {
        if (audio) { return audio; }
        var Fabrique = window.AudioContext || window.webkitAudioContext;
        if (!Fabrique) { return null; }
        try { audio = new Fabrique(); } catch (e) { return null; }
        return audio;
    }

    function carillonner() {
        var ctx = contexteAudio();
        if (!ctx || ctx.state === "suspended") { return false; }
        [0, 0.18].forEach(function (retard, rang) {
            var oscillateur = ctx.createOscillator();
            var gain = ctx.createGain();
            oscillateur.type = "sine";
            oscillateur.frequency.value = rang === 0 ? 880 : 1174;
            gain.gain.setValueAtTime(0.0001, ctx.currentTime + retard);
            gain.gain.exponentialRampToValueAtTime(0.25, ctx.currentTime + retard + 0.02);
            gain.gain.exponentialRampToValueAtTime(0.0001, ctx.currentTime + retard + 0.16);
            oscillateur.connect(gain);
            gain.connect(ctx.destination);
            oscillateur.start(ctx.currentTime + retard);
            oscillateur.stop(ctx.currentTime + retard + 0.18);
        });
        return true;
    }

    /* --- Baisser le son pendant l'appel ----------------------------------
     *
     * Une piste d'ambiance ou une vidéo sonore couvrirait le carillon et la
     * voix : on les baisse le temps de l'appel, puis on les remonte. Un
     * compteur plutôt qu'un drapeau : deux appels qui se chevauchent ne
     * remontent le son qu'une fois le DERNIER terminé.
     */

    function appliquerVolume() {
        var volume = baisses > 0 ? VOLUME_BAS : VOLUME_NORMAL;
        if (ambiance.element) { ambiance.element.volume = volume; }
        if (videoCourante) { videoCourante.volume = volume; }
    }

    function baisser(garde) {
        // Rend la fonction qui remonte le son. Elle ne compte qu'une fois, et
        // la minuterie de garde la déclenche si la fin n'arrive jamais (une
        // voix de synthèse qui ne signale pas `end` sur certains navigateurs).
        var relache = false;
        baisses += 1;
        appliquerVolume();
        var remonter = function () {
            if (relache) { return; }
            relache = true;
            baisses = Math.max(0, baisses - 1);
            appliquerVolume();
        };
        window.setTimeout(remonter, garde);
        return remonter;
    }

    function prononcer(etat, appel) {
        if (!window.speechSynthesis) { return; }
        var phrase = new SpeechSynthesisUtterance(
            etat.mots.appel + " " + appel.etiquette + (appel.poste ? ", " + appel.poste : "")
        );
        phrase.lang = document.documentElement.lang || "fr-CA";
        phrase.rate = 0.9;
        var remonter = baisser(15000);
        phrase.onend = remonter;
        phrase.onerror = remonter;
        try { window.speechSynthesis.speak(phrase); } catch (e) { remonter(); }
    }

    /* --- L'ambiance ------------------------------------------------------
     *
     * Les pistes d'ambiance jouent en boucle, à part de la rotation d'images.
     * Le serveur n'en envoie QUE si la salle autorise le son et qu'elle est
     * ouverte : une liste vide coupe la piste en cours, c'est tout.
     */

    function lecteurAmbiance() {
        if (ambiance.element) { return ambiance.element; }
        var lecteur = document.createElement("audio");
        // Rien ne se télécharge avant de jouer : un écran que personne ne
        // touche ne tire pas ses pistes toute la journée pour rien.
        lecteur.preload = "none";
        lecteur.addEventListener("ended", pisteSuivante);
        lecteur.addEventListener("error", function () {
            // Une piste illisible ne fige pas l'ambiance : on passe à la
            // suivante. 🔴 Seule dans sa liste, elle se RECHARGE (sinon
            // `play()` sur un élément en erreur ne refait jamais rien), mais
            // pas toutes les deux secondes : une piste cassée ne doit pas
            // marteler le serveur toute la journée.
            window.setTimeout(pisteSuivante, ambiance.liste.length > 1 ? 2000 : 30000);
        });
        racine.appendChild(lecteur);
        ambiance.element = lecteur;
        appliquerVolume();
        return lecteur;
    }

    function jouerPiste() {
        if (!ambiance.liste.length) { return; }
        var piste = ambiance.liste[ambiance.rang % ambiance.liste.length];
        var src = adresseSure(piste.src);
        if (!src) { return; }
        var lecteur = lecteurAmbiance();
        if (lecteur.getAttribute("src") !== src) {
            lecteur.src = src;
        } else if (lecteur.error) {
            lecteur.load();
        }
        if (!sonDeverrouille || ambiance.suspendue) { return; }
        var essai = lecteur.play();
        if (essai && essai.catch) { essai.catch(function () { /* geste manquant */ }); }
    }

    function pisteSuivante() {
        if (!ambiance.liste.length) { return; }
        ambiance.rang = (ambiance.rang + 1) % ambiance.liste.length;
        jouerPiste();
    }

    function couperAmbiance() {
        if (!ambiance.element) { return; }
        ambiance.element.pause();
        ambiance.element.removeAttribute("src");
        ambiance.element.load();
    }

    function suspendreAmbiance(oui) {
        // Une vidéo sonore passe : l'ambiance se tait, puis reprend.
        ambiance.suspendue = oui;
        if (!ambiance.element) { return; }
        if (oui) { ambiance.element.pause(); } else { jouerPiste(); }
    }

    function poserAmbiance(etat) {
        var liste = etat.ambiance || [];
        var signature = JSON.stringify(liste.map(function (p) { return p.src; }));
        if (signature === ambiance.signature) { return; }
        ambiance.signature = signature;
        ambiance.liste = liste;
        ambiance.rang = 0;
        if (!liste.length) { couperAmbiance(); return; }
        jouerPiste();
    }

    function poserInvite(etat) {
        // « Touchez l'écran pour activer le son » : tant que personne n'a
        // touché l'écran ET qu'il y a du son à faire entendre (ou qu'un
        // carillon vient d'échouer). Un écran sans son ne demande rien.
        var mot = champ("son");
        if (!mot) { return; }
        var requis = etat.son_autorise && (
            (etat.ambiance || []).length
            || etat.medias.some(function (m) { return m.son; })
        );
        // Un carillon qui échoue se dit, même après un premier geste.
        mot.textContent = ((!sonDeverrouille && requis) || carillonEchoue) ? etat.mots.son : "";
    }

    var GESTES = ["pointerup", "touchend", "click", "keydown"];

    function armerLeGeste() {
        GESTES.forEach(function (nom) { document.addEventListener(nom, reveillerLeSon); });
    }

    function reveillerLeSon() {
        if (sonDeverrouille && !carillonEchoue) { return; }
        // 🔴 Au toucher, la page n'est ACTIVÉE qu'au relâchement : sur
        // `pointerdown`, le navigateur refusait encore le son, et l'écran se
        // croyait pourtant déverrouillé. On n'accepte qu'un geste qui a vraiment activé la page.
        if (navigator.userActivation && !navigator.userActivation.isActive) { return; }
        var ctx = contexteAudio();
        if (ctx && ctx.state === "suspended") { ctx.resume(); }
        sonDeverrouille = true;
        carillonEchoue = false;
        GESTES.forEach(function (nom) { document.removeEventListener(nom, reveillerLeSon); });
        var mot = champ("son");
        if (mot) { mot.textContent = ""; }
        if (videoCourante && videoCourante.dataset.son && sonPermis) {
            videoCourante.muted = false;
            suspendreAmbiance(true);
        } else {
            jouerPiste();
        }
    }

    armerLeGeste();

    /* --- L'appel en cours et la suite ----------------------------------- */

    function poserAppels(etat) {
        var zone = champ("appels");
        vider(zone);
        zone.appendChild(element("p", "bf-attente-titre", etat.mots.appel));
        if (!etat.appels.length) {
            zone.appendChild(element("div", "bf-attente-vide", etat.mots.vide));
            premierTourFait = true;
            return;
        }
        var neuf = etat.appels[0] && etat.appels[0].etiquette !== dernierAppel;
        etat.appels.forEach(function (appel, rang) {
            var classe = "bf-attente-carte" + (rang === 0 ? " est-premiere" : "");
            if (rang === 0 && neuf && premierTourFait) { classe += " est-neuve"; }
            var carte = element("div", classe);
            carte.appendChild(element("span", "bf-attente-etiquette", appel.etiquette));
            if (appel.poste) {
                carte.appendChild(element("span", "bf-attente-poste", appel.poste));
            }
            zone.appendChild(carte);
        });

        if (neuf) {
            // ⚠️ Au premier tour, un écran qui vient de s'ouvrir ne doit pas
            // carillonner pour un appel déjà passé.
            if (premierTourFait) {
                if (etat.carillon) {
                    var remonter = baisser(600);
                    var joue = carillonner();
                    if (!joue) { remonter(); }
                    carillonEchoue = !joue;
                    // Le contexte audio a été suspendu : un nouveau geste le reprendra.
                    if (!joue) { armerLeGeste(); }
                    var mot = champ("son");
                    if (mot) { mot.textContent = joue ? "" : etat.mots.son; }
                }
                if (etat.voix) { prononcer(etat, etat.appels[0]); }
            }
            dernierAppel = etat.appels[0].etiquette;
        }
        premierTourFait = true;
    }

    function poserSuite(etat) {
        var zone = champ("suite");
        vider(zone);
        if (!etat.suite.length) { return; }
        zone.appendChild(element("p", "bf-attente-titre", etat.mots.suite));
        var liste = element("ul", "bf-attente-suite-liste");
        etat.suite.forEach(function (etiquette) {
            liste.appendChild(element("li", null, etiquette));
        });
        zone.appendChild(liste);
    }

    /* --- L'attente ------------------------------------------------------ */

    function poserAttente(etat) {
        var zone = champ("attente");
        vider(zone);
        if (!etat.attente.affichee) { return; }
        zone.appendChild(element("p", "bf-attente-titre", etat.mots.attente));
        var boite = element("div", "bf-attente-estimation-boite");
        var duree = element(
            "span",
            "bf-attente-duree" + (etat.attente.connue ? "" : " est-inconnue"),
            etat.attente.texte
        );
        boite.appendChild(duree);
        var note = etat.attente.note || "";
        if (etat.en_attente) {
            note = (note ? note + " " : "") + etat.en_attente + " " + etat.mots.personnes + ".";
        }
        if (note) { boite.appendChild(element("span", "bf-attente-note", note)); }
        zone.appendChild(boite);
    }

    /* --- Le média ------------------------------------------------------- */

    function adresseSure(url) {
        // Une adresse de média vient d'une configuration interne, mais
        // `javascript:` dans un `src` reste `javascript:`.
        if (!url) { return null; }
        if (url.charAt(0) === "/") { return url; }
        return /^https?:\/\//i.test(url) ? url : null;
    }

    function noeudMedia(media) {
        var src = adresseSure(media.src);
        if (media.type === "texte") {
            return element("div", "bf-attente-media-texte", media.texte);
        }
        if (media.type === "image" && src) {
            var img = document.createElement("img");
            img.src = src;
            img.alt = media.titre || "";
            return img;
        }
        if (media.type === "video" && src) {
            var video = document.createElement("video");
            video.src = src;
            video.autoplay = true;
            // Le son ne part JAMAIS tout seul : la salle l'autorise, le média
            // le déclare (le serveur met alors `son`), ET quelqu'un a touché
            // l'écran une fois — un navigateur refuse de toute façon de lancer
            // une vidéo sonore sans geste.
            video.muted = !(media.son && sonDeverrouille && sonPermis);
            if (media.son) { video.dataset.son = "1"; }
            video.playsInline = true;
            video.controls = false;
            return video;
        }
        if (media.type === "page" && src) {
            var cadre = document.createElement("iframe");
            cadre.src = src;
            cadre.setAttribute("referrerpolicy", "no-referrer");
            // ⚠️ PAS de `allow-same-origin` avec `allow-scripts` : les deux
            // ensemble annulent le bac à sable, et une page de même origine
            // que l'Odoo pourrait alors toucher la session de qui regarde.
            cadre.setAttribute("sandbox", "allow-scripts");
            cadre.setAttribute("title", media.titre || "");
            return cadre;
        }
        return null;
    }

    /* --- Le jeu entre les vidéos ---------------------------------------- */

    // La manche que chaque jeu jouera à son prochain passage, sous la clé que
    // le serveur donne au jeu (à défaut, son titre). Le curseur survit
    // à une reconstruction de la rotation, donc un jeu qui revient reprend la
    // suite au lieu de reposer toujours ses premières questions.
    var curseursJeu = {};

    function libelleGenre(genre, motsJeu) {
        if (genre === "opinion") { return (motsJeu && motsJeu.opinion) || "Votre avis"; }
        if (genre === "vrai_faux") { return dernierMots.jeu_vrai_faux || "Vrai ou faux ?"; }
        if (genre === "devinette") { return dernierMots.jeu_devinette || "Devinette"; }
        return dernierMots.jeu_quiz || "Quiz";
    }

    /* Une carte qui déborde de sa zone se resserre, par paliers, du moins
     * coûteux au plus coûteux : texte plus petit, puis (à la révélation) les
     * mauvais choix s'effacent, puis l'explication se coupe à deux lignes.
     * Mesuré à l'essai : une question de 200 caractères et quatre choix de 80
     * ne tenaient pas dans la zone du dessous à 1920 px. */
    function deborde(carte) {
        return carte.scrollHeight > carte.clientHeight + 1;
    }

    function ajuster(carte, revelee) {
        var paliers = revelee ? ["est-serree", "sans-mauvaises", "explication-courte"] : ["est-serree"];
        for (var i = 0; i < paliers.length && deborde(carte); i++) {
            carte.classList.add(paliers[i]);
        }
    }

    /* Joue `par_passage` manches, puis appelle `fin`. Rend faux s'il n'y a
     * rien à jouer, pour que la rotation passe au suivant.
     *
     * Chaque attente passe par `minuterieMedia` : quand la liste des médias
     * change, `poserMedia` l'annule, et le jeu s'arrête net au lieu de
     * continuer à écrire dans une zone qui joue déjà autre chose. */
    function joueJeu(media, zone, fin) {
        var jeu = media.jeu || {};
        var manches = jeu.manches || [];
        if (!manches.length) { return false; }
        var parPassage = Math.max(1, Math.min(jeu.par_passage || 1, manches.length));
        var questionMs = Math.max(jeu.question_s || 15, 3) * 1000;
        var reponseMs = Math.max(jeu.reponse_s || 8, 2) * 1000;
        var cle = jeu.cle || media.titre || "";
        var depart = (curseursJeu[cle] || 0) % manches.length;
        var jouees = 0;
        // Quand on répond depuis son billet : L'écran ouvre la
        // manche au serveur, lit la répartition d'une opinion, puis le
        // palmarès. Sans le pont qui répond, `repondre` est faux et rien de
        // cela ne part.
        var repondre = !!jeu.repondre;
        var motsJeu = jeu.mots || {};
        var generation = generationMedia;

        function vivant() { return generation === generationMedia; }

        // Toute demande abandonne passé un délai (4 s d'office) : un palmarès
        // qui ne revient pas figeait sinon la zone média.
        function demander(adresse, options, delaiMs) {
            var delai = new Promise(function (_ok, refus) {
                window.setTimeout(function () { refus(new Error("délai")); }, delaiMs || 4000);
            });
            return Promise.race([fetch(adresse, Object.assign({
                credentials: "same-origin",
                headers: { "Accept": "application/json", "Content-Type": "application/json" },
            }, options || {})).then(function (r) {
                if (!r.ok) { throw new Error("jeu " + r.status); }
                return r.json();
            }), delai]);
        }

        function palmares() {
            if (!repondre || !jeu.palmares) { fin(); return; }
            demander("/attente/" + encodeURIComponent(jeton) + "/jeu/palmares")
                .then(function (etat) {
                    if (!vivant()) { return; }
                    var rangs = (etat && etat.rangs) || [];
                    if (!rangs.length) { fin(); return; }
                    var carte = element("div", "bf-attente-jeu bf-attente-jeu-palmares");
                    var tete = element("div", "bf-attente-jeu-tete");
                    tete.appendChild(element("span", "bf-attente-jeu-genre", motsJeu.palmares || "Palmarès"));
                    carte.appendChild(tete);
                    var liste = element("ol", "bf-attente-jeu-rangs");
                    rangs.forEach(function (rang) {
                        var li = element("li");
                        li.appendChild(element("span", "bf-attente-jeu-rangs-billet", rang.etiquette));
                        li.appendChild(element("span", "bf-attente-jeu-rangs-points",
                            rang.points + " " + (motsJeu.bonnes || "")));
                        liste.appendChild(li);
                    });
                    carte.appendChild(liste);
                    vider(zone);
                    zone.appendChild(carte);
                    ajuster(carte, false);
                    minuterieMedia = window.setTimeout(fin, reponseMs);
                })
                .catch(function () { if (vivant()) { fin(); } });
        }

        function manche() {
            if (!vivant()) { return; }
            if (jouees >= parPassage) { palmares(); return; }
            var m = manches[(depart + jouees) % manches.length];
            jouees += 1;
            // Avancé manche par manche, pas au début du passage : si la liste
            // change en plein jeu, le passage suivant reprend à la manche
            // interrompue au lieu de sauter les questions restantes.
            curseursJeu[cle] = (depart + jouees) % manches.length;
            var genre = m.genre || "quiz";
            var bonnes = m.bonne || [];
            var lesChoix = m.choix || [];
            // La manche ouverte au serveur ; on n'attend pas sa réponse pour
            // jouer : un réseau lent ne retient pas l'écran.
            var idManche = null;
            // 🔴 La fin de la manche côté SERVEUR : l'écran ne révèle pas la
            // réponse avant, sinon on répondait encore en la voyant.
            var finServeur = null;
            var ouverture = false;
            if (repondre && typeof m.n === "number") {
                ouverture = true;
                // ⚠️ Pas 4 s ici : un serveur lent crée la manche APRÈS que l'écran
                // a abandonné, et les téléphones y répondaient pendant que l'écran
                // montrait déjà la réponse (mesuré à l'essai). On attend aussi
                // longtemps qu'une manche peut durer.
                demander("/attente/" + encodeURIComponent(jeton) + "/jeu/ouvrir", {
                    method: "POST",
                    body: JSON.stringify({ cle: jeu.cle, n: m.n, question: m.question }),
                }, ATTENTE_OUVERTURE_MS).then(function (etat) {
                    idManche = etat && etat.manche;
                    if (idManche) { finServeur = Date.now() + (etat.reste_ms || 0); }
                }).catch(function () { /* le jeu joue quand même, sans réponses */ })
                  .then(function () { ouverture = false; });
            }
            var attendue = 0;
            function reveleQuandClose() {
                if (!vivant()) { return; }
                // L'ouverture n'a pas encore répondu : on l'attend (au plus le
                // délai de la demande elle-même).
                if (ouverture && attendue < ATTENTE_OUVERTURE_MS) {
                    attendue += 250;
                    minuterieMedia = window.setTimeout(reveleQuandClose, 250);
                    return;
                }
                var reste = finServeur ? finServeur - Date.now() + 250 : 0;
                if (reste > 0) {
                    minuterieMedia = window.setTimeout(reveleQuandClose, reste);
                    return;
                }
                revele();
            }

            var carte = element("div", "bf-attente-jeu bf-attente-jeu-" + genre);
            var tete = element("div", "bf-attente-jeu-tete");
            tete.appendChild(element("span", "bf-attente-jeu-genre", libelleGenre(genre, motsJeu)));
            if (parPassage > 1) {
                tete.appendChild(element("span", "bf-attente-jeu-rang", jouees + " / " + parPassage));
            }
            carte.appendChild(tete);
            carte.appendChild(element("p", "bf-attente-jeu-question", m.question));
            var corps = element("div", "bf-attente-jeu-corps");
            carte.appendChild(corps);
            if (repondre && motsJeu.repondre) {
                carte.appendChild(element("p", "bf-attente-jeu-invite", motsJeu.repondre));
            }

            // Une devinette ne montre pas ses choix : elle se devine aux
            // indices, et seule la bonne réponse paraît à la fin.
            var noeudsChoix = [];
            if (genre !== "devinette" && lesChoix.length) {
                var liste = element("ol", "bf-attente-jeu-choix");
                lesChoix.forEach(function (texte, rang) {
                    var li = element("li", null, texte);
                    li.dataset.lettre = String.fromCharCode(65 + rang);
                    noeudsChoix.push(li);
                    liste.appendChild(li);
                });
                corps.appendChild(liste);
            }
            var indices = genre === "devinette" ? (m.indices || []) : [];
            var listeIndices = null;
            if (indices.length) {
                listeIndices = element("ol", "bf-attente-jeu-indices");
                corps.appendChild(listeIndices);
            }
            var pasIndice = indices.length ? Math.max(questionMs / indices.length, 3000) : 0;
            var dureeQuestion = indices.length ? pasIndice * indices.length : questionMs;

            // Le compte à rebours : une barre qui se vide sur la durée de la
            // question. Elle part pleine, puis la transition la vide.
            var barre = element("div", "bf-attente-jeu-temps");
            var plein = element("span", "bf-attente-jeu-temps-plein");
            barre.appendChild(plein);
            carte.appendChild(barre);

            vider(zone);
            zone.appendChild(carte);
            ajuster(carte, false);
            plein.style.transitionDuration = dureeQuestion + "ms";
            void plein.offsetWidth;
            plein.style.width = "0%";

            function revele() {
                carte.classList.add("est-revelee");
                if (genre === "opinion") {
                    // Pas de bonne réponse : la répartition, à partir de trois
                    // votes (le serveur en décide), sinon un merci.
                    if (idManche) {
                        demander("/attente/" + encodeURIComponent(jeton) + "/jeu/resultat/" + idManche)
                            .then(function (res) {
                                if (!vivant() || !carte.isConnected) { return; }
                                if (res && res.repartition) {
                                    noeudsChoix.forEach(function (li, rang) {
                                        li.appendChild(element("span", "bf-attente-jeu-pct",
                                            res.repartition[rang] + " %"));
                                    });
                                } else if (res && res.merci && motsJeu.merci) {
                                    corps.appendChild(element("p", "bf-attente-jeu-explication", motsJeu.merci));
                                }
                                ajuster(carte, true);
                            })
                            .catch(function () { /* rien de plus à montrer */ });
                    }
                    if (m.explication) {
                        corps.appendChild(element("p", "bf-attente-jeu-explication", m.explication));
                    }
                    ajuster(carte, false);
                    minuterieMedia = window.setTimeout(manche, reponseMs);
                    return;
                }
                noeudsChoix.forEach(function (li, rang) {
                    li.classList.add(bonnes.indexOf(rang) >= 0 ? "est-bonne" : "est-mauvaise");
                });
                if (genre === "devinette") {
                    // La réponse remplace les indices : dans la zone basse
                    // d'un téléviseur, les deux ensemble sortiraient du cadre.
                    if (listeIndices && listeIndices.parentNode) {
                        listeIndices.parentNode.removeChild(listeIndices);
                    }
                    var mots = bonnes.map(function (rang) { return lesChoix[rang]; })
                        .filter(function (mot) { return !!mot; });
                    var reponse = element("p", "bf-attente-jeu-reponse");
                    reponse.appendChild(element("span", "bf-attente-jeu-reponse-mot",
                        (dernierMots.jeu_reponse || "Réponse") + " : "));
                    reponse.appendChild(document.createTextNode(mots.join(" · ")));
                    corps.appendChild(reponse);
                }
                // Sous les choix, pas au pied de la carte : lue avec la réponse.
                if (m.explication) {
                    corps.appendChild(element("p", "bf-attente-jeu-explication", m.explication));
                }
                ajuster(carte, true);
                minuterieMedia = window.setTimeout(manche, reponseMs);
            }

            var rangIndice = 0;
            function indiceSuivant() {
                if (rangIndice >= indices.length) { reveleQuandClose(); return; }
                listeIndices.appendChild(element("li", null, indices[rangIndice]));
                rangIndice += 1;
                // Dans une zone basse, cinq longs indices ne tiennent pas : les
                // plus anciens cèdent la place, le dernier reste toujours lu
                // (mesuré à l'essai, 1920 et 1024 px, zone du dessous).
                while (listeIndices.children.length > 1
                       && carte.scrollHeight > carte.clientHeight + 1) {
                    listeIndices.removeChild(listeIndices.firstChild);
                }
                minuterieMedia = window.setTimeout(indiceSuivant, pasIndice);
            }

            if (indices.length) {
                indiceSuivant();
            } else {
                minuterieMedia = window.setTimeout(reveleQuandClose, questionMs);
            }
        }

        manche();
        return true;
    }

    function joueMedia(medias, index) {
        var zone = champ("media");
        if (!zone || !medias.length) { return; }
        var media = medias[index % medias.length];
        if (media.type === "jeu") {
            vider(zone);
            var auSuivant = function () { joueMedia(medias, index + 1); };
            if (!joueJeu(media, zone, auSuivant)) {
                minuterieMedia = window.setTimeout(auSuivant, 1000);
            }
            return;
        }
        var noeud = noeudMedia(media);
        vider(zone);
        if (!noeud) {
            // Un média illisible ne fige pas la rotation : on passe au suivant.
            minuterieMedia = window.setTimeout(function () {
                joueMedia(medias, index + 1);
            }, 1000);
            return;
        }
        zone.appendChild(noeud);
        var parti = false;
        var suivant = function () {
            if (parti) { return; }
            parti = true;
            if (noeud === videoCourante) {
                videoCourante = null;
                suspendreAmbiance(false);
            }
            joueMedia(medias, index + 1);
        };
        if (noeud.tagName === "VIDEO") {
            videoCourante = noeud;
            appliquerVolume();
            if (!noeud.muted) {
                suspendreAmbiance(true);
                var essai = noeud.play();
                if (essai && essai.catch) {
                    // Refusée avec le son : elle joue muette plutôt que pas du
                    // tout, et l'ambiance reprend (sinon : silence jusqu'à la
                    // fin de la vidéo).
                    essai.catch(function () {
                        noeud.muted = true;
                        noeud.play();
                        if (noeud === videoCourante) { suspendreAmbiance(false); }
                    });
                }
            }
            noeud.addEventListener("ended", suivant, { once: true });
            noeud.addEventListener("error", suivant, { once: true });
            // Une vidéo qui ne démarre pas ne doit pas retenir l'écran : la
            // durée déclarée sert alors de garde-fou, avec un peu de marge.
            minuterieMedia = window.setTimeout(suivant, Math.max(media.duree, 5) * 1000 * 4);
            return;
        }
        minuterieMedia = window.setTimeout(suivant, Math.max(media.duree, 1) * 1000);
    }

    function poserMedia(etat) {
        var grille = champ("grille");
        if (grille) { grille.dataset.zone = etat.zone; }
        var signature = JSON.stringify(etat.medias.map(function (m) {
            // Le jeu entier entre dans la signature : une question corrigée
            // au bureau doit atteindre l'écran au sondage suivant.
            return [m.type, m.src, m.texte, m.duree, m.son, m.jeu || null];
        }));
        if (signature === signatureMedia) { return; }
        // ⚠️ On ne reconstruit la rotation QUE si la liste a changé. Sans ce
        // garde-fou, chaque sondage remettrait la première image à l'écran et
        // aucune autre ne serait jamais vue.
        signatureMedia = signature;
        generationMedia += 1;
        if (minuterieMedia) { window.clearTimeout(minuterieMedia); }
        if (videoCourante) {
            videoCourante = null;
            suspendreAmbiance(false);
        }
        vider(champ("media"));
        if (etat.medias.length && etat.zone !== "aucune") {
            joueMedia(etat.medias, 0);
        }
    }

    /* --- La porte et le billet ------------------------------------------ */

    function poserPorte(etat) {
        var zone = champ("porte");
        if (!zone) { return; }
        racine.classList.toggle("bf-attente-fermee", !etat.ouverte);
        if (!etat.ouverte) {
            zone.textContent = etat.mots.ferme;
        } else if (etat.fermeture) {
            zone.textContent = etat.mots.ferme_a + " " + etat.fermeture;
        } else {
            zone.textContent = "";
        }
    }

    function poserQr(etat) {
        var zone = champ("qr");
        if (!zone || etat.qr === signatureQr) { return; }
        signatureQr = etat.qr;
        vider(zone);
        if (!etat.qr) { return; }
        var image = document.createElement("img");
        image.src = etat.qr;
        image.alt = etat.mots.billet;
        zone.appendChild(image);
        zone.appendChild(element("span", "bf-attente-billet-mot", etat.mots.billet));
    }

    /* --- Le tour complet ------------------------------------------------ */

    function poser(etat) {
        dernierMots = etat.mots || {};
        sonPermis = !!etat.son_autorise;
        champ("salle").textContent = etat.salle;
        champ("heure").textContent = etat.heure;
        champ("message").textContent = etat.message || "";
        poserAppels(etat);
        poserSuite(etat);
        poserAttente(etat);
        poserPorte(etat);
        poserQr(etat);
        poserMedia(etat);
        poserAmbiance(etat);
        poserInvite(etat);
    }

    function avouerLaPerte() {
        pertes += 1;
        if (pertes < PERTES_AVANT_AVEU) { return; }
        // Un écran figé sur un vieil état a l'air juste. Il faut qu'il ait
        // l'air en panne, sinon quelqu'un attend sur un chiffre périmé.
        racine.classList.add("est-perdue");
        // 🔴 Le serveur ne répond plus : l'écran ne sait plus si la salle est
        // ouverte ni si le son y est permis. On coupe l'ambiance et on remet
        // la vidéo en muet, plutôt que de boucler toute la nuit sur une piste
        // déjà en mémoire.
        ambiance.signature = null;
        ambiance.liste = [];
        couperAmbiance();
        sonPermis = false;
        if (videoCourante) { videoCourante.muted = true; }
        var lien = champ("lien");
        // Le mot suit la langue de la salle comme tous les autres : un écran
        // réglé en anglais n'avoue pas sa panne en français.
        if (lien) { lien.textContent = dernierMots.hors_ligne || "Offline"; }
    }

    // La version des ressources que cette page a chargées. Un téléviseur reste
    // ouvert des semaines : après une mise à jour du module, il jouerait sinon
    // le nouvel état avec l'ancien lecteur (des opinions affichées en quiz,
    // toutes marquées fausses). Il se recharge.
    var versionChargee = null;

    function sonder() {
        fetch("/attente/" + encodeURIComponent(jeton) + "/etat", {
            credentials: "same-origin",
            headers: { "Accept": "application/json" },
        }).then(function (reponse) {
            if (!reponse.ok) { throw new Error("état " + reponse.status); }
            return reponse.json();
        }).then(function (etat) {
            pertes = 0;
            racine.classList.remove("est-perdue");
            var lien = champ("lien");
            if (lien) { lien.textContent = ""; }
            if (etat.version) {
                if (versionChargee === null) {
                    versionChargee = etat.version;
                } else if (etat.version !== versionChargee) {
                    window.location.reload();
                    return;
                }
            }
            poser(etat);
        }).catch(function () {
            avouerLaPerte();
        });
    }

    sonder();
    window.setInterval(sonder, SONDAGE_MS);
})();
