/** @odoo-module **/
/*
 * La file d'écoute, sans la balise audio.
 *
 * `creerLecteur` reçoit tout ce qui touche au navigateur (l'élément audio, le
 * stockage de l'onglet, le canal entre onglets, la session média du système) :
 * le service lui passe les vrais, les essais lui passent des doublures. Toute
 * la logique de la file vit ici et s'éprouve sans jouer un seul son.
 *
 * Trois règles tiennent le reste :
 *
 * 1. Le lecteur ne joue que des adresses de CETTE instance, sous des préfixes
 *    connus (`PREFIXES`). Une adresse étrangère ferait partir le navigateur de
 *    la personne vers un tiers, avec son adresse IP, sans qu'elle le voie. Un
 *    pont (Nextcloud, Jellyfin) ajoute son préfixe ; rien d'autre n'entre.
 * 2. La file survit à un rechargement de la page, pas à la fermeture de
 *    l'onglet : elle vit dans `sessionStorage`, sous une clé qui nomme la base
 *    et l'usager. Après un rechargement, rien ne rejoue tout seul (le
 *    navigateur refuse le son sans geste) : la file attend un clic.
 * 3. Un seul onglet joue à la fois : celui qui démarre le dit aux autres, qui
 *    se mettent en pause.
 *
 * Une piste peut porter sa RÉFÉRENCE (`{source, …}`, voir
 * models/media_reference.py) : c'est elle qu'on partage, jamais l'adresse, qui
 * est propre à la personne. `ecouterReferences` les fait résoudre par le
 * serveur, sous les droits de qui écoute.
 */
import { reactive } from "@odoo/owl";

export const PREFIXES = ["/web/content/"];
export const MAX_PISTES = 200;
export const MAX_OCTETS_REFERENCE = 1024;
const SOURCE = /^[a-z]{1,20}$/;
const ENREGISTRER_TOUTES_LES_MS = 5000;
const RECOMMENCER_APRES_S = 3;
// Un épisode garde sa position au serveur, au plus une fois par tranche de 15 s (et à la pause, à la fin).
export const GARDER_TOUTES_LES_MS = 15000;

function repriseValable(reprise) {
    return Number.isFinite(reprise) && reprise > 0 ? reprise : 0;
}

/** Le chemin relatif d'une adresse de cette instance sous un préfixe connu, sinon null. */
export function adresseLocale(adresse, origine = window.location.origin) {
    if (typeof adresse !== "string" || !adresse.trim()) {
        return null;
    }
    let u;
    try {
        u = new URL(adresse, origine);
    } catch {
        return null;
    }
    if (u.origin !== origine || u.username || u.password) {
        return null;
    }
    if (!PREFIXES.some((prefixe) => u.pathname.startsWith(prefixe))) {
        return null;
    }
    return u.pathname + u.search;
}

/** Une copie inerte d'une référence de piste (objet simple, source nommée, petite), sinon null. */
export function referencePropre(ref) {
    if (!ref || typeof ref !== "object" || Array.isArray(ref)
            || typeof ref.source !== "string" || !SOURCE.test(ref.source)) {
        return null;
    }
    let texte;
    try {
        texte = JSON.stringify(ref);
    } catch {
        return null;
    }
    if (!texte || texte.length > MAX_OCTETS_REFERENCE) {
        return null;
    }
    return JSON.parse(texte);
}

