import { describe, expect, test } from "@odoo/hoot";
import {
    adresseLocale, creerLecteur, decoderReference, encoderReference, lienDePartage, MAX_OCTETS_REFERENCE,
    MAX_PISTES, PREFIXES, referencePropre,
} from "@bf_media_player/file_ecoute";
import { accueillirPartage, lireTemoin } from "@bf_media_player/partage";
import { referencesDeLaFile, verserPistes } from "@bf_media_player/listes";
import { patchTranslations } from "@web/../tests/web_test_helpers";
import { duree } from "@bf_media_player/lecteur_systray";

describe.current.tags("headless");

const ORIGINE = window.location.origin;

/** Une balise audio sans son : elle note ce qu'on lui demande et émet les mêmes événements. */
class FauxAudio extends EventTarget {
    constructor() {
        super();
        this._src = "";
        this.currentTime = 0;
        this.duration = NaN;
        this.volume = 1;
        this.paused = true;
        this.joues = [];
        this.refuser = null;
        // Un démarrage qui prend du temps : `play()` met `paused` à faux tout de
        // suite, l'événement « play » attend `demarrer()`, et une pause entre
        // les deux rejette la promesse (AbortError), comme un navigateur.
        this.differer = false;
        this._enAttente = null;
    }
    // Comme un vrai élément : poser une source remet la position à zéro.
    get src() {
        return this._src;
    }
    set src(valeur) {
        this._src = valeur;
        this.currentTime = 0;
        this.ended = false;
    }
    /** La fin d'une piste, dans l'ordre du navigateur : « pause », puis « ended ». */
    finir() {
        // Comme un navigateur : `ended` est vrai dès la « pause » qui précède « ended ».
        this.ended = true;
        this.paused = true;
        this.emettre("pause");
        this.emettre("ended");
    }
    play() {
        if (this.refuser) {
            return Promise.reject(this.refuser);
        }
        this.joues.push(this.src);
        this.paused = false;
        if (this.differer) {
            return new Promise((resoudre, rejeter) => {
                this._enAttente = { resoudre, rejeter };
            });
        }
        this.emettre("play");
        return Promise.resolve();
    }
    demarrer() {
        const attente = this._enAttente;
        this._enAttente = null;
        this.emettre("play");
        attente.resoudre();
    }
    pause() {
        if (this._enAttente) {
            const attente = this._enAttente;
            this._enAttente = null;
            attente.rejeter(Object.assign(new Error("interrompu"), { name: "AbortError" }));
        }
        if (!this.paused) {
            this.paused = true;
            this.emettre("pause");
        }
    }
    removeAttribute(nom) {
        if (nom === "src") {
            this._src = "";
        }
    }
    load() {}
    emettre(type) {
        this.dispatchEvent(new Event(type));
    }
}

class FauxStockage {
    constructor() {
        this.donnees = new Map();
    }
    getItem(cle) {
        return this.donnees.has(cle) ? this.donnees.get(cle) : null;
    }
    setItem(cle, valeur) {
        this.donnees.set(cle, String(valeur));
    }
    removeItem(cle) {
        this.donnees.delete(cle);
    }
}

/** Deux onglets reliés : ce que l'un poste, l'autre le reçoit (jamais lui-même). */
function canaux() {
    const a = { postMessage: (data) => b.onmessage && b.onmessage({ data }) };
    const b = { postMessage: (data) => a.onmessage && a.onmessage({ data }) };
    return [a, b];
}

const piste = (n) => ({ titre: `Piste ${n}`, url: `/web/content/${n}?filename=p${n}.mp3` });

test("seules les adresses de cette instance, sous un préfixe connu, sont jouées", () => {
    expect(PREFIXES).toEqual(["/web/content/"]);
    expect(adresseLocale("/web/content/12?filename=a.mp3")).toBe("/web/content/12?filename=a.mp3");
    expect(adresseLocale(`${ORIGINE}/web/content/12`)).toBe("/web/content/12");
    for (const etrangere of [
        "https://ailleurs.example/web/content/1",
        "//ailleurs.example/web/content/1",
        "javascript:alert(1)",
        "data:audio/mpeg;base64,AAAA",
        "/web/image/1",
        "/web/contentx/1",
        "/web/content",
        "",
        "   ",
        null,
        undefined,
        42,
    ]) {
        expect(adresseLocale(etrangere)).toBe(null, { message: String(etrangere) });
    }
    const avecIdentifiants = ORIGINE.replace("://", "://moi:secret@") + "/web/content/1";
    expect(adresseLocale(avecIdentifiants)).toBe(null);
});

