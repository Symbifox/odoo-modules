/** @odoo-module **/
import { registry } from "@web/core/registry";
import { user } from "@web/core/user";
import { loadJS } from "@web/core/assets";
import { ConnectionLostError } from "@web/core/network/rpc";
// ⚠️ Renommé : `session` désigne, dans ce service, la session JsSIP en cours.
import { session as sessionOdoo } from "@web/session";
import { reactive } from "@odoo/owl";
import { _t } from "@web/core/l10n/translation";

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
    dependencies: ["orm", "notification"],
    start(env, { orm, notification }) {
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
            voicemail: 0,       // messages en attente (MWI)
            ringing: false,     // appel entrant non décroché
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

        function notifyIncoming(from) {
            try {
                if (window.Notification && Notification.permission === "granted") {
                    liveNotification = new Notification(_t("Incoming call"), {
                        body: from ? _t("from %s", from) : "",
                        tag: "bf-softphone-incoming",
                        requireInteraction: true,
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
                }
                if (ringCtx.state === "suspended") {
                    ringCtx.resume().catch(() => { /* repli visuel */ });
                }
            } catch (e) { /* pas d'audio : la bulle rouge qui secoue reste */ }
        }
        ["pointerdown", "keydown"].forEach((evt) =>
            document.addEventListener(evt, unlockAudio, { once: true, capture: true }));

        function ring(on) {
            try {
                if (on) {
                    if (ringTimer) return;
                    unlockAudio();
                    if (!ringCtx) return;
                    const beat = () => {
                        if (!ringCtx || ringCtx.state !== "running") return;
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
        const media = { mediaConstraints: { audio: true, video: false } };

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
                    remoteAudio.srcObject = e.streams[0];
                };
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
        }

        function onEstablished(dir) {
            ring(false);
            state.ringing = false;
            state.inCall = true;
            state.callDir = dir;
            if (!callStartMs) callStartMs = Date.now();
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
                notification.add(
                    cause
                        ? _t("Call to %(number)s failed (%(cause)s).", { number, cause })
                        : _t("Call to %s failed.", number),
                    { type: "warning" });
            }
            callStartMs = 0;
            session = null;
            state.inCall = false;
            state.ringing = false;
            state.callDir = null;
            state.peerName = "";
            state.peerNumber = "";
            state.partnerId = false;
            state.muted = false;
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
            ua.on("connecting", () => { state.status = "connecting"; });
            ua.on("connected", () => { state.status = "connecting"; diagEvenement("ws", "connected"); });
            ua.on("disconnected", () => { state.status = "connecting"; diagEvenement("ws", "disconnected"); });
            ua.on("registered", () => { state.status = "registered"; });
            ua.on("unregistered", () => { state.status = "connecting"; });
            ua.on("registrationFailed", (e) => {
                state.status = "failed";
                // Le repli se traduit à part : un `_t` passé en argument n'est pas extrait.
                const repli = _t("authentication");
                notification.add(_t("Phone connection failed: %s",
                    (e && e.cause) || repli), { type: "danger" });
            });
            // MWI (badge messagerie vocale) — NON câblé en v1 : JsSIP 3.11.1 n'implémente
            // pas message-summary et répond 481 aux NOTIFY non sollicités. Un vrai badge
            // exigerait un abonnement SUBSCRIBE/NOTIFY (absent de JsSIP) ou un compteur
            // servi par Odoo. Reporté. state.voicemail reste 0 → le badge ne s'affiche pas.
            ua.on("newRTCSession", (e) => {
                if (session) { try { e.session.terminate(); } catch (x) { /* */ } return; }
                if (e.originator === "remote") {
                    const from = (e.request.from.uri && e.request.from.uri.user) ||
                        e.request.from.display_name || "";
                    state.peerNumber = from;
                    state.callDir = "incoming";
                    state.ringing = true;
                    ring(true);
                    notifyIncoming(from);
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

        // ---------- API publique du service ----------
        async function init() {
            if (ua) return true;
            state.available = await user.hasGroup("bf_softphone.group_softphone_user");
            if (!state.available) return false;
            let cfg;
            try {
                cfg = await orm.call("res.users", "get_softphone_config", []);
            } catch (e) {
                state.available = false;
                return false;
            }
            if (!cfg || !cfg.ws_uri) { state.available = false; return false; }
            iceServers = cfg.ice_servers || [];
            // chargement paresseux de JsSIP — première fois seulement
            if (!JsSIP) {
                await loadJS("/bf_softphone/static/src/lib/jssip.min.js");
                JsSIP = window.JsSIP;
            }
            state.status = "connecting";
            buildUA(cfg);
            reprendreAttente();
            return true;
        }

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
            if (!ua) return;
            const n = dialTarget(raw);
            if (!n) {
                notification.add(
                    _t("Number cannot be dialed: only North American numbers are supported (\"%s\").",
                        String(raw || "").trim()),
                    { type: "warning" });
                return;
            }
            state.peerNumber = n;
            state.callDir = "outgoing";
            resolveCaller(n).then((r) => {
                state.peerName = r.name || "";
                state.partnerId = r.partner_id || false;
            });
            const domain = ua.configuration.uri.host;
            ua.call("sip:" + n + "@" + domain, Object.assign({ pcConfig: pcConfig() }, media));
        }

        function answer() {
            if (session) session.answer(Object.assign({ pcConfig: pcConfig() }, media));
        }
        function hangup() { if (session) session.terminate(); }
        function toggleMute() {
            if (!session) return;
            if (session.isMuted().audio) { session.unmute({ audio: true }); state.muted = false; }
            else { session.mute({ audio: true }); state.muted = true; }
        }
        function sendDTMF(k) { if (session) { try { session.sendDTMF(k); } catch (e) { /* */ } } }

        return {
            state,
            init,
            callNumber,
            answer,
            hangup,
            toggleMute,
            sendDTMF,
            searchContacts: (term) =>
                orm.call("res.users", "softphone_search_contacts", [term]),
        };
    },
};

registry.category("services").add("bf_softphone", softphoneService);
