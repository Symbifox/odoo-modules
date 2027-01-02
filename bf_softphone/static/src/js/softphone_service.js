/** @odoo-module **/
import { registry } from "@web/core/registry";
import { user } from "@web/core/user";
import { loadJS } from "@web/core/assets";
import { ConnectionLostError } from "@web/core/network/rpc";
// ⚠️ Renommé : `session` désigne, dans ce service, la session JsSIP en cours.
import { session as sessionOdoo } from "@web/session";
import { reactive } from "@odoo/owl";
import { _t } from "@web/core/l10n/translation";
import { formatNumber } from "./softphone_format";

// Service porteur de l'UA JsSIP. Il DOIT être un service (pas un composant) :
// l'enregistrement SIP doit survivre à la fermeture du panneau, sinon on cesse
// de recevoir les appels.
//
// JsSIP (~240 Ko) est chargé en PARESSEUX (loadJS) au premier démarrage, et
// seulement pour un membre du groupe : il n'alourdit pas le bundle de tout le monde.

// Un entrant que le navigateur n'a pas décroché parce qu'un AUTRE poste l'a pris
// (l'app mobile, un autre onglet). Asterisk le dit dans l'annulation :
// res_pjsip_rfc3326 pose `Reason: SIP;cause=200;text="Call completed elsewhere"`
// PUIS `Reason: Q.850;cause=26` (ANSWERED_ELSEWHERE). On lit TOUS les en-têtes
// Reason, pas le premier seul : `getHeader` ne rend que le premier, et l'ordre
// n'est pas une promesse. Sans ce test, le navigateur journalisait un « manqué »
// (et l'activité « Rappeler ») pour un appel bel et bien répondu.
export function appelPrisAilleurs(message) {
    let raisons = [];
    try {
        if (message && typeof message.getHeaders === "function") {
            raisons = message.getHeaders("Reason") || [];
        } else if (message && typeof message.getHeader === "function") {
            raisons = [message.getHeader("Reason")];
        }
    } catch (e) {
        return false;
    }
    return raisons.some((r) => {
        const v = String(r || "");
        return /(^|[\s,])SIP\s*;\s*cause\s*=\s*200(?!\d)/i.test(v)
            || /(^|[\s,])Q\.850\s*;\s*cause\s*=\s*26(?!\d)/i.test(v);
    });
}