test("ajouter joue la piste, ne la double pas et refuse une adresse étrangère", async () => {
    const audio = new FauxAudio();
    const lecteur = creerLecteur({ audio });
    expect(lecteur.ajouter(piste(1))).toBe(true);
    await Promise.resolve();
    expect(audio.joues).toEqual([piste(1).url]);
    expect(lecteur.etat.enLecture).toBe(true);
    expect(lecteur.ajouter(piste(2))).toBe(true);
    expect(lecteur.ajouter(piste(1))).toBe(true);
    expect(lecteur.etat.pistes.map((p) => p.url)).toEqual([piste(1).url, piste(2).url]);
    expect(lecteur.etat.index).toBe(0);
    expect(lecteur.ajouter({ titre: "x", url: "https://ailleurs.example/web/content/9" })).toBe(false);
    expect(lecteur.etat.pistes.length).toBe(2);
});

test("ajouter sans lancer garde la piste en cours", () => {
    const audio = new FauxAudio();
    const lecteur = creerLecteur({ audio });
    lecteur.ajouter(piste(1));
    lecteur.ajouter(piste(2), { lancer: false });
    expect(lecteur.etat.index).toBe(0);
    expect(audio.src).toBe(piste(1).url);
    const vide = creerLecteur({ audio: new FauxAudio() });
    vide.ajouter(piste(3), { lancer: false });
    expect(vide.etat.index).toBe(0);
    expect(vide.etat.enLecture).toBe(false);
});

test("la file a un plafond", () => {
    const lecteur = creerLecteur({ audio: new FauxAudio() });
    for (let n = 0; n < MAX_PISTES; n++) {
        expect(lecteur.ajouter(piste(n), { lancer: false })).toBe(true);
    }
    expect(lecteur.ajouter(piste(MAX_PISTES), { lancer: false })).toBe(false);
    expect(lecteur.etat.pistes.length).toBe(MAX_PISTES);
});

test("la fin d'une piste passe à la suivante, et la dernière s'arrête", async () => {
    const audio = new FauxAudio();
    const lecteur = creerLecteur({ audio });
    lecteur.ajouter(piste(1));
    lecteur.ajouter(piste(2), { lancer: false });
    audio.finir();
    await Promise.resolve();
    expect(lecteur.etat.index).toBe(1);
    expect(audio.src).toBe(piste(2).url);
    expect(lecteur.etat.enLecture).toBe(true);
    audio.finir();
    expect(lecteur.etat.index).toBe(1);
    expect(lecteur.etat.enLecture).toBe(false);
    expect(audio.joues).toEqual([piste(1).url, piste(2).url]);
});

test("précédent recommence la piste après trois secondes, sinon recule", async () => {
    const audio = new FauxAudio();
    const lecteur = creerLecteur({ audio });
    lecteur.ajouter(piste(1));
    lecteur.ajouter(piste(2));
    audio.currentTime = 10;
    lecteur.precedent();
    expect(lecteur.etat.index).toBe(1);
    expect(audio.currentTime).toBe(0);
    audio.currentTime = 2;
    lecteur.precedent();
    expect(lecteur.etat.index).toBe(0);
    expect(audio.src).toBe(piste(1).url);
    audio.currentTime = 2;
    lecteur.precedent();
    expect(lecteur.etat.index).toBe(0);
    expect(audio.currentTime).toBe(0);
});

test("pause puis lecture reprend la piste là où elle était", async () => {
    const audio = new FauxAudio();
    const lecteur = creerLecteur({ audio });
    lecteur.ajouter(piste(1));
    audio.currentTime = 40;
    lecteur.basculer();
    expect(lecteur.etat.enLecture).toBe(false);
    await lecteur.basculer();
    expect(lecteur.etat.enLecture).toBe(true);
    expect(audio.currentTime).toBe(40);
    expect(audio.joues).toEqual([piste(1).url, piste(1).url]);
});