/** Une référence en base64url (sans remplissage), pour un lien ou un témoin. */
export function encoderReference(ref) {
    const propre = referencePropre(ref);
    if (!propre) {
        return null;
    }
    let binaire = "";
    for (const octet of new TextEncoder().encode(JSON.stringify(propre))) {
        binaire += String.fromCharCode(octet);
    }
    return btoa(binaire).replace(/\+/g, "-").replace(/\//g, "_").replace(/=+$/, "");
}

/** L'inverse d'`encoderReference` : une référence propre, sinon null. */
export function decoderReference(texte) {
    if (typeof texte !== "string" || !texte || texte.length > 2048 || !/^[A-Za-z0-9_-]+$/.test(texte)) {
        return null;
    }
    try {
        const binaire = atob(texte.replace(/-/g, "+").replace(/_/g, "/"));
        const octets = Uint8Array.from(binaire, (c) => c.charCodeAt(0));
        return referencePropre(JSON.parse(new TextDecoder("utf-8", { fatal: true }).decode(octets)));
    } catch {
        return null;
    }
}

/** Le lien interne qui met cette piste dans la file de qui clique, sous ses droits. */
export function lienDePartage(ref, origine = window.location.origin) {
    const texte = encoderReference(ref);
    return texte ? `${origine}/bf_media_player/ecouter?r=${texte}` : null;
}

function titrePropre(titre) {
    return String(titre || "").replace(/\s+/g, " ").trim().slice(0, 200);
}

function borne(valeur, min, max) {
    return Math.min(max, Math.max(min, valeur));
}

export function creerLecteur({
    audio, stockage = null, cle = "", canal = null, mediaSession = null, resoudre = null, garder = null,
}) {
    const etat = reactive({
        pistes: [],
        index: -1,
        enLecture: false,
        temps: 0,
        duree: 0,
        volume: 1,
        erreur: false,
        aReprendre: false,
    });
    const onglet = Math.random().toString(36).slice(2);
    // L'index de la piste posée dans l'élément audio (-1 : aucune).
    let chargee = -1;
    let tempsARestaurer = 0;
    let dernierEnregistrement = 0;
    let derniereGarde = 0;

    function enregistrer() {
        if (!stockage) {
            return;
        }
        try {
            if (!etat.pistes.length) {
                stockage.removeItem(cle);
                return;
            }
            const temps = chargee >= 0 ? audio.currentTime || 0 : tempsARestaurer;
            stockage.setItem(cle, JSON.stringify({
                pistes: etat.pistes.map((p) => ({ titre: p.titre, url: p.url, ref: p.ref, reprise: p.reprise || 0 })),
                index: etat.index,
                temps: Math.floor(temps),
                volume: etat.volume,
            }));
        } catch {
            // Stockage plein ou refusé : la file vit quand même dans la page.
        }
    }

    function restaurer() {
        if (!stockage) {
            return;
        }
        let donnees;
        try {
            donnees = JSON.parse(stockage.getItem(cle) || "null");
        } catch {
            return;
        }
        if (!donnees || !Array.isArray(donnees.pistes)) {
            return;
        }
        const pistes = [];
        for (const p of donnees.pistes) {
            const url = adresseLocale(p && p.url);
            if (url && pistes.length < MAX_PISTES && !pistes.some((q) => q.url === url)) {
                pistes.push({
                    titre: titrePropre(p.titre) || url, url, ref: referencePropre(p.ref), erreur: false,
                    reprise: repriseValable(p.reprise),
                });
            }
        }
        if (!pistes.length) {
            return;
        }
        etat.pistes = pistes;
        const index = donnees.index;
        etat.index = Number.isInteger(index) && index >= 0 && index < pistes.length ? index : 0;
        tempsARestaurer = Number.isFinite(donnees.temps) && donnees.temps > 0 ? donnees.temps : 0;
        etat.temps = tempsARestaurer;
        if (Number.isFinite(donnees.volume)) {
            etat.volume = borne(donnees.volume, 0, 1);
        }
        audio.volume = etat.volume;
        etat.aReprendre = true;
    }

    function majSessionMedia() {
        const piste = etat.pistes[etat.index];
        if (!mediaSession || !piste) {
            return;
        }
        try {
            mediaSession.metadata = globalThis.MediaMetadata
                ? new globalThis.MediaMetadata({ title: piste.titre })
                : null;
        } catch {
            // Session média absente ou refusée : sans conséquence.
        }
    }

    function decharger() {
        audio.pause();
        audio.removeAttribute("src");
        audio.load();
        chargee = -1;
    }

    function charger(i, depuis = 0) {
        etat.index = i;
        etat.erreur = false;
        etat.temps = depuis;
        etat.duree = 0;
        tempsARestaurer = depuis;
        audio.src = etat.pistes[i].url;
        chargee = i;
        majSessionMedia();
    }

    async function jouer() {
        const piste = etat.pistes[etat.index];
        if (!piste) {
            return;
        }
        if (chargee !== etat.index) {
            charger(etat.index, tempsARestaurer);
        }
        etat.aReprendre = false;
        if (canal) {
            canal.postMessage({ type: "joue", onglet });
        }
        try {
            await audio.play();
        } catch (erreur) {
            // AbortError : une autre piste a été posée pendant le démarrage.
            if (!erreur || erreur.name !== "AbortError") {
                etat.enLecture = false;
            }
        }
    }

    /**
     * Un épisode de balado garde sa position AU SERVEUR (on reprend sur un autre
     * poste). Les autres pistes, non : leur écoute ne regarde que l'onglet.
     */
    function garderPosition(fini = false) {
        const piste = etat.pistes[chargee];
        if (!garder || !piste || !piste.ref || piste.ref.source !== "episode") {
            return;
        }
        // 🔴 Lus MAINTENANT : la garde part au tour suivant, quand `charger` a déjà remis la durée
        // à zéro pour la piste d'après.
        const temps = audio.currentTime || 0;
        const duree = etat.duree || 0;
        const ref = piste.ref;
        // Une piste arrivée au bout est terminée, même gardée au passage à la suivante.
        fini = fini || audio.ended;
        piste.reprise = fini ? 0 : temps;
        derniereGarde = Date.now();
        Promise.resolve()
            .then(() => garder(ref, temps, duree, fini))
            .catch(() => {
                // Hors ligne, session expirée : la position de l'onglet suffit jusqu'à la prochaine.
            });
    }

    function jouerPiste(i) {
        if (!Number.isInteger(i) || i < 0 || i >= etat.pistes.length) {
            return;
        }
        if (chargee >= 0 && chargee !== i) {
            garderPosition();
        }
        charger(i, etat.pistes[i].reprise || 0);
        enregistrer();
        return jouer();
    }

    function ajouter({ titre, url, ref, reprise } = {}, { lancer = true } = {}) {
        const adresse = adresseLocale(url);
        if (!adresse) {
            return false;
        }
        let i = etat.pistes.findIndex((p) => p.url === adresse);
        if (i < 0) {
            if (etat.pistes.length >= MAX_PISTES) {
                return false;
            }
            etat.pistes.push({
                titre: titrePropre(titre) || adresse, url: adresse, ref: referencePropre(ref), erreur: false,
                reprise: repriseValable(reprise),
            });
            i = etat.pistes.length - 1;
        } else if (!etat.pistes[i].ref) {
            etat.pistes[i].ref = referencePropre(ref);
        }
        if (lancer) {
            jouerPiste(i);
        } else {
            if (etat.index < 0) {
                etat.index = i;
            }
            enregistrer();
        }
        return true;
    }

    /**
     * Faire résoudre des références par le serveur, puis les mettre dans la file
     * (la première jouée si `lancer`). Rend le nombre de pistes ajoutées et
     * refusées : une référence que la personne ne peut pas ouvrir revient vide.
     */
    async function ecouterReferences(references, { lancer = true } = {}) {
        const propres = (Array.isArray(references) ? references : [])
            .map(referencePropre).filter(Boolean).slice(0, MAX_PISTES);
        if (!resoudre || !propres.length) {
            return { ajoutees: 0, refusees: propres.length, index: -1 };
        }
        const pistes = await resoudre(propres);
        let ajoutees = 0;
        let index = -1;
        for (const piste of Array.isArray(pistes) ? pistes : []) {
            if (piste && ajouter(piste, { lancer: lancer && !ajoutees })) {
                if (!ajoutees) {
                    index = etat.pistes.findIndex((p) => p.url === adresseLocale(piste.url));
                }
                ajoutees++;
            }
        }
        return { ajoutees, refusees: propres.length - ajoutees, index };
    }

    function basculer() {
        if (etat.enLecture) {
            audio.pause();
            return;
        }
        return jouer();
    }

    function suivant() {
        if (etat.index + 1 < etat.pistes.length) {
            return jouerPiste(etat.index + 1);
        }
    }

    function precedent() {
        if (chargee >= 0 && audio.currentTime > RECOMMENCER_APRES_S) {
            audio.currentTime = 0;
            return;
        }
        if (etat.index > 0) {
            return jouerPiste(etat.index - 1);
        }
        if (chargee >= 0) {
            audio.currentTime = 0;
        }
    }

    function retirer(i) {
        if (!Number.isInteger(i) || i < 0 || i >= etat.pistes.length) {
            return;
        }
        if (i === etat.index) {
            decharger();
            etat.enLecture = false;
            etat.temps = 0;
            etat.duree = 0;
            tempsARestaurer = 0;
            etat.pistes.splice(i, 1);
            etat.index = etat.pistes.length ? Math.min(i, etat.pistes.length - 1) : -1;
        } else {
            etat.pistes.splice(i, 1);
            if (i < etat.index) {
                etat.index -= 1;
                if (chargee >= 0) {
                    chargee = etat.index;
                }
            }
        }
        enregistrer();
    }

    function vider() {
        decharger();
        etat.pistes = [];
        etat.index = -1;
        etat.enLecture = false;
        etat.temps = 0;
        etat.duree = 0;
        etat.erreur = false;
        etat.aReprendre = false;
        tempsARestaurer = 0;
        enregistrer();
    }

    function chercher(secondes) {
        if (chargee < 0 || !etat.duree || !Number.isFinite(secondes)) {
            return;
        }
        audio.currentTime = borne(secondes, 0, etat.duree);
    }

    function reglerVolume(valeur) {
        if (!Number.isFinite(valeur)) {
            return;
        }
        etat.volume = borne(valeur, 0, 1);
        audio.volume = etat.volume;
        enregistrer();
    }

    audio.addEventListener("play", () => {
        etat.enLecture = true;
    });
    audio.addEventListener("pause", () => {
        etat.enLecture = false;
        // « pause » précède « ended » : la fin, elle, est gardée comme terminée juste après.
        if (!audio.ended) {
            garderPosition();
        }
    });
    audio.addEventListener("loadedmetadata", () => {
        etat.duree = Number.isFinite(audio.duration) ? audio.duration : 0;
        if (tempsARestaurer > 0 && (!etat.duree || tempsARestaurer < etat.duree)) {
            audio.currentTime = tempsARestaurer;
        }
        tempsARestaurer = 0;
    });
    audio.addEventListener("durationchange", () => {
        etat.duree = Number.isFinite(audio.duration) ? audio.duration : 0;
    });
    audio.addEventListener("timeupdate", () => {
        etat.temps = audio.currentTime || 0;
        const maintenant = Date.now();
        if (maintenant - dernierEnregistrement > ENREGISTRER_TOUTES_LES_MS) {
            dernierEnregistrement = maintenant;
            enregistrer();
        }
        if (maintenant - derniereGarde > GARDER_TOUTES_LES_MS) {
            garderPosition();
        }
    });
    // Le navigateur émet « pause » avant « ended » : la fin de la dernière
    // piste remet déjà le lecteur à l'arrêt.
    audio.addEventListener("ended", () => {
        garderPosition(true);
        suivant();
    });
    audio.addEventListener("error", () => {
        if (chargee < 0) {
            return;
        }
        etat.pistes[chargee].erreur = true;
        etat.erreur = true;
        etat.enLecture = false;
        // Une piste illisible passe à la suivante. La file n'avance que vers
        // la fin : une file entière d'illisibles s'arrête à la dernière.
        suivant();
    });

    if (canal) {
        canal.onmessage = (message) => {
            const donnees = message && message.data;
            // 🔴 Pas seulement `enLecture` : entre `play()` et l'événement « play »
            // (une piste qui démarre, la suivante enchaînée), l'onglet n'est pas
            // encore « en lecture » mais va jouer (seconde relecture adverse).
            if (donnees && donnees.type === "joue" && donnees.onglet !== onglet
                    && (etat.enLecture || !audio.paused)) {
                audio.pause();
            }
        };
    }
    if (mediaSession && mediaSession.setActionHandler) {
        const actions = {
            play: () => jouer(),
            pause: () => audio.pause(),
            nexttrack: () => suivant(),
            previoustrack: () => precedent(),
            seekto: (details) => chercher(details && details.seekTime),
        };
        for (const [action, fonction] of Object.entries(actions)) {
            try {
                mediaSession.setActionHandler(action, fonction);
            } catch {
                // Action inconnue de ce navigateur.
            }
        }
    }

    restaurer();

    return {
        etat,
        ajouter,
        ecouterReferences,
        jouerPiste,
        basculer,
        suivant,
        precedent,
        retirer,
        vider,
        chercher,
        reglerVolume,
        enregistrer,
    };
}