export const softphoneService = {
    dependencies: ["orm", "notification", "bus_service"],
    start(env, { orm, notification, bus_service }) {
        // État réactif partagé avec la barre système et le panneau.
        const state = reactive({
            available: false,   // membre du groupe + poste configuré
            status: "off",      // off | connecting | registered | failed
            inCall: false,
            callDir: null,      // incoming | outgoing
            peerName: "",       // afficheur résolu
            peerNumber: "",
            partnerId: false,
            muted: false,
            transferring: false, // REFER envoyé, en attente du PBX
            voicemail: 0,       // messages non écoutés (servi par Odoo)
            vmTick: 0,          // change à chaque avis du bus : le panneau relit sa liste
            hasGreeting: false,
            greetingVersion: "",
            ringing: false,     // appel entrant non décroché
            occupied: false,    // une session SIP vit (même un sortant qui sonne encore)
            // Attente, transfert annoncé, sorties audio
            ringSilent: false,  // entrant marqué « sans bruit » par le PBX (ne pas déranger)
            onHold: false,      // l'appel est en attente de notre côté
            consulting: false,  // consultation en cours avant un transfert accompagné
            consultNumber: "",
            consultName: "",
            consultTalking: false,
            conference: false,  // appelant et personne consultée réunis
            talkingSince: 0,    // début de la conversation (ms), pour l'horloge du panneau
            dnd: { available: false, active: false, external: "voicemail", internal: "silent" },
            // Meneur entre onglets : « leader » tient le poste
            // SIP de ce navigateur, « follower » reflète son état et lui passe
            // ses gestes, « solo » = navigateur sans Web Locks (comme avant).
            role: "solo",
            pageOpen: false,    // la page Téléphone est ouverte dans CET onglet
        });

        let JsSIP = null;
        let ua = null;
        let session = null;
        let iceServers = [];
        let ringCtx = null;
        let ringTimer = null;
        let callStartMs = 0;

        // ---------- signalement d'un appel entrant ----------
        // Le badge rouge du systray ne suffit pas : personne ne fixe la barre du
        // haut, et l'onglet est souvent en arrière-plan. On ajoute donc une
        // notification du navigateur et un titre qui clignote, tous deux
        // annulés dès que la sonnerie cesse.
        let liveNotification = null;
        let titleTimer = null;
        let originalTitle = null;

        function notifyIncoming(from, muet) {
            try {
                if (window.Notification && Notification.permission === "granted") {
                    liveNotification = new Notification(_t("Incoming call"), {
                        body: from ? _t("from %s", from) : "",
                        tag: "bf-softphone-incoming",
                        requireInteraction: true,
                        silent: !!muet,
                    });
                    liveNotification.onclick = () => {
                        window.focus();
                        try { liveNotification.close(); } catch (e) { /* */ }
                    };
                }
            } catch (e) { /* notifications refusées : on garde le reste */ }
            try {
                if (originalTitle === null) originalTitle = document.title;
                let on = false;
                titleTimer = setInterval(() => {
                    on = !on;
                    document.title = on ? "\u260E " + _t("Incoming call") : originalTitle;
                }, 900);
            } catch (e) { /* */ }
        }

        function stopNotifying() {
            if (titleTimer) { clearInterval(titleTimer); titleTimer = null; }
            if (originalTitle !== null) { document.title = originalTitle; originalTitle = null; }
            if (liveNotification) {
                try { liveNotification.close(); } catch (e) { /* */ }
                liveNotification = null;
            }
        }

        // ---------- sonnerie (Web Audio, aucun asset) ----------
        // ⚠️ Un navigateur REFUSE de jouer un son tant que la page n'a pas reçu
        // un geste de l'utilisateur. Or un appel entrant arrive justement sans
        // geste : créer le contexte à ce moment-là donne un contexte SUSPENDU et
        // une sonnerie muette. On le débloque donc au PREMIER clic ou frappe
        // dans la page, une seule fois, puis on le garde vivant pour la suite.
        function unlockAudio() {
            try {
                if (!ringCtx) {
                    ringCtx = new (window.AudioContext || window.webkitAudioContext)();
                    // `ringOk` dépend de cet état : le dire aux suiveurs tout de suite.
                    ringCtx.onstatechange = () => planifierPublication();
                }
                if (ringCtx.state === "suspended") {
                    ringCtx.resume().catch(() => { /* repli visuel */ });
                }
            } catch (e) { /* pas d'audio : la bulle rouge qui secoue reste */ }
        }
        ["pointerdown", "keydown"].forEach((evt) =>
            document.addEventListener(evt, unlockAudio, { once: true, capture: true }));

        // ---------- sorties audio ----------
        // Propres au NAVIGATEUR : les identifiants de périphériques changent
        // d'un poste à l'autre et d'un profil à l'autre. Le localStorage est
        // partagé par les onglets : le meneur lit le choix fait dans un suiveur.
        const CLE_AUDIO = "bf_softphone:audio";
        function audioPrefs() {
            try {
                const p = JSON.parse(window.localStorage.getItem(CLE_AUDIO) || "{}");
                return { ring: p.ring || "", call: p.call || "", mic: p.mic || "" };
            } catch (e) {
                return { ring: "", call: "", mic: "" };
            }
        }
        function setAudioPref(kind, id) {
            if (!["ring", "call", "mic"].includes(kind)) return;
            const p = audioPrefs();
            p[kind] = String(id || "");
            try { window.localStorage.setItem(CLE_AUDIO, JSON.stringify(p)); } catch (e) { /* */ }
            if (kind === "call") {
                // Le son de l'appel joue chez le meneur : c'est lui qui doit changer de sortie.
                if (state.role === "follower") poster({ t: "cmd", cmd: "applyAudio", args: [] });
                else appliquerSortieAppel();
            }
        }
        const SORTIE_SONNERIE = !!(window.AudioContext && AudioContext.prototype.setSinkId);
        const SORTIE_APPEL = !!(window.HTMLMediaElement && HTMLMediaElement.prototype.setSinkId);
        async function listAudioDevices() {
            let devices = [];
            try { devices = await navigator.mediaDevices.enumerateDevices(); } catch (e) { /* */ }
            const vers = (d) => ({ id: d.deviceId, label: d.label || "" });
            // « default » et « communications » (Windows) sont des alias ; un
            // identifiant vide, c'est le micro pas encore autorisé.
            const vrai = (d) => d.deviceId && !["default", "communications"].includes(d.deviceId);
            const outputs = devices.filter((d) => d.kind === "audiooutput" && vrai(d)).map(vers);
            const inputs = devices.filter((d) => d.kind === "audioinput" && vrai(d)).map(vers);
            return {
                outputs, inputs,
                // Sans le micro accordé, le navigateur cache les noms.
                named: devices.some((d) => d.label),
                canRing: SORTIE_SONNERIE, canCall: SORTIE_APPEL,
                prefs: audioPrefs(),
            };
        }
        async function allowDeviceNames() {
            await autoriserMicroIci();
            return listAudioDevices();
        }
        function appliquerSortieSonnerie() {
            const id = audioPrefs().ring;
            if (!SORTIE_SONNERIE || !ringCtx) return;
            // Périphérique débranché : setSinkId lève, la sonnerie reste sur la sortie par défaut.
            try { ringCtx.setSinkId(id || "").catch(() => {}); } catch (e) { /* */ }
        }
        function appliquerSortieAppel() {
            if (!SORTIE_APPEL || !remoteAudio) return;
            try { remoteAudio.setSinkId(audioPrefs().call || "").catch(() => {}); } catch (e) { /* */ }
        }
        function mediaOpts() {
            const mic = audioPrefs().mic;
            // `ideal` et non `exact` : un micro débranché retombe sur celui par
            // défaut au lieu de faire échouer l'appel.
            return { mediaConstraints: { audio: mic ? { deviceId: { ideal: mic } } : true, video: false } };
        }

        function ring(on) {
            try {
                if (on) {
                    if (ringTimer) return;
                    unlockAudio();
                    if (!ringCtx) return;
                    appliquerSortieSonnerie();
                    const beat = () => {
                        // Contexte encore suspendu : on repasse plus tard au lieu
                        // de s'arrêter, sinon un clic pendant la sonnerie (qui
                        // le débloque et fait taire le suiveur relais) laissait
                        // le silence jusqu'à la fin de l'appel.
                        if (!ringCtx || ringCtx.state !== "running") {
                            ringTimer = setTimeout(beat, 400);
                            return;
                        }
                        [0, 0.4].forEach((off) => {
                            const o = ringCtx.createOscillator();
                            const g = ringCtx.createGain();
                            o.frequency.value = off ? 523 : 440;
                            o.connect(g); g.connect(ringCtx.destination);
                            const t = ringCtx.currentTime + off;
                            g.gain.setValueAtTime(0.0001, t);
                            g.gain.exponentialRampToValueAtTime(0.22, t + 0.03);
                            g.gain.exponentialRampToValueAtTime(0.0001, t + 0.35);
                            o.start(t); o.stop(t + 0.36);
                        });
                        ringTimer = setTimeout(beat, 1600);
                    };
                    beat();
                } else {
                    stopNotifying();
                    if (ringTimer) clearTimeout(ringTimer);
                    ringTimer = null;
                    // ⚠️ On NE FERME PAS le contexte : le rouvrir hors d'un geste
                    // le ramènerait suspendu, et le 2e appel serait muet.
                    // Il ne coûte rien au repos.
                }
            } catch (e) { /* audio refusé : repli visuel via state.ringing */ }
        }

        // ---------- élément audio distant (créé une fois) ----------
        let remoteAudio = document.getElementById("bf_softphone_remote");
        if (!remoteAudio) {
            remoteAudio = document.createElement("audio");
            remoteAudio.id = "bf_softphone_remote";
            remoteAudio.autoplay = true;
            document.body.appendChild(remoteAudio);
        }

        const pcConfig = () => ({
            iceServers,
            iceTransportPolicy: "relay",
            bundlePolicy: "max-bundle",
            rtcpMuxPolicy: "require",
        });

        // fastOffer : envoyer l'INVITE dès le 1er candidat relais, sinon JsSIP
        // attend la fin complète du rassemblement ICE (~20 s en relay-only).
        function fastOffer(s) {
            let sent = false, timer = null;
            const go = (ready) => {
                if (sent) return; sent = true;
                if (timer) clearTimeout(timer); timer = null;
                try { ready(); } catch (e) { /* */ }
            };
            s.on("icecandidate", ({ candidate, ready }) => {
                if (!timer) timer = setTimeout(() => go(ready), 4000);
                if (candidate && candidate.type === "relay") go(ready);
            });
        }

        function bindRemote() {
            if (session && session.connection) {
                session.connection.ontrack = (e) => {
                    // En consultation, l'oreille est à la personne consultée.
                    if (!consult) remoteAudio.srcObject = e.streams[0];
                    appliquerSortieAppel();
                };
            }
        }

        /** Le son reçu d'une session, reconstruit depuis ses récepteurs. */
        function fluxDe(s) {
            try {
                const pistes = s.connection.getReceivers().map((r) => r.track).filter(Boolean);
                return pistes.length ? new MediaStream(pistes) : null;
            } catch (e) {
                return null;
            }
        }

        async function resolveCaller(number) {
            try {
                const r = await orm.call("res.users", "softphone_resolve_caller", [number]);
                return r || { name: "", partner_id: false };
            } catch (e) {
                return { name: "", partner_id: false };
            }
        }

        // ---------- rapport de fin d'appel ----------
        // Des appels coupaient sans que rien ne dise de quel côté :
        // le central ne consigne pas les BYE, et JsSIP raccroche AUSSI tout seul
        // quand la connexion audio échoue (cause « RTP Timeout »). Vu du central,
        // ce BYE-là ressemble à un clic sur « Raccrocher ». Le navigateur, lui, le
        // sait : on garde l'origine et la cause que JsSIP donne, et un relevé du
        // média, envoyés avec le journal de l'appel.
        //
        // ⚠️ Aucune adresse IP : seulement le TYPE des candidats ICE (relay/udp…).
        // En G.711 sans suppression de silence, ~50 paquets par seconde circulent
        // dans chaque sens : un relevé à 0 veut dire que le chemin est coupé, pas
        // que personne ne parle.
        const DIAG_PERIODE_MS = 2000;
        const DIAG_RELEVES_MAX = 45;     // 90 s : la fin de l'appel, où se lit la coupure
        const DIAG_EVENEMENTS_MAX = 60;
        const DIAG_COLONNES = ["t_s", "rx", "lost", "tx", "jitter_ms", "rtt_ms", "level_x1000"];
        let diag = null;

        function diagNouveau(dir) {
            diagArreter();
            diag = {
                t0: Date.now(), dir, events: [], samples: [], prec: null, pair: "",
                pcs: new WeakSet(), timer: null,
                // résumé sur TOUT l'appel décroché (les relevés, eux, ne gardent que
                // la fin). Avant le décroché, un sortant sonne sans son : ces
                // relevés-là sont gardés mais ne comptent pas comme des trous.
                etabli: false,
                n: 0, rxZero: 0, txZero: 0, rxTrou: 0, rxTrouMax: 0, rxPremierTrou: null,
            };
            diag.timer = setInterval(diagReleve, DIAG_PERIODE_MS);
        }

        function diagArreter() {
            if (diag && diag.timer) clearInterval(diag.timer);
            if (diag) diag.timer = null;
        }

        function diagEvenement(genre, valeur) {
            if (!diag) return;
            diag.events.push([Math.round((Date.now() - diag.t0) / 100) / 10, genre, String(valeur)]);
            if (diag.events.length > DIAG_EVENEMENTS_MAX) diag.events.shift();
        }

        function diagBrancher(pc) {
            if (!diag || !pc || diag.pcs.has(pc)) return;
            diag.pcs.add(pc);
            pc.addEventListener("iceconnectionstatechange",
                () => diagEvenement("ice", pc.iceConnectionState));
            pc.addEventListener("connectionstatechange",
                () => diagEvenement("pc", pc.connectionState));
        }

        // ⚠️ Un relevé à la fois : setInterval relance sans attendre, et un
        // getStats() lent (> 2 s, poste chargé) finissait APRÈS le suivant. Son
        // écart, calculé sur les compteurs du suivant, tombait à 0 : un faux trou,
        // exactement ce que le diagnostic doit trancher.
        let releveEnCours = false;
        async function diagReleve() {
            const d = diag;
            const pc = session && session.connection;
            if (!d || !pc || typeof pc.getStats !== "function" || releveEnCours) return;
            diagBrancher(pc);
            let rapport;
            releveEnCours = true;
            try { rapport = await pc.getStats(); } catch (e) { return; } finally { releveEnCours = false; }
            if (d !== diag) return;   // l'appel a fini pendant l'attente
            const parId = new Map();
            rapport.forEach((st) => parId.set(st.id, st));
            let rx = 0, lost = 0, tx = 0, jitter = null, level = null, paireId = null;
            rapport.forEach((st) => {
                if (st.type === "inbound-rtp" && st.kind === "audio") {
                    rx += st.packetsReceived || 0;
                    lost += st.packetsLost || 0;
                    if (st.jitter != null) jitter = st.jitter;
                    if (st.audioLevel != null) level = st.audioLevel;
                } else if (st.type === "outbound-rtp" && st.kind === "audio") {
                    tx += st.packetsSent || 0;
                } else if (st.type === "transport" && st.selectedCandidatePairId) {
                    paireId = st.selectedCandidatePairId;
                }
            });
            const paire = paireId && parId.get(paireId);
            let rtt = null;
            if (paire) {
                if (paire.currentRoundTripTime != null) rtt = paire.currentRoundTripTime;
                const l = parId.get(paire.localCandidateId) || {};
                const r = parId.get(paire.remoteCandidateId) || {};
                const desc = [l.candidateType, l.relayProtocol || l.protocol, r.candidateType]
                    .filter(Boolean).join("/");
                if (desc && desc !== d.pair) { d.pair = desc; diagEvenement("pair", desc); }
            }
            const t = Math.round((Date.now() - d.t0) / 100) / 10;
            const p = d.prec;
            d.prec = { rx, lost, tx };
            if (!p) return;   // le premier relevé ne sert que de point de départ
            const drx = rx - p.rx, dtx = tx - p.tx;
            d.samples.push([
                t, drx, lost - p.lost, dtx,
                jitter == null ? null : Math.round(jitter * 1000),
                rtt == null ? null : Math.round(rtt * 1000),
                level == null ? null : Math.round(level * 1000),
            ]);
            if (d.samples.length > DIAG_RELEVES_MAX) d.samples.shift();
            if (!d.etabli) return;
            d.n += 1;
            if (dtx <= 0) d.txZero += 1;
            if (drx <= 0) {
                d.rxZero += 1;
                d.rxTrou += 1;
                d.rxTrouMax = Math.max(d.rxTrouMax, d.rxTrou);
                if (d.rxPremierTrou === null) d.rxPremierTrou = t;
            } else {
                d.rxTrou = 0;
            }
        }

        function diagFinir(ev, failed) {
            const d = diag;
            diagArreter();
            diag = null;
            if (!d) return null;
            const msg = ev && ev.message;
            let raison = "";
            try { raison = (msg && msg.getHeader && msg.getHeader("Reason")) || ""; } catch (e) { /* */ }
            return {
                v: 1,
                originator: (ev && ev.originator) || "",
                cause: (ev && ev.cause) || "",
                sip: msg && msg.status_code ? `${msg.status_code} ${msg.reason_phrase || ""}`.trim() : "",
                reason: String(raison).slice(0, 200),
                failed: !!failed,
                dir: d.dir,
                lasted_s: Math.round((Date.now() - d.t0) / 1000),
                pair: d.pair,
                summary: {
                    samples: d.n,
                    period_s: DIAG_PERIODE_MS / 1000,
                    rx_zero: d.rxZero,
                    tx_zero: d.txZero,
                    rx_longest_gap_s: d.rxTrouMax * DIAG_PERIODE_MS / 1000,
                    rx_first_gap_at_s: d.rxPremierTrou,
                    rx_gap_at_end: d.rxTrou > 0,
                },
                events: d.events,
                cols: DIAG_COLONNES,
                samples: d.samples,
                browser: String(navigator.userAgent || "").slice(0, 200),
            };
        }

        document.addEventListener("visibilitychange",
            () => diagEvenement("tab", document.visibilityState));
        window.addEventListener("online", () => diagEvenement("net", "online"));
        window.addEventListener("offline", () => diagEvenement("net", "offline"));

        // ---------- journal d'appel, avec reprise ----------
        // Un appel coupé pendant une perte de réseau ne laissait AUCUNE ligne
        // « softphone » dans le journal : son `orm.call` échouait en silence. Ce qui échoue faute de connexion attend donc dans
        // le navigateur et repart au prochain démarrage du téléphone ou au
        // prochain appel journalisé.
        //
        // ⚠️ L'heure de fin part TOUJOURS du poste, en direct comme en reprise :
        // l'empreinte de l'appel (numéro, heure, durée, type) est ce qui
        // dédoublonne. Une requête arrivée au serveur dont la RÉPONSE s'est perdue
        // (Wi-Fi qui saute, 502 du mandataire) lève aussi ConnectionLostError ;
        // avec l'heure du serveur en direct et celle du poste en reprise, les deux
        // empreintes différaient et l'appel sortait deux fois au journal.
        //
        // ⚠️ La file est propre à la base ET à l'usager : sur un poste partagé,
        // Odoo ne vide pas localStorage à la déconnexion, et la reprise d'une file
        // commune versait les appels de l'un au journal de l'autre.
        const ATTENTE_PREFIXE = "bf_softphone_pending_calls:";
        const ATTENTE_CLE = `${ATTENTE_PREFIXE}${sessionOdoo.db || ""}:${user.userId || 0}`;
        const ATTENTE_MAX = 10;
        const ATTENTE_DUREE_MS = 7 * 24 * 3600 * 1000;

        // Ménage des files périmées de TOUS les usagers de ce navigateur, au
        // démarrage du service, groupe ou pas : sans lui, la file d'un usager
        // qui ne revient pas gardait ses numéros au-delà de 7 jours.
        try {
            const limite = Date.now() - ATTENTE_DUREE_MS;
            for (let i = window.localStorage.length - 1; i >= 0; i--) {
                const cle = window.localStorage.key(i);
                if (!cle || !cle.startsWith(ATTENTE_PREFIXE)) continue;
                let l = [];
                try { l = JSON.parse(window.localStorage.getItem(cle) || "[]"); } catch (e) { /* */ }
                const vivants = Array.isArray(l) ? l.filter((a) => a && a.dateMs >= limite) : [];
                if (vivants.length) window.localStorage.setItem(cle, JSON.stringify(vivants));
                else window.localStorage.removeItem(cle);
            }
            window.localStorage.removeItem("bf_softphone_pending_calls");
        } catch (e) { /* stockage refusé : rien à nettoyer */ }

        function attenteLire() {
            try {
                const l = JSON.parse(window.localStorage.getItem(ATTENTE_CLE) || "[]");
                return Array.isArray(l) ? l : [];
            } catch (e) { return []; }
        }

        function attenteEcrire(liste) {
            try {
                if (liste.length) {
                    window.localStorage.setItem(ATTENTE_CLE, JSON.stringify(liste.slice(-ATTENTE_MAX)));
                } else {
                    window.localStorage.removeItem(ATTENTE_CLE);
                }
            } catch (e) { /* stockage plein ou refusé : on perd la reprise, pas l'appel */ }
        }

        function envoyerAppel(a) {
            const kwargs = a.diagnostic ? { diagnostic: a.diagnostic } : {};
            return orm.call("res.users", "softphone_log_call",
                [a.number, a.callType, a.duration, a.dateMs], kwargs);
        }

        let repriseEnCours = false;
        async function reprendreAttente() {
            if (repriseEnCours) return;
            const liste = attenteLire();
            if (!liste.length) return;
            repriseEnCours = true;
            // Vidée AVANT l'envoi : un autre onglet qui reprend en même temps ne
            // renverra pas les mêmes appels (et s'il le fait, l'empreinte
            // dédoublonne). Le prix assumé : un onglet fermé PENDANT la reprise
            // perd ce qu'il n'avait pas encore renvoyé.
            attenteEcrire([]);
            const reste = [];
            const limite = Date.now() - ATTENTE_DUREE_MS;
            try {
                for (const a of liste) {
                    if (!a || !a.dateMs || a.dateMs < limite) continue;
                    try {
                        await envoyerAppel(a);
                    } catch (e) {
                        if (e instanceof ConnectionLostError) reste.push(a);
                        // Un refus du serveur ne se corrigera pas en renvoyant : abandonné.
                    }
                }
            } finally {
                if (reste.length) attenteEcrire(attenteLire().concat(reste));
                repriseEnCours = false;
            }
        }

        function logCall(number, callType, durationSec, diagnostic) {
            const a = {
                number, callType, duration: durationSec,
                dateMs: Date.now(), diagnostic: diagnostic || null,
            };
            envoyerAppel(a).then(
                () => reprendreAttente(),
                (e) => {
                    if (e instanceof ConnectionLostError) {
                        attenteEcrire(attenteLire().concat([a]));
                    }
                    /* sinon non bloquant, comme avant */
                });
        }

        function wire(s, dir) {
            session = s;
            state.occupied = true;
            diagNouveau(dir);
            bindRemote();
            diagBrancher(s.connection);
            fastOffer(s);
            s.on("peerconnection", (e) => {
                bindRemote();
                diagBrancher((e && e.peerconnection) || s.connection);
            });
            s.on("accepted", () => { bindRemote(); onEstablished(dir); });
            s.on("confirmed", () => { bindRemote(); onEstablished(dir); });
            s.on("ended", (e) => onEnded(dir, false, e));
            s.on("failed", (e) => onEnded(dir, true, e));
            s.on("hold", () => { if (s === session) state.onHold = s.isOnHold().local; });
            s.on("unhold", () => { if (s === session) state.onHold = s.isOnHold().local; });
        }

        function onEstablished(dir) {
            ring(false);
            state.ringing = false;
            state.ringSilent = false;
            state.inCall = true;
            state.callDir = dir;
            if (!callStartMs) callStartMs = Date.now();
            state.talkingSince = callStartMs;
            if (diag && !diag.etabli) { diag.etabli = true; diagEvenement("sip", "established"); }
        }

        function onEnded(dir, failed, ev) {
            ring(false);
            const dur = callStartMs ? Math.round((Date.now() - callStartMs) / 1000) : 0;
            const number = state.peerNumber;
            // journalise : entrant décroché / sortant / manqué
            let ct = dir === "incoming" ? "incoming" : "outgoing";
            if (dir === "incoming" && !callStartMs) ct = "missed";
            const rapport = diagFinir(ev, failed);
            // Pris par un autre poste : ce n'est pas un appel manqué, et ce poste-ci
            // n'a rien à en dire. Le relevé du central journalise l'appel répondu.
            const ailleurs = ct === "missed" && appelPrisAilleurs(ev && ev.message);
            if (number && !ailleurs) logCall(number, ct, dur, rapport);
            // ⚠️ Un appel refusé par le PBX repartait EN SILENCE : le panneau
            // revenait au repos sans un mot, ce qui se lit comme « le téléphone
            // ne compose pas ». On dit toujours pourquoi, sauf si c'est nous qui
            // avons raccroché avant que ça décroche.
            const cause = (ev && ev.cause) || "";
            if (failed && dir === "outgoing" && cause !== "Canceled") {
                // `cause` vient de JsSIP (anglais technique) : laissé tel quel.
                avis(
                    cause
                        ? _t("Call to %(number)s failed (%(cause)s).", { number, cause })
                        : _t("Call to %s failed.", number),
                    { type: "warning" });
            }
            callStartMs = 0;
            state.talkingSince = 0;
            session = null;
            const etaitConf = !!conf;
            const muet = state.muted;
            const parti = state.peerName || formatNumber(number);
            const fin = defaireConference(muet);
            if (consult && !consultTransfere && !finConference) {
                // L'appelant mis en attente a raccroché pendant la consultation :
                // la conversation avec la personne consultée devient l'appel.
                promouvoirConsult();
                if (etaitConf) {
                    const promu = session;
                    state.muted = muet;
                    fin.then(() => garderSourdine(promu, muet));
                    if (ev && ev.originator === "remote") {
                        avis(_t("%s left the conference.", parti), { type: "info" });
                    }
                }
                return;
            }
            finConference = false;
            state.occupied = false;
            state.onHold = false;
            state.ringSilent = false;
            state.inCall = false;
            state.ringing = false;
            state.callDir = null;
            state.peerName = "";
            state.peerNumber = "";
            state.partnerId = false;
            state.muted = false;
            state.transferring = false;
        }

        // ---------- UA ----------
        function buildUA(cfg) {
            const sock = new JsSIP.WebSocketInterface(cfg.ws_uri);
            ua = new JsSIP.UA({
                sockets: [sock],
                uri: cfg.sip_uri,
                password: cfg.password,
                register: true,
                register_expires: 120,
                session_timers: false,
                connection_recovery_min_interval: 2,
                connection_recovery_max_interval: 15,
            });
            // Un UA arrêté (onglet devenu suiveur) envoie encore ses derniers
            // événements : ils ne doivent plus écrire l'état partagé.
            const moi = ua;
            ua.on("connecting", () => { if (ua !== moi) return; state.status = "connecting"; });
            ua.on("connected", () => { if (ua !== moi) return; state.status = "connecting"; diagEvenement("ws", "connected"); });
            ua.on("disconnected", () => { if (ua !== moi) return; state.status = "connecting"; diagEvenement("ws", "disconnected"); });
            ua.on("registered", () => { if (ua !== moi) return; state.status = "registered"; });
            ua.on("unregistered", () => { if (ua !== moi) return; state.status = "connecting"; });
            ua.on("registrationFailed", (e) => {
                if (ua !== moi) return;
                state.status = "failed";
                // Le repli se traduit à part : un `_t` passé en argument n'est pas extrait.
                const repli = _t("authentication");
                notification.add(_t("Phone connection failed: %s",
                    (e && e.cause) || repli), { type: "danger" });
            });
            // MWI : JsSIP 3.11.1 n'implémente pas message-summary. Le compteur de la
            // messagerie vient donc d'Odoo (voir startVoicemail plus bas).
            ua.on("newRTCSession", (e) => {
                if (ua !== moi) return;
                if (e.originator === "local" && consultEnAttente) {
                    consultEnAttente = false;
                    brancherConsult(e.session);
                    return;
                }
                if (session) { try { e.session.terminate(); } catch (x) { /* */ } return; }
                if (e.originator === "remote") {
                    const from = (e.request.from.uri && e.request.from.uri.user) ||
                        e.request.from.display_name || "";
                    // Ne pas déranger : le PBX marque l'appel
                    // « silent » quand le réglage de la personne le veut. On le
                    // montre, sans un son.
                    let muet = false;
                    try { muet = String(e.request.getHeader("X-BF-Ring") || "").toLowerCase() === "silent"; }
                    catch (x) { /* en-tête absent */ }
                    state.peerNumber = from;
                    state.callDir = "incoming";
                    state.ringSilent = muet;
                    state.ringing = true;
                    if (!muet) ring(true);
                    notifyIncoming(from, muet);
                    resolveCaller(from).then((r) => {
                        state.peerName = r.name || "";
                        state.partnerId = r.partner_id || false;
                    });
                    wire(e.session, "incoming");
                } else {
                    wire(e.session, "outgoing");
                }
            });
            ua.start();
        }

        // ---------- messagerie vocale ----------
        // Le compteur vient d'Odoo, pas du PBX : JsSIP 3.11.1 ne sait pas lire
        // le MWI. Une lecture au démarrage, puis le bus à chaque arrivée,
        // écoute ou retrait (canal « bf_softphone/voicemail »).
        let vmStarted = false;
        async function refreshVoicemail() {
            try {
                const r = await orm.call("res.users", "softphone_voicemail_state", []);
                state.voicemail = r.unheard || 0;
                state.hasGreeting = !!r.has_greeting;
                state.greetingVersion = r.greeting_version || "";
            } catch (e) { /* pas de compteur : la bulle reste sans badge */ }
        }
        function startVoicemail() {
            if (vmStarted) return;
            vmStarted = true;
            bus_service.subscribe("bf_softphone/voicemail", (payload) => {
                state.voicemail = (payload && payload.unheard) || 0;
                state.vmTick++;
            });
            bus_service.start();
            refreshVoicemail();
        }

        // ---------- API publique du service ----------
        let initPromise = null;
        function init() {
            // Mémorisé : la bulle et la page Téléphone l'appellent toutes deux.
            // Un échec (config absente, réseau) se retente au prochain appel.
            if (!initPromise) {
                initPromise = initUneFois().then((r) => { if (!r) initPromise = null; return r; },
                    (e) => { initPromise = null; throw e; });
            }
            return initPromise;
        }

        async function initUneFois() {
            state.available = await user.hasGroup("bf_softphone.group_softphone_user");
            if (!state.available) return false;
            startVoicemail();
            let cfg;
            try {
                cfg = await orm.call("res.users", "get_softphone_config", []);
            } catch (e) {
                state.available = false;
                return false;
            }
            if (!cfg || !cfg.ws_uri) { state.available = false; return false; }
            cfgSIP = cfg;
            iceServers = cfg.ice_servers || [];
            refreshDnd();
            if (MENEUR_POSSIBLE) {
                // Suiveur jusqu'à preuve du contraire : un seul onglet par
                // navigateur s'inscrit au PBX, les autres le reflètent.
                state.role = "follower";
                state.status = "connecting";
                ouvrirCanal();
                demanderVerrou(false);
                poster({ t: "hello" });
            } else {
                await devenirMeneur();
            }
            return true;
        }

        // ---------- meneur entre onglets ----------
        // Avant : chaque onglet ouvert s'inscrivait au PBX (un contact
        // par onglet pour le même poste), et un appel faisait
        // sonner chaque onglet. Maintenant un verrou Web Locks désigne UN
        // onglet par navigateur, le meneur : lui seul tient l'agent SIP, sonne,
        // porte l'audio et journalise. Les autres onglets suivent son état par
        // BroadcastChannel et lui envoient leurs gestes (répondre, composer,
        // raccrocher, transférer). L'onglet meneur fermé, le verrou passe au
        // suivant de la file, qui s'inscrit à son tour.
        // ⚠️ Un AUTRE navigateur (ou l'app) reste un autre poste : le verrou ne
        // traverse pas les profils, et c'est voulu.
        const MENEUR_POSSIBLE = !!(navigator.locks && window.BroadcastChannel);
        const CLE_MENEUR = `bf_softphone:${sessionOdoo.db || ""}:${user.userId || 0}`;
        const RELAIS = ["status", "inCall", "callDir", "peerName", "peerNumber",
            "partnerId", "muted", "transferring", "ringing", "occupied",
            "ringSilent", "onHold", "consulting", "consultNumber", "consultName", "consultTalking",
            "conference", "talkingSince"];
        // L'état d'un onglet qui prend la main : celui d'un poste au repos.
        const REPOS = { status: "connecting", inCall: false, callDir: null, peerName: "",
            peerNumber: "", partnerId: false, muted: false, transferring: false,
            ringing: false, occupied: false, ringSilent: false, onHold: false,
            consulting: false, consultNumber: "", consultName: "", consultTalking: false,
            conference: false, talkingSince: 0 };
        let cfgSIP = null;
        let canal = null;
        let compteurDemandes = 0;
        let detenteur = 0;          // n° de la demande qui tient le verrou (0 : aucune)
        let essaisJsSIP = 0;
        let fileAbort = null;       // demande en file, annulable
        let publieTimer = null;
        let dernierPublie = "";
        let reponseCession = null;  // attente d'un « je cède » du meneur
        let sonneIci = false;       // un suiveur qui sonne à la place du meneur
        let finSonnerie = null;

        /** Avis d'un appel : affiché ici et dans les onglets suiveurs. */
        function avis(message, options) {
            notification.add(message, options);
            if (state.role === "leader") poster({ t: "notif", message: String(message), options });
        }

        function poster(msg) {
            try { if (canal) canal.postMessage(msg); } catch (e) { /* canal fermé */ }
        }

        function instantane() {
            const s = {};
            RELAIS.forEach((k) => { s[k] = state[k]; });
            // Le meneur sans geste de l'usager ne peut pas jouer de son :
            // un suiveur qui en a un sonnera à sa place.
            s.ringOk = !!(ringCtx && ringCtx.state === "running");
            return s;
        }

        // Publier à CHAQUE changement, pas seulement au tic : un onglet caché
        // depuis 5 min n'a plus qu'un tic par minute (throttling intensif de
        // Chrome), et l'appel entrant arrivait aux suiveurs jusqu'à 60 s plus
        // tard. Les messages de la WebSocket, eux, ne sont
        // pas bridés : la microtâche part dans la foulée de l'INVITE.
        let publicationPrevue = false;
        const observateur = reactive(state, () => planifierPublication());
        function abonner() { RELAIS.forEach((k) => observateur[k]); }
        abonner();   // sans une première lecture, l'observateur n'entend rien
        function planifierPublication() {
            abonner();
            if (publicationPrevue) return;
            publicationPrevue = true;
            queueMicrotask(() => { publicationPrevue = false; publier(false); });
        }

        function publier(force) {
            if (state.role !== "leader") return;
            const s = instantane();
            const j = JSON.stringify(s);
            if (!force && j === dernierPublie) return;
            dernierPublie = j;
            poster({ t: "state", s });
        }

        function ouvrirCanal() {
            canal = new BroadcastChannel(CLE_MENEUR);
            canal.onmessage = (ev) => {
                const m = ev.data || {};
                if (m.t === "hello") {
                    publier(true);
                } else if (m.t === "state" && state.role === "follower") {
                    const s = m.s || {};
                    RELAIS.forEach((k) => { if (k in s) state[k] = s[k]; });
                    sonnerieSuiveur(s);
                } else if (m.t === "cmd" && state.role !== "follower") {
                    executer(m.cmd, m.args || []);
                } else if (m.t === "yield?" && state.role === "leader") {
                    // On ne cède JAMAIS pendant un appel ou une sonnerie :
                    // voler le verrou couperait l'appel.
                    poster({ t: "yield", ok: !session && !state.ringing && !state.occupied });
                } else if (m.t === "notif" && state.role === "follower") {
                    notification.add(m.message, m.options || {});
                } else if (m.t === "yield" && reponseCession) {
                    reponseCession(!!m.ok);
                }
            };
        }

        function demanderVerrou(voler) {
            if (!MENEUR_POSSIBLE) return;
            if (fileAbort) { fileAbort.abort(); fileAbort = null; }
            const ctrl = voler ? null : new AbortController();
            if (ctrl) fileAbort = ctrl;
            const jeton = ++compteurDemandes;
            const opts = voler ? { steal: true } : { signal: ctrl.signal };
            navigator.locks.request(CLE_MENEUR, opts, () => {
                if (ctrl && fileAbort === ctrl) fileAbort = null;
                detenteur = jeton;
                devenirMeneur();
                // Tenu jusqu'à la fermeture de l'onglet, ou jusqu'au vol par
                // la page Téléphone.
                return new Promise(() => {});
            }).catch(() => {
                if (ctrl && ctrl.signal.aborted) return;   // demande annulée par nous
                if (detenteur === jeton) {
                    // Verrou volé par un autre onglet : rendre la main.
                    detenteur = 0;
                    cederLaMain();
                } else if (detenteur) {
                    // Une autre demande de CET onglet tient le verrou (vol par
                    // nous-mêmes) : rien à rendre, rien à redemander.
                    return;
                }
                // Repli : se remettre en file, sans boucler sur une erreur.
                setTimeout(() => { if (!detenteur && !fileAbort) demanderVerrou(false); }, 1000);
            });
        }

        async function devenirMeneur() {
            const premiere = state.role !== "leader" && state.role !== "solo";
            state.role = MENEUR_POSSIBLE ? "leader" : "solo";
            if (sonneIci) arreterSonnerieSuiveur();
            if (premiere && !ua) {
                // Un suiveur promu garde sinon l'appel copié du meneur parti
                // (fermé pendant une sonnerie) : panneau figé sur « Appel
                // entrant », numéroteur bloqué, page Téléphone en attente sans
                // fin.
                Object.assign(state, REPOS);
            }
            if (!JsSIP) {
                // chargement paresseux de JsSIP — le meneur seulement
                try {
                    await loadJS("/bf_softphone/static/src/lib/jssip.min.js");
                    JsSIP = window.JsSIP;
                    essaisJsSIP = 0;
                } catch (e) {
                    // Réseau coupé ou 503 d'une mise à jour du serveur au moment de la relève : on
                    // garde le verrou et on retente, sinon plus aucun onglet ne
                    // s'inscrirait.
                    essaisJsSIP += 1;
                    const delai = Math.min(30000, 2000 * essaisJsSIP);
                    setTimeout(() => { if (state.role !== "follower" && !JsSIP) devenirMeneur(); }, delai);
                    return;
                }
            }
            if (state.role === "follower") return;   // volé pendant le chargement
            if (!ua) {
                state.status = "connecting";
                buildUA(cfgSIP);
            }
            reprendreAttente();
            // Filet seulement : la publication part à chaque changement.
            if (MENEUR_POSSIBLE && !publieTimer) publieTimer = setInterval(() => publier(false), 1000);
            publier(true);
        }

        function cederLaMain() {
            state.role = "follower";
            if (publieTimer) { clearInterval(publieTimer); publieTimer = null; }
            ring(false);
            if (ua) {
                // stop() désinscrit le contact : le PBX ne le compose plus.
                try { ua.stop(); } catch (e) { /* */ }
                ua = null;
            }
            session = null;
            consult = null;
            consultEnAttente = false;
            state.occupied = false;
            poster({ t: "hello" });
        }

        /** La page Téléphone prend la main, sauf pendant un appel ailleurs. */
        async function prendreLaMain() {
            if (!MENEUR_POSSIBLE || state.role === "leader") return true;
            await init();
            if (state.role === "leader") return true;
            const ok = await new Promise((resolve) => {
                // Personne ne répond : pas de meneur vivant, le vol ne coupe
                // rien... sauf si l'état reflété dit un appel : un meneur occupé
                // à rendre ne répond pas toujours à temps.
                const t = setTimeout(() => resolve(!state.inCall && !state.ringing && !state.occupied), 1500);
                reponseCession = (v) => { clearTimeout(t); resolve(v); };
                poster({ t: "yield?" });
            });
            reponseCession = null;
            // Le verrou a pu nous revenir pendant l'attente (aucun autre onglet) :
            // le voler à nous-mêmes couperait l'inscription pour rien.
            if (state.role === "leader") return true;
            if (!ok) return false;
            demanderVerrou(true);
            return true;
        }

        // Le meneur sans son (aucun geste de l'usager dans son onglet) : UN
        // suiveur qui en a un sonne à sa place. Le verrou « :sonnerie » garde
        // la règle d'une seule sonnerie par navigateur.
        function sonnerieSuiveur(s) {
            const doit = !!(s.ringing && !s.ringOk && !s.ringSilent);
            if (doit && !sonneIci && ringCtx && ringCtx.state === "running") {
                navigator.locks.request(CLE_MENEUR + ":sonnerie", { ifAvailable: true }, (lock) => {
                    if (!lock || !state.ringing) return;
                    sonneIci = true;
                    ring(true);
                    return new Promise((r) => { finSonnerie = r; });
                });
            } else if (!doit && sonneIci) {
                arreterSonnerieSuiveur();
            }
        }

        function arreterSonnerieSuiveur() {
            sonneIci = false;
            ring(false);
            if (finSonnerie) { finSonnerie(); finSonnerie = null; }
        }

        function executer(cmd, args) {
            const f = { callNumber, answer, hangup, toggleMute, sendDTMF, transfer,
                toggleHold, startConsult, completeTransfer, cancelConsult, mergeConsult,
                applyAudio: appliquerSortieAppel }[cmd];
            if (f) f(...args);
        }

        async function autoriserMicroIci() {
            try {
                const p = navigator.permissions && await navigator.permissions.query({ name: "microphone" });
                if (p && p.state === "granted") return;
            } catch (e) { /* requête non prise en charge : on demande */ }
            try {
                const flux = await navigator.mediaDevices.getUserMedia({ audio: true });
                flux.getTracks().forEach((t) => t.stop());
            } catch (e) { /* refusé : le meneur le dira en échouant */ }
        }

        /** Un geste d'un suiveur part au meneur ; ailleurs il s'exécute ici. */
        function viaMeneur(cmd, f) {
            return (...args) => {
                if (state.role === "follower") {
                    poster({ t: "cmd", cmd, args });
                    return true;
                }
                return f(...args);
            };
        }

        // Le meneur qui s'en va se désinscrit tout de suite : sans cela le PBX
        // garde son contact jusqu'à l'échéance (120 s) et le compose en vain.
        window.addEventListener("pagehide", () => {
            if (ua) { try { ua.stop(); } catch (e) { /* */ } ua = null; }
        });
        // Page rendue par le cache avant/arrière : le meneur se réinscrit.
        window.addEventListener("pageshow", (ev) => {
            if (ev.persisted && state.role !== "follower" && !ua && cfgSIP && JsSIP) {
                state.status = "connecting";
                buildUA(cfgSIP);
            }
        });

        // ⚠️ Le plan de numérotation du PBX ne connaît PAS le « + » : ses motifs
        // sont _1NXXNXXXXXX et _NXXNXXXXXX. Or les fiches contact, le journal
        // d'appels et les liens tel: portent tous de l'E.164 (« +1 514-555-0123 »).
        // Sans cette normalisation, tout ce qui ne venait pas du clavier partait
        // en INVITE vers « +1… » et Asterisk répondait 404 « extension not found
        // in context from-internal » — donc le téléphone ne composait rien.
        // Même règle que côté serveur (res_users._softphone_nanpa + lstrip("+")).
        function dialTarget(raw) {
            // Un numéro noté « 418-555-0100 Ext:121 », « (450) 555-0188 # 220 »
            // ou « 514-555-0143 (250) » ne se compose pas d'un bloc : sans cette
            // coupure, les chiffres du poste interne se collaient au numéro.
            // ⚠️ On ne coupe QUE si le début porte déjà un numéro complet, pour
            // ne jamais amputer un code court (*97, #, 1001).
            let cut = String(raw || "");
            const ext = cut.match(
                /^(.*?)(?:\s*(?:ext|extension|poste|x|#)[.:-]?\s*\d+|\s*\(\d+\))\s*$/i);
            if (ext && ext[1].replace(/\D/g, "").length >= 10) cut = ext[1];
            const s = cut.replace(/[^0-9*#+]/g, "");
            if (!s.startsWith("+")) return s;   // postes, codes *, 10 ou 11 chiffres
            const d = s.slice(1).replace(/\D/g, "");
            // Hors NANPA, l'international est bloqué en amont (par le trunk) :
            // autant le dire ici plutôt que de laisser le PBX refuser en silence.
            return /^1[2-9]\d{2}[2-9]\d{6}$/.test(d) ? d : "";
        }

        function callNumber(raw) {
            const n = dialTarget(raw);
            if (!n) {
                // Ici et pas par avis() : seul l'onglet où l'on a composé le dit.
                notification.add(
                    _t("Number cannot be dialed: only North American numbers are supported (\"%s\").",
                        String(raw || "").trim()),
                    { type: "warning" });
                return;
            }
            if (!ua) return;
            if (session) {
                // Un lien tel: relayé pendant un appel écrasait le numéro de
                // l'appel en cours, et le journal notait le mauvais.
                avis(_t("Hang up the current call before dialing another number."), { type: "warning" });
                return;
            }
            state.peerNumber = n;
            state.callDir = "outgoing";
            resolveCaller(n).then((r) => {
                state.peerName = r.name || "";
                state.partnerId = r.partner_id || false;
            });
            const domain = ua.configuration.uri.host;
            ua.call("sip:" + n + "@" + domain, Object.assign({ pcConfig: pcConfig() }, mediaOpts()));
        }

        function answer() {
            if (session) session.answer(Object.assign({ pcConfig: pcConfig() }, mediaOpts()));
        }
        function hangup() {
            // En consultation, « Raccrocher » quitte la personne consultée et
            // ramène l'appelant mis en attente, comme sur un poste de bureau.
            // En conférence, il raccroche pour tout le monde.
            if (consult && conf) {
                finConference = true;
                [consult, session].forEach((x) => { try { if (x && !x.isEnded()) x.terminate(); } catch (e) { /* */ } });
                return;
            }
            if (consult) { try { consult.terminate(); } catch (e) { /* */ } return; }
            if (session) session.terminate();
        }
        function toggleMute() {
            // Pendant une consultation, couper le micro visait l'appelant en
            // attente, pas le collègue : le bouton est grisé et
            // le geste relayé ne fait rien.
            // En conférence, le micro passe par le mélangeur : on coupe son gain.
            if (conf) {
                state.muted = !state.muted;
                conf.gain.gain.value = state.muted ? 0 : 1;
                return;
            }
            if (!session || consult) return;
            if (session.isMuted().audio) { session.unmute({ audio: true }); state.muted = false; }
            else { session.mute({ audio: true }); state.muted = true; }
        }
        function sendDTMF(k) {
            // En consultation, les touches vont à la personne consultée.
            const cible = consult || session;
            if (cible) { try { cible.sendDTMF(k); } catch (e) { /* */ } }
        }

        // ---------- transfert direct vers un collègue ----------
        // REFER au PBX : Asterisk compose le poste cible dans le contexte de
        // NOTRE poste (from-internal), relie le correspondant, puis raccroche
        // notre jambe. Postes seulement : transférer vers un numéro externe ferait
        // sortir le correspondant par le tronc avec son propre afficheur, que
        // VoIP.ms refuse (cf. [from-clicktocall]).
        // ---------- attente et transfert accompagné ----------
        let consult = null;            // session de consultation (JsSIP)
        let consultEnAttente = false;  // ua.call lancé, newRTCSession pas encore reçu
        let consultDebutMs = 0;
        let consultTransfere = false;

        function toggleHold() {
            if (!session || !state.inCall || consult) return false;
            try {
                if (session.isOnHold().local) session.unhold();
                else session.hold();
            } catch (e) {
                return false;
            }
            return true;
        }

        function cibleConsult(raw) {
            const court = String(raw || "").replace(/\D/g, "");
            if (/^\d{3,6}$/.test(court)) return court;
            return dialTarget(raw);
        }

        /** Mettre l'appel en attente et appeler quelqu'un pour l'annoncer. */
        function startConsult(raw, label) {
            const n = cibleConsult(raw);
            if (!ua || !session || !state.inCall || consult || consultEnAttente || !n) return false;
            // JsSIP refuse (false) une mise en attente pendant une renégociation :
            // sans attente, l'appelant entendrait l'annonce.
            try {
                if (!session.isOnHold().local && !session.hold()) {
                    avis(_t("The caller could not be put on hold: try again in a moment."), { type: "warning" });
                    return false;
                }
            } catch (e) { return false; }
            state.consultNumber = n;
            state.consultName = label || "";
            state.consultTalking = false;
            state.consulting = true;
            consultTransfere = false;
            finConference = false;
            consultEnAttente = true;
            const domain = ua.configuration.uri.host;
            try {
                ua.call("sip:" + n + "@" + domain, Object.assign({ pcConfig: pcConfig() }, mediaOpts()));
            } catch (e) {
                consultEnAttente = false;
                finConsult(null);
                return false;
            }
            return true;
        }

        function brancherConsult(s) {
            consult = s;
            consultDebutMs = 0;
            fastOffer(s);
            const ecouter = () => {
                if (conf) return;   // en conférence, l'oreille est au mélangeur
                const flux = fluxDe(s);
                if (flux) remoteAudio.srcObject = flux;
                appliquerSortieAppel();
            };
            const brancherPc = (pc) => {
                if (pc) pc.ontrack = () => { if (s === consult || s === session) ecouter(); };
            };
            brancherPc(s.connection);
            s.on("peerconnection", (e) => brancherPc(e && e.peerconnection));
            // Promue en appel principal (l'appelant a raccroché), elle peut à son
            // tour être mise en attente.
            s.on("hold", () => { if (s === session) state.onHold = s.isOnHold().local; });
            s.on("unhold", () => { if (s === session) state.onHold = s.isOnHold().local; });
            const monte = () => {
                if (s === consult) {
                    state.consultTalking = true;
                    if (!consultDebutMs) consultDebutMs = Date.now();
                    ecouter();
                } else if (s === session) {
                    onEstablished("outgoing");
                }
            };
            s.on("accepted", monte);
            s.on("confirmed", monte);
            const fin = (failed, ev) => {
                if (s === consult) finConsult(ev, failed);
                else if (s === session) onEnded("outgoing", failed, ev);
            };
            s.on("ended", (ev) => fin(false, ev));
            s.on("failed", (ev) => fin(true, ev));
        }

        function finConsult(ev, failed) {
            const etaitConf = !!conf;
            const muet = state.muted;
            const fin = defaireConference(muet);
            const numero = state.consultNumber;
            const nom = state.consultName || formatNumber(numero);
            const dur = consultDebutMs ? Math.round((Date.now() - consultDebutMs) / 1000) : 0;
            const transfere = consultTransfere;
            consult = null;
            consultEnAttente = false;
            consultDebutMs = 0;
            state.consulting = false;
            state.consultTalking = false;
            state.consultNumber = "";
            state.consultName = "";
            if (numero && ev) logCall(numero, "outgoing", dur, null);
            // Sortie de conférence : le micro de l'appel reprend l'état affiché,
            // une fois sa propre piste REMISE (replaceTrack est asynchrone :
            // couper avant, c'était couper la piste du mélangeur qu'on jette).
            // Vaut aussi quand un transfert en conférence échoue.
            if (etaitConf) {
                const reste = session;
                fin.then(() => garderSourdine(reste, muet));
            }
            if (transfere || finConference) { finConference = false; return; }
            if (etaitConf && ev && ev.originator === "remote") {
                avis(_t("%s left the conference.", nom), { type: "info" });
            }
            const cause = (ev && ev.cause) || "";
            if (failed && cause && cause !== "Canceled") {
                avis(_t("%(name)s did not answer (%(cause)s): back to the caller.",
                    { name: numero, cause }), { type: "warning" });
            }
            // Retour à l'appelant : son et attente levée.
            if (session) {
                const flux = fluxDe(session);
                if (flux) remoteAudio.srcObject = flux;
                try { if (session.isOnHold().local) session.unhold(); } catch (e) { /* */ }
            }
        }

        function promouvoirConsult() {
            const s = consult;
            consult = null;
            session = s;
            callStartMs = consultDebutMs;
            state.talkingSince = consultDebutMs || Date.now();
            consultDebutMs = 0;
            state.peerNumber = state.consultNumber;
            state.peerName = state.consultName;
            state.partnerId = false;
            state.callDir = "outgoing";
            state.inCall = state.consultTalking;
            state.onHold = false;
            state.muted = false;
            state.transferring = false;
            state.consulting = false;
            state.consultTalking = false;
            state.consultNumber = "";
            state.consultName = "";
            state.occupied = true;
            const flux = fluxDe(s);
            if (flux) remoteAudio.srcObject = flux;
        }

        /** Relier l'appelant en attente à la personne consultée. */
        function completeTransfer() {
            if (!session || !consult || !state.consultTalking) return false;
            if (consultTransfere || state.transferring) return false;   // double clic, ordre relayé deux fois
            if (conf && !state.conference) return false;                 // fusion en cours
            const enCours = session;
            const autre = consult;
            const nom = state.consultName || state.consultNumber;
            state.transferring = true;
            diagEvenement("transfer", "attended");
            const rate = (cause) => {
                state.transferring = false;
                consultTransfere = false;
                // La consultation a fini pendant le transfert (le collègue a
                // raccroché) : finConsult n'a rien repris, on le fait ici, sinon
                // l'appelant restait en musique d'attente.
                if (!consult && session === enCours) {
                    const flux = fluxDe(enCours);
                    if (flux) remoteAudio.srcObject = flux;
                    try { if (enCours.isOnHold().local) enCours.unhold(); } catch (e) { /* */ }
                }
                avis(
                    cause
                        ? _t("Transfer to %(name)s failed (%(cause)s).", { name: nom, cause })
                        : _t("Transfer to %s failed.", nom),
                    { type: "warning" });
            };
            consultTransfere = true;
            try {
                // REFER avec Replaces : le PBX relie les deux autres et raccroche
                // nos deux jambes ; sinon on le fait après l'accord.
                enCours.refer(autre.remote_identity.uri, {
                    replaces: autre,
                    eventHandlers: {
                        requestFailed: (e) => rate((e && e.cause) || ""),
                        accepted: () => {
                            avis(_t("Call transferred to %s.", nom), { type: "success" });
                            setTimeout(() => {
                                [autre, enCours].forEach((x) => {
                                    try { if (!x.isEnded()) x.terminate(); } catch (e) { /* */ }
                                });
                            }, 1500);
                        },
                        failed: (e) => rate((e && e.cause) || ""),
                    },
                });
            } catch (e) {
                rate(String((e && e.message) || ""));
                return false;
            }
            return true;
        }

        // ---------- conférence à trois ----------
        // Le PBX ne réunit rien : deux appels SIP distincts vivent dans l'onglet
        // et c'est lui qui mélange. L'appelant reçoit notre micro et la voix de
        // la personne consultée, celle-ci reçoit notre micro et la voix de
        // l'appelant. Nous les entendons par deux éléments audio ordinaires (et
        // non par le mélangeur) : l'annulation d'écho de Chrome garde ainsi sa
        // référence, sinon chacun s'entendrait en écho sur haut-parleurs.
        //
        // ⚠️ Deux pièges du vrai navigateur, que la doublure des essais
        // imite :
        // - `sender.replaceTrack(t)` ne change `sender.track` qu'à la promesse ;
        // - JsSIP (hold, unhold, mute) agit par `track.enabled` sur la piste
        //   ENVOYÉE du moment, selon son drapeau `_audioMuted`.
        let conf = null;            // { ctx, gain, originaux, oreille }
        let finConference = false;  // « Raccrocher » en conférence : personne n'est promu
        const ATTENTE_AUDIO_MS = 1500;

        function senderAudio(s) {
            try {
                return s.connection.getSenders().find((x) => x.track && x.track.kind === "audio") || null;
            } catch (e) {
                return null;
            }
        }

        /** Micro coupé ou non, sur la piste que l'appel envoie VRAIMENT. */
        function garderSourdine(s, muet) {
            if (!s || s !== session) return;
            try {
                if (s.isEnded()) return;
                const coupe = s.isMuted().audio;
                if (muet && !coupe) s.mute({ audio: true });
                else if (!muet && coupe) s.unmute({ audio: true });
            } catch (e) { /* */ }
            state.muted = !!muet;
        }

        /** Un contexte audio qui tourne, ou null : jamais d'attente sans fin. */
        async function contexteAudio(Ctx) {
            const ctx = new Ctx();
            if (ctx.state !== "running") {
                // Onglet meneur jamais cliqué (fusion commandée d'un suiveur) :
                // resume() reste en attente pour toujours.
                await Promise.race([ctx.resume().catch(() => {}),
                    new Promise((ok) => setTimeout(ok, ATTENTE_AUDIO_MS))]);
            }
            if (ctx.state === "running") return ctx;
            try { ctx.close().catch(() => {}); } catch (e) { /* */ }
            return null;
        }

        /** Réunir l'appelant en attente et la personne consultée. */
        async function mergeConsult() {
            if (!session || !consult || !state.consultTalking || state.transferring || conf) return false;
            const Ctx = window.AudioContext || window.webkitAudioContext;
            const sA = senderAudio(session);
            const sB = senderAudio(consult);
            const fA = fluxDe(session);
            const fB = fluxDe(consult);
            if (!Ctx || !sA || !sB || !fA || !fB) {
                avis(_t("This browser cannot hold a conference: connect them instead."), { type: "warning" });
                return false;
            }
            const enCours = session;
            const autre = consult;
            const muet = state.muted;
            // Garde posée AVANT tout await : un double clic ou un ordre relayé
            // deux fois s'arrête ici.
            const c = { ctx: null, gain: null, originaux: [[sA, sA.track, enCours], [sB, sB.track, autre]], oreille: null };
            conf = c;
            finConference = false;
            const vivant = () => conf === c && session === enCours && consult === autre;
            const abandon = (msg) => {
                if (conf === c) defaireConference(muet);
                if (msg) avis(msg, { type: "warning" });
                return false;
            };
            try {
                const ctx = await contexteAudio(Ctx);
                if (!ctx) {
                    return abandon(_t("The browser blocked the sound of this tab: click anywhere in the tab that holds the phone, then merge again."));
                }
                c.ctx = ctx;
                if (!vivant()) return abandon();
                c.gain = ctx.createGain();
                c.gain.gain.value = muet ? 0 : 1;
                ctx.createMediaStreamSource(new MediaStream([sB.track])).connect(c.gain);
                const deA = ctx.createMediaStreamSource(fA);
                const deB = ctx.createMediaStreamSource(fB);
                const versA = ctx.createMediaStreamDestination();
                const versB = ctx.createMediaStreamDestination();
                c.gain.connect(versA);
                deB.connect(versA);
                c.gain.connect(versB);
                deA.connect(versB);
                // Notre oreille : l'appelant dans l'élément du panneau, la personne
                // consultée dans un second, sur la même sortie. Un flux distant
                // branché à un élément qui joue sert aussi WebAudio dans Chrome.
                const oreille = new Audio();
                oreille.autoplay = true;
                oreille.srcObject = fB;
                c.oreille = oreille;
                if (SORTIE_APPEL) { try { oreille.setSinkId(audioPrefs().call || "").catch(() => {}); } catch (e) { /* */ } }
                oreille.play().catch(() => {});
                remoteAudio.srcObject = fA;
                appliquerSortieAppel();
                // Les pistes du mélangeur partent AVANT que l'appelant sorte de
                // l'attente : un mélange qui cale ne lui fait jamais entendre la
                // conversation avec le collègue.
                await sA.replaceTrack(versA.stream.getAudioTracks()[0]);
                if (!vivant()) return abandon();
                await sB.replaceTrack(versB.stream.getAudioTracks()[0]);
                if (!vivant()) return abandon();
                // La sourdine vit dans le gain : le drapeau de JsSIP de l'appel doit
                // dire « actif », sinon une attente posée ou levée par l'autre bout
                // couperait la piste du mélange. L'appelant est
                // encore en attente : unmute ne touche aucune piste.
                try { if (enCours.isMuted().audio) enCours.unmute({ audio: true }); } catch (e) { /* */ }
                if (enCours.isOnHold().local && !enCours.unhold()) {
                    return abandon(_t("The caller could not be taken off hold: try again in a moment."));
                }
                state.conference = true;
                state.onHold = false;
                state.muted = muet;
                diagEvenement("conference", "merged");
                return true;
            } catch (e) {
                return abandon(_t("The conference could not start: %s", String((e && e.message) || e)));
            }
        }

        /** Rendre à chaque appel son propre micro et fermer le mélangeur.
         *  Rend une promesse : la sourdine s'applique APRÈS les replaceTrack. */
        function defaireConference(muet = state.muted) {
            if (!conf) return Promise.resolve();
            const c = conf;
            conf = null;
            state.conference = false;
            // Toujours remettre, sans regarder sender.track : un replaceTrack du
            // mélange encore en vol aboutirait après nous. Les
            // remplacements d'un même émetteur passent dans l'ordre.
            const remises = c.originaux.map(([snd, piste, s]) => {
                if (!piste || piste.readyState === "ended") return Promise.resolve();
                // Un appel encore en attente (fusion abandonnée) garde son micro
                // coupé, comme JsSIP l'avait laissé.
                let attente = false;
                try { attente = s.isOnHold().local; } catch (e) { /* */ }
                piste.enabled = !muet && !attente;
                try { return snd.replaceTrack(piste).catch(() => {}); } catch (e) { return Promise.resolve(); }
            });
            if (c.oreille) { try { c.oreille.pause(); c.oreille.srcObject = null; } catch (e) { /* */ } }
            if (c.ctx) { try { c.ctx.close().catch(() => {}); } catch (e) { /* */ } }
            return Promise.all(remises);
        }

        function cancelConsult() {
            if (!consult) return false;
            try { consult.terminate(); } catch (e) { finConsult(null); }
            return true;
        }

        // ---------- ne pas déranger ----------
        async function refreshDnd() {
            try { state.dnd = await orm.call("res.users", "softphone_dnd_state", []); }
            catch (e) { /* serveur plus ancien : réglages cachés */ }
        }
        async function setDnd(origin, action) {
            state.dnd = await orm.call("res.users", "softphone_dnd_set", [origin, action]);
        }
        // Le mode s'arme ailleurs (menu de l'usager, rencontre, heures calmes) :
        // bf_email_management pousse ce canal à chaque bascule.
        bus_service.subscribe("bf_dnd/state", () => { if (state.available) refreshDnd(); });

        function transfer(ext, label) {
            const cible = String(ext || "").replace(/\D/g, "");
            if (!session || !state.inCall || consult || !/^\d{3,6}$/.test(cible)) return false;
            const domain = ua.configuration.uri.host;
            const nom = label || cible;
            const enCours = session;
            state.transferring = true;
            diagEvenement("transfer", cible);
            const rate = (cause) => {
                state.transferring = false;
                avis(
                    cause
                        ? _t("Transfer to %(name)s failed (%(cause)s).", { name: nom, cause })
                        : _t("Transfer to %s failed.", nom),
                    { type: "warning" });
            };
            try {
                enCours.refer("sip:" + cible + "@" + domain, {
                    eventHandlers: {
                        requestFailed: (e) => rate((e && e.cause) || ""),
                        // NOTIFY 2xx : le collègue est relié. Asterisk raccroche
                        // d'habitude notre jambe tout seul ; sinon on le fait.
                        accepted: () => {
                            avis(_t("Call transferred to %s.", nom), { type: "success" });
                            setTimeout(() => {
                                if (session === enCours) { try { enCours.terminate(); } catch (e) { /* */ } }
                            }, 1500);
                        },
                        failed: (e) => rate((e && e.cause) || ""),
                    },
                });
            } catch (e) {
                rate(String((e && e.message) || ""));
                return false;
            }
            return true;
        }

        return {
            state,
            init,
            claimLeadership: prendreLaMain,
            // Le numéro se vérifie dans l'onglet où on le compose : l'avertissement
            // doit s'y afficher, pas chez le meneur.
            callNumber: (raw) => {
                if (state.role === "follower" && dialTarget(raw)) {
                    poster({ t: "cmd", cmd: "callNumber", args: [raw] });
                    return true;
                }
                return callNumber(raw);
            },
            answer: async (...args) => {
                if (state.role === "follower") {
                    // Le micro se demande dans l'onglet où l'on clique : chez un
                    // meneur caché, la demande restait invisible et l'appel ne
                    // décrochait pas. Accordé ici, il l'est
                    // pour le site, donc pour le meneur.
                    await autoriserMicroIci();
                    poster({ t: "cmd", cmd: "answer", args });
                    return true;
                }
                return answer(...args);
            },
            hangup: viaMeneur("hangup", hangup),
            toggleMute: viaMeneur("toggleMute", toggleMute),
            sendDTMF: viaMeneur("sendDTMF", sendDTMF),
            transfer: viaMeneur("transfer", transfer),
            toggleHold: viaMeneur("toggleHold", toggleHold),
            startConsult: viaMeneur("startConsult", startConsult),
            completeTransfer: viaMeneur("completeTransfer", completeTransfer),
            cancelConsult: viaMeneur("cancelConsult", cancelConsult),
            mergeConsult: viaMeneur("mergeConsult", mergeConsult),
            listAudioDevices,
            allowDeviceNames,
            setAudioPref,
            refreshDnd,
            setDnd,
            colleagues: () => orm.call("res.users", "softphone_colleagues", []),
            searchContacts: (term) =>
                orm.call("res.users", "softphone_search_contacts", [term]),
            refreshVoicemail,
            voicemailList: () => orm.call("res.users", "softphone_voicemail_list", []),
            voicemailMarkHeard: (id) =>
                orm.call("res.users", "softphone_voicemail_mark_heard", [id]),
            voicemailDiscard: (id) =>
                orm.call("res.users", "softphone_voicemail_discard", [id]),
            async setGreeting(base64) {
                const r = await orm.call("res.users", "softphone_set_greeting", [base64]);
                state.hasGreeting = true;
                state.greetingVersion = r.greeting_version || "";
                return r;
            },
            async clearGreeting() {
                await orm.call("res.users", "softphone_clear_greeting", []);
                state.hasGreeting = false;
                state.greetingVersion = "";
            },
        };
    },
};

registry.category("services").add("bf_softphone", softphoneService);