test("suivant ne dépasse pas la fin", () => {
    const audio = new FauxAudio();
    const lecteur = creerLecteur({ audio });
    lecteur.ajouter(piste(1));
    lecteur.suivant();
    expect(lecteur.etat.index).toBe(0);
    expect(lecteur.etat.enLecture).toBe(true);
});

test("retirer une piste garde la bonne piste en cours", () => {
    const audio = new FauxAudio();
    const lecteur = creerLecteur({ audio });
    const urls = () => lecteur.etat.pistes.map((p) => p.url);
    for (const n of [1, 2, 3, 4]) {
        lecteur.ajouter(piste(n), { lancer: false });
    }
    // Retirer la piste en cours, au milieu : la suivante prend sa place.
    lecteur.jouerPiste(1);
    lecteur.retirer(1);
    expect(urls()).toEqual([piste(1).url, piste(3).url, piste(4).url]);
    expect(lecteur.etat.index).toBe(1);
    expect(lecteur.etat.enLecture).toBe(false);
    expect(audio.src).toBe("");
    // Retirer avant la piste en cours : l'index suit la piste.
    lecteur.jouerPiste(2);
    lecteur.retirer(0);
    expect(lecteur.etat.index).toBe(1);
    expect(urls()[lecteur.etat.index]).toBe(piste(4).url);
    // Retirer après : rien ne bouge.
    lecteur.ajouter(piste(5), { lancer: false });
    lecteur.retirer(2);
    expect(lecteur.etat.index).toBe(1);
    expect(urls()).toEqual([piste(3).url, piste(4).url]);
    // Retirer la dernière en cours : on recule sur celle d'avant.
    lecteur.retirer(1);
    expect(lecteur.etat.index).toBe(0);
    lecteur.retirer(0);
    expect(lecteur.etat.index).toBe(-1);
    lecteur.retirer(5);
    lecteur.retirer(-1);
    expect(lecteur.etat.pistes.length).toBe(0);
});

test("la file et la position survivent au rechargement, sans rejouer seules", async () => {
    const stockage = new FauxStockage();
    const audio = new FauxAudio();
    const avant = creerLecteur({ audio, stockage, cle: "k" });
    avant.ajouter(piste(1));
    avant.ajouter(piste(2));
    audio.currentTime = 95;
    // Régler le volume enregistre, position comprise : aucun autre enregistrement ici.
    avant.reglerVolume(0.4);

    const audio2 = new FauxAudio();
    const apres = creerLecteur({ audio: audio2, stockage, cle: "k" });
    expect(apres.etat.pistes.map((p) => p.url)).toEqual([piste(1).url, piste(2).url]);
    expect(apres.etat.index).toBe(1);
    expect(apres.etat.aReprendre).toBe(true);
    expect(apres.etat.enLecture).toBe(false);
    expect(apres.etat.volume).toBe(0.4);
    expect(audio2.volume).toBe(0.4);
    expect(audio2.joues).toEqual([]);
    expect(audio2.src).toBe("");

    await apres.basculer();
    expect(audio2.joues).toEqual([piste(2).url]);
    expect(apres.etat.aReprendre).toBe(false);
    audio2.duration = 300;
    audio2.emettre("loadedmetadata");
    expect(audio2.currentTime).toBe(95);

    const autreCle = creerLecteur({ audio: new FauxAudio(), stockage, cle: "autre" });
    expect(autreCle.etat.pistes.length).toBe(0);
});

test("une file trafiquée dans le stockage ne fait entrer aucune adresse étrangère", () => {
    const stockage = new FauxStockage();
    stockage.setItem("k", JSON.stringify({
        pistes: [
            { titre: "ailleurs", url: "https://ailleurs.example/web/content/1" },
            piste(1),
            piste(1),
            { titre: "image", url: "/web/image/3" },
            null,
        ],
        index: 7,
        temps: -4,
        volume: 9,
    }));
    const lecteur = creerLecteur({ audio: new FauxAudio(), stockage, cle: "k" });
    expect(lecteur.etat.pistes.map((p) => p.url)).toEqual([piste(1).url]);
    expect(lecteur.etat.index).toBe(0);
    expect(lecteur.etat.temps).toBe(0);
    expect(lecteur.etat.volume).toBe(1);
    stockage.setItem("k", "{pas du json");
    expect(creerLecteur({ audio: new FauxAudio(), stockage, cle: "k" }).etat.pistes.length).toBe(0);
});

test("vider efface la file et le stockage", () => {
    const stockage = new FauxStockage();
    const audio = new FauxAudio();
    const lecteur = creerLecteur({ audio, stockage, cle: "k" });
    lecteur.ajouter(piste(1));
    expect(stockage.getItem("k")).not.toBe(null);
    lecteur.vider();
    expect(lecteur.etat.pistes.length).toBe(0);
    expect(lecteur.etat.index).toBe(-1);
    expect(audio.src).toBe("");
    expect(stockage.getItem("k")).toBe(null);
});

test("une erreur de la balise vide n'accuse aucune piste", () => {
    // Retirer la piste en cours ou vider décharge la balise ; un navigateur peut
    // encore émettre « error » sur une source retirée. Aucune piste n'est alors
    // chargée : rien ne doit être marqué, ni lever.
    const audio = new FauxAudio();
    const lecteur = creerLecteur({ audio });
    for (const n of [1, 2]) {
        lecteur.ajouter(piste(n), { lancer: false });
    }
    lecteur.jouerPiste(0);
    lecteur.retirer(0);
    audio.emettre("error");
    expect(lecteur.etat.pistes.map((p) => p.erreur)).toEqual([false]);
    expect(lecteur.etat.erreur).toBe(false);
    expect(lecteur.etat.index).toBe(0);
    lecteur.vider();
    audio.emettre("error");
    expect(lecteur.etat.erreur).toBe(false);
});

test("un seul onglet joue à la fois", async () => {
    const [canalA, canalB] = canaux();
    const audioA = new FauxAudio();
    const audioB = new FauxAudio();
    const a = creerLecteur({ audio: audioA, canal: canalA });
    const b = creerLecteur({ audio: audioB, canal: canalB });
    a.ajouter(piste(1));
    await Promise.resolve();
    expect(a.etat.enLecture).toBe(true);
    b.ajouter(piste(2));
    await Promise.resolve();
    expect(b.etat.enLecture).toBe(true);
    expect(a.etat.enLecture).toBe(false);
    expect(audioA.paused).toBe(true);
});

test("un onglet qui démarre se tait quand un autre se met à jouer", async () => {
    const [canalA, canalB] = canaux();
    const audioA = new FauxAudio();
    const audioB = new FauxAudio();
    audioA.differer = true;
    const a = creerLecteur({ audio: audioA, canal: canalA });
    const b = creerLecteur({ audio: audioB, canal: canalB });
    a.ajouter(piste(1));
    // A démarre : pas encore « en lecture », mais la balise ne sera pas muette.
    expect(audioA.paused).toBe(false);
    expect(a.etat.enLecture).toBe(false);
    b.ajouter(piste(2));
    await Promise.resolve();
    expect(b.etat.enLecture).toBe(true);
    expect(audioA.paused).toBe(true);
    await Promise.resolve();
    expect(a.etat.enLecture).toBe(false);
});

test("une piste illisible passe à la suivante, sans tourner en rond", () => {
    const audio = new FauxAudio();
    const lecteur = creerLecteur({ audio });
    for (const n of [1, 2, 3]) {
        lecteur.ajouter(piste(n), { lancer: false });
    }
    lecteur.jouerPiste(0);
    audio.emettre("error");
    expect(lecteur.etat.pistes[0].erreur).toBe(true);
    expect(lecteur.etat.index).toBe(1);
    audio.emettre("error");
    expect(lecteur.etat.index).toBe(2);
    audio.emettre("error");
    expect(lecteur.etat.index).toBe(2);
    expect(lecteur.etat.erreur).toBe(true);
    expect(lecteur.etat.enLecture).toBe(false);
    audio.emettre("playing");
    lecteur.jouerPiste(0);
    expect(lecteur.etat.erreur).toBe(false);
});

test("un refus du navigateur laisse le lecteur à l'arrêt, une interruption non", async () => {
    const audio = new FauxAudio();
    const lecteur = creerLecteur({ audio });
    lecteur.ajouter(piste(1), { lancer: false });
    lecteur.etat.enLecture = true;
    audio.refuser = Object.assign(new Error("geste requis"), { name: "NotAllowedError" });
    await lecteur.jouerPiste(0);
    expect(lecteur.etat.enLecture).toBe(false);
    lecteur.etat.enLecture = true;
    audio.refuser = Object.assign(new Error("remplacée"), { name: "AbortError" });
    await lecteur.jouerPiste(0);
    expect(lecteur.etat.enLecture).toBe(true);
});

test("chercher et le volume restent dans leurs bornes", () => {
    const audio = new FauxAudio();
    const lecteur = creerLecteur({ audio });
    lecteur.chercher(30);
    expect(audio.currentTime).toBe(0);
    lecteur.ajouter(piste(1));
    lecteur.chercher(30);
    expect(audio.currentTime).toBe(0);
    audio.duration = 120;
    audio.emettre("loadedmetadata");
    lecteur.chercher(30);
    expect(audio.currentTime).toBe(30);
    lecteur.chercher(999);
    expect(audio.currentTime).toBe(120);
    lecteur.chercher(-5);
    expect(audio.currentTime).toBe(0);
    lecteur.reglerVolume(3);
    expect(audio.volume).toBe(1);
    lecteur.reglerVolume(-1);
    expect(audio.volume).toBe(0);
    lecteur.reglerVolume(Number.NaN);
    expect(audio.volume).toBe(0);
});

test("les touches média du système pilotent la file", async () => {
    const actions = {};
    const mediaSession = { setActionHandler: (nom, f) => (actions[nom] = f), metadata: null };
    const audio = new FauxAudio();
    const lecteur = creerLecteur({ audio, mediaSession });
    lecteur.ajouter(piste(1));
    lecteur.ajouter(piste(2), { lancer: false });
    actions.nexttrack();
    expect(lecteur.etat.index).toBe(1);
    actions.pause();
    expect(lecteur.etat.enLecture).toBe(false);
    await actions.play();
    expect(lecteur.etat.enLecture).toBe(true);
});

test("la durée s'affiche en minutes, et en heures au-delà", () => {
    expect(duree(0)).toBe("0:00");
    expect(duree(65.9)).toBe("1:05");
    expect(duree(3600 + 62)).toBe("1:01:02");
    expect(duree(Number.NaN)).toBe("0:00");
    expect(duree(-3)).toBe("0:00");
});

// ---------------------------------------------------------------- étape 2 : la référence de piste

test("une référence propre est une copie inerte d'un objet simple, petit, à la source nommée", () => {
    const ref = { source: "piece", id: 4 };
    const copie = referencePropre(ref);
    expect(copie).toEqual(ref);
    copie.id = 5;
    expect(ref.id).toBe(4);
    for (const fausse of [null, undefined, "piece", 4, [], ["piece"], {}, { id: 4 }, { source: "Piece" },
        { source: "" }, { source: "pièce" }, { source: 4 }, { source: "a".repeat(21) },
        { source: "piece", bourre: "x".repeat(MAX_OCTETS_REFERENCE) }]) {
        expect(referencePropre(fausse)).toBe(null, { message: JSON.stringify(fausse) });
    }
    const cyclique = { source: "piece" };
    cyclique.moi = cyclique;
    expect(referencePropre(cyclique)).toBe(null);
});

test("la référence suit la piste dans la file et survit au rechargement, nettoyée", () => {
    const stockage = new FauxStockage();
    const lecteur = creerLecteur({ audio: new FauxAudio(), stockage, cle: "k" });
    lecteur.ajouter({ ...piste(1), ref: { source: "piece", id: 1 } }, { lancer: false });
    lecteur.ajouter({ ...piste(2), ref: { source: "Mauvaise" } }, { lancer: false });
    lecteur.ajouter(piste(3), { lancer: false });
    // Ajoutée de nouveau AVEC sa référence : la piste la reçoit, sans doublon.
    lecteur.ajouter({ ...piste(3), ref: { source: "piece", id: 3 } }, { lancer: false });
    expect(lecteur.etat.pistes.map((p) => p.ref)).toEqual([{ source: "piece", id: 1 }, null, { source: "piece", id: 3 }]);
    const enregistre = JSON.parse(stockage.getItem("k"));
    enregistre.pistes[1].ref = { source: "piece", id: 2, bourre: "x".repeat(MAX_OCTETS_REFERENCE) };
    stockage.setItem("k", JSON.stringify(enregistre));
    const repris = creerLecteur({ audio: new FauxAudio(), stockage, cle: "k" });
    expect(repris.etat.pistes.map((p) => p.ref)).toEqual([{ source: "piece", id: 1 }, null, { source: "piece", id: 3 }]);
});

test("écouter des références : le serveur résout, la file prend ce qui revient, la première joue", async () => {
    const audio = new FauxAudio();
    const demandes = [];
    const lecteur = creerLecteur({
        audio,
        resoudre: async (refs) => {
            demandes.push(refs);
            return [null, { ...piste(7), ref: refs[1] }, { titre: "ailleurs", url: "https://ailleurs.example/web/content/1" },
                { ...piste(8), ref: refs[3] }];
        },
    });
    const bilan = await lecteur.ecouterReferences([
        { source: "piece", id: 6 }, { source: "piece", id: 7 }, "pas une référence", { source: "piece", id: 9 },
        { source: "piece", id: 8 },
    ]);
    // La forme fausse n'est même pas envoyée.
    expect(demandes).toEqual([[{ source: "piece", id: 6 }, { source: "piece", id: 7 }, { source: "piece", id: 9 },
        { source: "piece", id: 8 }]]);
    expect(bilan).toEqual({ ajoutees: 2, refusees: 2, index: 0 });
    expect(lecteur.etat.pistes.map((p) => p.titre)).toEqual(["Piste 7", "Piste 8"]);
    expect(audio.joues).toEqual([piste(7).url]);
    expect(lecteur.etat.pistes[1].ref).toEqual({ source: "piece", id: 8 });
    // Sans rien à résoudre, aucune requête.
    expect(await lecteur.ecouterReferences(["x", null])).toEqual({ ajoutees: 0, refusees: 0, index: -1 });
    expect(demandes.length).toBe(1);
    // En file seulement : rien ne joue de plus.
    const muet = new FauxAudio();
    const enFile = creerLecteur({ audio: muet, resoudre: async (r) => [{ ...piste(1), ref: r[0] }] });
    expect(await enFile.ecouterReferences([{ source: "piece", id: 1 }], { lancer: false }))
        .toEqual({ ajoutees: 1, refusees: 0, index: 0 });
    expect(muet.joues).toEqual([]);
    expect(enFile.etat.pistes.length).toBe(1);
});

// ---------------------------------------------------------------- étape 3 : le partage

test("un lien de partage porte la référence, en base64url, et se relit à l'identique", () => {
    const ref = { source: "nextcloud", racine: true, chemin: "Musique/Été à Québec ✓.ogg" };
    const texte = encoderReference(ref);
    expect(/^[A-Za-z0-9_-]+$/.test(texte)).toBe(true);
    expect(decoderReference(texte)).toEqual(ref);
    expect(lienDePartage({ source: "piece", id: 4 }, "https://ex.ca"))
        .toBe(`https://ex.ca/bf_media_player/ecouter?r=${encoderReference({ source: "piece", id: 4 })}`);
    expect(encoderReference({ id: 4 })).toBe(null);
    expect(lienDePartage({ source: "Piece" }, "https://ex.ca")).toBe(null);
    // Une vraie référence en base64 STANDARD (« + », « / », « = ») : atob la lirait, le lien la refuse.
    for (const ref of [{ source: "piece", id: 1 }, { source: "nextcloud", racine: true, chemin: "Musique/??~~.ogg" }]) {
        const standard = btoa(JSON.stringify(ref));
        expect(/[+/=]/.test(standard)).toBe(true);
        expect(decoderReference(standard)).toBe(null);
        expect(decoderReference(encoderReference(ref))).toEqual(ref);
    }
    for (const faux of [null, "", "a+b", "a/b", "a=b", "%%%", "x".repeat(2049), btoa("[1,2]"),
        btoa("pas du json"), encoderReference({ source: "piece", id: 4 }) + "!"]) {
        expect(decoderReference(faux)).toBe(null, { message: String(faux).slice(0, 20) });
    }
});

test("le témoin de partage se lit parmi les autres, et seulement lui", () => {
    expect(lireTemoin("a=1; bf_media_player_ecouter=abc_-; b=2")).toBe("abc_-");
    expect(lireTemoin("bf_media_player_ecouterX=1; xbf_media_player_ecouter=2")).toBe(null);
    expect(lireTemoin("")).toBe(null);
    expect(lireTemoin(undefined)).toBe(null);
});

function accueil(cookies, resoudre) {
    // Les messages passent par `_t` : sans catalogue chargé, hoot lève « translation error ».
    patchTranslations();
    const audio = new FauxAudio();
    const lecteur = creerLecteur({ audio, resoudre });
    const journal = [];
    const options = {
        cookies,
        effacer: () => journal.push("effacé"),
        notifier: (message, opts = {}) => journal.push({ message: String(message), ...opts }),
    };
    return { audio, lecteur, journal, options };
}

test("une piste partagée arrive en file sans jouer, et « Écouter » la joue", async () => {
    const ref = { source: "piece", id: 4 };
    const demandes = [];
    const { audio, lecteur, journal, options } = accueil(
        `bf_media_player_ecouter=${encoderReference(ref)}`,
        async (refs) => {
            demandes.push(refs);
            expect(journal).toEqual(["effacé"]);
            return [{ ...piste(4), ref: refs[0] }];
        });
    lecteur.ajouter(piste(1), { lancer: false });
    const bilan = await accueillirPartage(lecteur, options);
    expect(demandes).toEqual([[ref]]);
    expect(bilan).toEqual({ ajoutees: 1, refusees: 0, index: 1 });
    expect(audio.joues).toEqual([]);
    const avis = journal[1];
    expect(avis.type).toBe("info");
    expect(avis.message).toInclude("Piste 4");
    avis.buttons[0].onClick();
    expect(audio.joues).toEqual([piste(4).url]);
});

test("une piste partagée fermée, ou un témoin faux, le disent sans rien mettre en file", async () => {
    const refusee = accueil(`bf_media_player_ecouter=${encoderReference({ source: "piece", id: 9 })}`, async () => [null]);
    expect(await accueillirPartage(refusee.lecteur, refusee.options)).toEqual({ ajoutees: 0, refusees: 1, index: -1 });
    expect(refusee.journal[1].type).toBe("warning");
    expect(refusee.lecteur.etat.pistes).toEqual([]);
    let appels = 0;
    const faux = accueil("bf_media_player_ecouter=%%%", async () => { appels++; return []; });
    await accueillirPartage(faux.lecteur, faux.options);
    expect(appels).toBe(0);
    expect(faux.journal[0]).toBe("effacé");
    expect(faux.journal[1].type).toBe("warning");
    const rien = accueil("autre=1", async () => { appels++; return []; });
    expect(await accueillirPartage(rien.lecteur, rien.options)).toBe(null);
    expect(rien.journal).toEqual([]);
    expect(appels).toBe(0);
});

// ---------------------------------------------------------------- étape 4 : les listes

test("une liste écoutée va au bout de la file, la première ajoutée joue", () => {
    const audio = new FauxAudio();
    const lecteur = creerLecteur({ audio });
    lecteur.ajouter(piste(1), { lancer: false });
    const n = verserPistes(lecteur, [null, { ...piste(2), ref: { source: "piece", id: 2 } }, piste(3), piste(1)]);
    // Une piste déjà en file compte (elle y est), sans doublon.
    expect(n).toBe(3);
    expect(lecteur.etat.pistes.map((p) => p.titre)).toEqual(["Piste 1", "Piste 2", "Piste 3"]);
    expect(audio.joues).toEqual([piste(2).url]);
    expect(lecteur.etat.pistes[1].ref).toEqual({ source: "piece", id: 2 });
    expect(verserPistes(lecteur, "pas une liste")).toBe(0);
});

test("on envoie à une liste les références de la file, ou de la piste en cours seulement", () => {
    const etat = {
        pistes: [{ ref: { source: "piece", id: 1 } }, { ref: null }, { ref: { source: "piece", id: 3 } }],
        index: 2,
    };
    expect(referencesDeLaFile(etat, "file")).toEqual([{ source: "piece", id: 1 }, { source: "piece", id: 3 }]);
    expect(referencesDeLaFile(etat, "courante")).toEqual([{ source: "piece", id: 3 }]);
    expect(referencesDeLaFile({ ...etat, index: 1 }, "courante")).toEqual([]);
    expect(referencesDeLaFile({ pistes: [], index: -1 }, "courante")).toEqual([]);
});

// ---------------------------------------------------------------- étape 5 : les balados

function lecteurQuiGarde() {
    const audio = new FauxAudio();
    const gardes = [];
    const lecteur = creerLecteur({ audio, garder: async (...args) => gardes.push(args) });
    return { audio, gardes, lecteur };
}

test("un épisode reprend là où on s'était arrêté, et garde sa position au serveur", async () => {
    const { audio, gardes, lecteur } = lecteurQuiGarde();
    const ref = { source: "episode", id: 5 };
    lecteur.ajouter({ ...piste(5), ref, reprise: 120 });
    audio.duration = 900;
    audio.emettre("loadedmetadata");
    expect(audio.currentTime).toBe(120);
    audio.currentTime = 200;
    audio.emettre("timeupdate");
    audio.emettre("timeupdate");
    await Promise.resolve();
    expect(gardes).toEqual([[ref, 200, 900, false]]);
    // La pause garde l'instant même, sans attendre le prochain « timeupdate ».
    audio.currentTime = 230;
    audio.pause();
    await Promise.resolve();
    expect(gardes).toEqual([[ref, 200, 900, false], [ref, 230, 900, false]]);
    expect(lecteur.etat.pistes[0].reprise).toBe(230);
    // La fin : gardée une seule fois, comme terminée, et la reprise retombe à zéro.
    audio.paused = false;
    audio.currentTime = 900;
    const avant = gardes.length;
    audio.finir();
    await Promise.resolve();
    expect(gardes.slice(avant)).toEqual([[ref, 900, 900, true]]);
    expect(lecteur.etat.pistes[0].reprise).toBe(0);
});

test("passer à une autre piste garde l'épisode quitté ; une piste ordinaire ne garde rien", async () => {
    const { audio, gardes, lecteur } = lecteurQuiGarde();
    const ref = { source: "episode", id: 6 };
    lecteur.ajouter({ ...piste(6), ref });
    lecteur.ajouter({ ...piste(7), ref: { source: "piece", id: 7 } }, { lancer: false });
    audio.duration = 900;
    audio.emettre("durationchange");
    audio.currentTime = 300;
    lecteur.jouerPiste(1);
    await Promise.resolve();
    expect(gardes).toEqual([[ref, 300, 900, false]]);
    audio.currentTime = 50;
    audio.emettre("timeupdate");
    audio.pause();
    audio.finir();
    await Promise.resolve();
    expect(gardes.length).toBe(1);
    // Rejouée, la piste quittée reprend où on l'avait laissée.
    lecteur.jouerPiste(0);
    audio.emettre("loadedmetadata");
    expect(audio.currentTime).toBe(300);
});

test("la reprise survit au rechargement de l'onglet, et une reprise fausse ne compte pas", () => {
    const stockage = new FauxStockage();
    const audio = new FauxAudio();
    const lecteur = creerLecteur({ audio, stockage, cle: "k" });
    lecteur.ajouter({ ...piste(8), ref: { source: "episode", id: 8 }, reprise: 42 }, { lancer: false });
    lecteur.ajouter({ ...piste(9), reprise: "beaucoup" }, { lancer: false });
    const relu = creerLecteur({ audio: new FauxAudio(), stockage, cle: "k" });
    expect(relu.etat.pistes.map((p) => p.reprise)).toEqual([42, 0]);
});
