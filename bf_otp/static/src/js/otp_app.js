/** @odoo-module **/

import { Component, onWillStart, onWillUnmount, useState, useRef } from "@odoo/owl";
import { registry } from "@web/core/registry";
import { useService } from "@web/core/utils/hooks";
import { _t } from "@web/core/l10n/translation";
import { browser } from "@web/core/browser/browser";
// 🔴 Importé EN HAUT, jamais par `await import("@web/…")`. Le système de
// modules d'Odoo n'est pas de l'ESM natif : un `import()` dynamique d'un
// spécificateur `@web/…` part au navigateur, qui ne sait pas le résoudre et
// lève « Failed to resolve module specifier ». La fonction ne s'ouvre alors
// jamais, et rien ne le dit à l'écran. Trouvé au navigateur le 2026-09-02 :
// la suppression d'un token n'a jamais fonctionné depuis qu'elle existe.
import { ConfirmationDialog } from "@web/core/confirmation_dialog/confirmation_dialog";
import {
    cryptoAvailable, buildVaultMaterial, unlockVault, encryptText, decryptText,
    deriveKeyBytes, keyFromBytes, wipe,
} from "./otp_crypto";
import {
    webauthnAvailable, enrollPasskey, unlockWithPasskey, PrfNonRendu,
} from "./otp_webauthn";
import { base32Decode, totp, hotp, secondsLeft, parseOtpauth } from "./otp_totp";
import { iconeDe, contraste, chargerIcones } from "./otp_icons";
import {
    construireExport, construireExportClair, lireExport, estUnExportSymbifox,
    PhraseIncorrecte,
} from "./otp_export";
import { estUneMigration, lireMigration } from "./otp_migration";
import {
    genererCode, scellerPourCode, ouvrirAvecCode,
} from "./otp_recovery";

/** Minutes d'inactivité après lesquelles le coffre se referme tout seul.
 *  Un coffre ouvert sur un écran laissé sans surveillance est un coffre ouvert
 *  pour qui passe : la clé vit en mémoire, elle doit en sortir. */
const VERROU_AUTO_MS = 5 * 60 * 1000;
const ITERATIONS = 600000;
// Audit de sécurité, point C : le code de relève vaut la phrase. Copié, il restait
// dans le presse-papiers jusqu'à la copie suivante.
const VIDAGE_CODE_RELEVE_MS = 60 * 1000;

/**
 * Vide le presse-papiers s'il porte encore `valeur`. Au mieux, et dit comme tel.
 *
 * - On ne LIT le presse-papiers que si la permission est déjà accordée : sinon
 *   Chrome la demanderait, à propos de rien que la personne ait fait. Sans elle,
 *   on vide sans comparer, ce qui efface aussi une copie faite depuis : c'est le
 *   prix d'un code qui vaut la phrase, et la notification l'annonce.
 * - ⚠️ L'historique du presse-papiers (Windows, KDE) garde sa propre copie : rien
 *   ne l'atteint depuis une page web. La notification le dit aussi.
 */
async function viderPressePapiers(valeur) {
    const presse = browser.navigator.clipboard;
    try {
        const perm = await browser.navigator.permissions.query({ name: "clipboard-read" });
        if (perm.state === "granted" && (await presse.readText()) !== valeur) {
            return true;
        }
    } catch {
        // Firefox ne connaît pas cette permission : on vide sans comparer.
    }
    try {
        await presse.writeText("");
        return true;
    } catch {
        return false;
    }
}

/**
 * Firefox et Safari refusent d'écrire dans le
 * presse-papiers sans un geste RÉCENT de la personne, et ni un minuteur ni le
 * retour du focus n'en sont un. On attend donc le prochain clic ou la prochaine
 * touche dans la page, et l'écriture part DANS ce geste, sans `await` avant elle
 * (Safari perd l'activation à travers une attente). Dix minutes au plus : passé
 * ce délai, `auBout` est appelé et la personne est prévenue.
 */
function viderAuProchainGeste(auBout, reussi) {
    const limite = Date.now() + 10 * 60 * 1000;
    const finir = () => {
        document.removeEventListener("pointerdown", essai, true);
        document.removeEventListener("keydown", essai, true);
    };
    const essai = () => {
        if (Date.now() > limite) {
            finir();
            auBout();
            return;
        }
        browser.navigator.clipboard.writeText("").then(() => {
            finir();
            reussi();
        }, () => {});
    };
    document.addEventListener("pointerdown", essai, true);
    document.addEventListener("keydown", essai, true);
}

export class BfOtpApp extends Component {
    static template = "bf_otp.App";
    static props = ["*"];

    setup() {
        this.orm = useService("orm");
        this.notification = useService("notification");
        this.dialog = useService("dialog");
        this.passphraseRef = useRef("passphrase");
        this.confirmRef = useRef("confirm");
        // Les textes que le gabarit choisit selon l'état : une chaîne écrite dans une
        // expression OWL (t-esc, t-att-*) ne passe jamais par le catalogue.
        this.txt = {
            revenirPhrase: _t("Back to the passphrase"),
            phrasePerdue: _t("Lost passphrase? Use a recovery code"),
            trieRecent: _t("Sorted by last use, click to sort by name"),
            trieNom: _t("Sorted by name, click to sort by use"),
            recents: _t("Recently used"),
            vueCartes: _t("Card view"),
            vueCompacte: _t("Compact view"),
            retirerFavori: _t("Remove from favorites"),
            mettreFavori: _t("Add to favorites"),
            ressortir: _t("Take out of the archive"),
            ranger: _t("Move to the archive"),
            copier: _t("Copy"),
            afficher: _t("Show"),
            modifierToken: _t("Edit token"),
            ajouterToken: _t("Add a token"),
            laisserVide: _t("Leave empty to keep it unchanged"),
        };

        this.state = useState({
            ready: false,
            secure: cryptoAvailable(),
            vault: null,          // les métadonnées du coffre, jamais la clé
            unlocked: false,
            busy: false,
            error: "",
            tokens: [],           // { ...métadonnées, code, left }
            search: "",
            revealed: {},         // id -> true, pour les jetons sensibles
            showForm: false,
            showImport: false,
            compact: false,
            sortMode: "recent",   // "recent" | "name"
            lookup: [],           // résultats de recherche client/projet
            lookupField: "",      // le champ qu'on est en train de remplir
            passkeyOk: false,     // le navigateur gère-t-il les clés d'accès
            showKeys: false,      // panneau de gestion des clés d'accès
            prfRefus: false,      // le fournisseur a créé la clé sans rendre PRF
            enrolPass: "",
            enrolName: "",
            form: this._formVierge(),
            importText: "",
            importPassword: "",
            importNote: "",       // ce que l'import a compris du fichier
            showExport: false,
            exportPass: "",
            exportConfirm: "",
            // ⚠️ La porte de l'export en clair. Trois choses, pas une : la
            // phrase du COFFRE (ce qu'on sait), un mot à écrire (ce qu'on
            // décide), et l'avertissement déployé au-dessus (ce qu'on lit).
            clairOuvert: false,
            clairPass: "",
            clairMot: "",
            showRecovery: false,  // panneau des codes de relève
            recovName: "",
            recovPass: "",
            recovCode: "",        // montré UNE fois, jamais relu ailleurs
            useRecovery: false,   // l'écran verrouillé demande un code
            recovInput: "",
            showTrash: false,
            trash: [],
            showArchive: false,
        });

        // La clé ne va PAS dans le state : rien qui la porte ne doit finir dans
        // un rendu, un journal, ou l'inspecteur de composants.
        this._key = null;
        this._tick = null;
        this._idleTimer = null;
        this._onActivity = () => this._armerVerrouAuto();
        this._onKey = (ev) => this._clavier(ev);

        onWillStart(async () => {
            // ⚠️ Les deux en parallèle : le catalogue d'icônes est un fichier
            // statique, il n'a pas à faire attendre l'écran de déverrouillage.
            // Et s'il ne vient pas, chaque token garde sa pastille, qui est un
            // repli qui ne rate jamais.
            const [coffre] = await Promise.all([
                this.orm.call("bf.otp.vault", "get_my_vault", []),
                chargerIcones(),
            ]);
            this.state.vault = coffre;
            this.state.passkeyOk = webauthnAvailable();
            this.state.ready = true;
        });

        onWillUnmount(() => this._teardown());
    }

    /**
     * Couleur stable tirée du nom de l'émetteur.
     *
     * ⚠️ Volontairement calculée, et non tirée d'une favicon : aller chercher
     * l'icône d'un service révélerait à ce service — et à qui regarde le
     * réseau — la liste des comptes qu'on protège. Une pastille locale ne dit
     * rien à personne.
     */
    /**
     * L'icône embarquée de l'émetteur, ou `null`.
     *
     * ⚠️ Le catalogue est récupéré une fois, en fichier statique servi par
     * l'instance elle-même. Aucune requête ne part vers le SERVICE : le refus
     * d'aller chercher une favicon tient toujours, et pour la même raison.
     */
    icone(t) {
        return iconeDe(t.issuer);
    }

    chipStyle(t) {
        // Quand on connaît la marque, sa couleur dit le service plus vite que
        // n'importe quelle teinte calculée. Le glyphe passe en noir ou en blanc
        // selon la luminance, sans quoi une marque claire l'avalerait.
        const ic = this.icone(t);
        if (ic) {
            return `background: ${ic.hex}; color: ${contraste(ic.hex)};`;
        }
        const src = (t.issuer || t.name || "?").toLowerCase();
        let h = 0;
        for (let i = 0; i < src.length; i++) {
            h = (h * 31 + src.charCodeAt(i)) % 360;
        }
        return `background: hsl(${h} 55% 42%);`;
    }

    chipText(t) {
        const src = (t.issuer || t.name || "?").trim();
        const mots = src.split(/[\s.\-_@]+/).filter(Boolean);
        return ((mots[0]?.[0] || "?") + (mots[1]?.[0] || "")).toUpperCase();
    }

    _formVierge() {
        return {
            id: null, name: "", issuer: "", secret: "", otp_type: "totp",
            algorithm: "SHA1", digits: 6, period: 30, counter: 0,
            group_name: "", sensitive: false, uri: "",
            partner_id: false, partner_label: "",
            project_id: false, project_label: "",
        };
    }

    // -- cycle de vie du verrou ---------------------------------------------

    _teardown() {
        this._key = null;
        if (this._tick) {
            browser.clearInterval(this._tick);
            this._tick = null;
        }
        if (this._idleTimer) {
            browser.clearTimeout(this._idleTimer);
            this._idleTimer = null;
        }
        for (const evt of ["mousemove", "keydown", "click"]) {
            document.removeEventListener(evt, this._onActivity, true);
        }
        document.removeEventListener("keydown", this._onKey);
    }

    _armerVerrouAuto() {
        if (this._idleTimer) {
            browser.clearTimeout(this._idleTimer);
        }
        this._idleTimer = browser.setTimeout(() => this.lock(true), VERROU_AUTO_MS);
    }

    /**
     * Le clavier, sur un coffre ouvert.
     *
     * ⚠️ On ne détourne JAMAIS une frappe qui vise déjà un champ : sans ce
     * garde, taper « s » dans le formulaire d'ajout viderait la saisie pour
     * remplir la recherche. Même chose pour les raccourcis du système
     * (Ctrl, Cmd, Alt), qui appartiennent au navigateur.
     */
    _clavier(ev) {
        const cible = ev.target;
        const dansUnChamp =
            cible && (cible.tagName === "INPUT" || cible.tagName === "TEXTAREA" ||
                      cible.tagName === "SELECT" || cible.isContentEditable);

        if (ev.key === "Escape") {
            if (this._unPanneauEstOuvert()) {
                this._fermerPanneaux();
            } else if (this.state.search) {
                this.state.search = "";
            } else {
                // Échap sur un coffre au repos referme : c'est le geste qu'on
                // fait en se levant, et il doit avoir un effet utile.
                this.lock();
            }
            ev.preventDefault();
            return;
        }
        if (this._unPanneauEstOuvert()) {
            return;
        }
        if (ev.key === "Enter" && !dansUnChamp) {
            const premier = this.visibleTokens[0];
            if (premier) {
                this.copyCode(premier);
                ev.preventDefault();
            }
            return;
        }
        if (dansUnChamp || ev.ctrlKey || ev.metaKey || ev.altKey) {
            return;
        }
        if (ev.key.length === 1 && /\S/.test(ev.key)) {
            const champ = document.querySelector(".o_bf_otp_search");
            if (champ) {
                champ.focus();
            }
        }
    }

    /**
     * Y a-t-il un panneau par-dessus la liste ?
     *
     * ⚠️ Une seule liste, tenue à un seul endroit. Chaque panneau ajouté
     * jusqu'ici a dû être répété dans le clavier ET dans le verrouillage, et
     * c'est exactement le genre d'énumération qu'on oublie de compléter : le
     * panneau oublié laisse alors Échap verrouiller le coffre sous un
     * formulaire à moitié rempli.
     */
    _panneaux() {
        return ["showForm", "showImport", "showKeys", "showExport",
                "showRecovery", "showTrash", "showArchive"];
    }

    _unPanneauEstOuvert() {
        return this._panneaux().some((nom) => this.state[nom]);
    }

    _fermerPanneaux() {
        for (const nom of this._panneaux()) {
            this.state[nom] = false;
        }
        this.state.recovCode = "";
        // La porte de l'export en clair se referme avec son panneau : la
        // rouvrir doit coûter les mêmes trois gestes à chaque fois.
        this.state.clairOuvert = false;
        this.state.clairPass = "";
        this.state.clairMot = "";
    }

    /**
     * Le seul chemin d'ouverture, pour les deux branches.
     *
     * 🔴 La création d'un coffre neuf ne posait NI les écoutes d'activité NI
     * les raccourcis : sur cette branche, le verrouillage automatique après
     * cinq minutes ne se déclenchait donc jamais. Deux chemins qui ouvraient
     * le même coffre différemment, et un seul des deux était sûr.
     */
    _ouvrir() {
        this.state.unlocked = true;
        this._demarrerHorloge();
        for (const evt of ["mousemove", "keydown", "click"]) {
            document.addEventListener(evt, this._onActivity, true);
        }
        document.addEventListener("keydown", this._onKey);
        this._armerVerrouAuto();
    }

    lock(automatique = false) {
        this._teardown();
        this.state.unlocked = false;
        this.state.tokens = [];
        this.state.revealed = {};
        this._fermerPanneaux();
        this.state.trash = [];
        if (automatique) {
            this.notification.add(
                _t("Vault locked after five minutes of inactivity."),
                { type: "info" }
            );
        }
    }

    // -- ouverture -----------------------------------------------------------

    async onUnlock(ev) {
        ev.preventDefault();
        const phrase = this.passphraseRef.el?.value || "";
        if (!phrase) {
            return;
        }
        this.state.busy = true;
        this.state.error = "";
        try {
            const key = await unlockVault(phrase, this.state.vault);
            if (!key) {
                this.state.error = _t("Incorrect passphrase.");
                return;
            }
            this._key = key;
            await this._chargerJetons();
            if (this.passphraseRef.el) {
                this.passphraseRef.el.value = "";
            }
            this._ouvrir();
        } finally {
            this.state.busy = false;
        }
    }

    get credentials() {
        return (this.state.vault && this.state.vault.credentials) || [];
    }

    /**
     * Ouvre le coffre en touchant le capteur.
     *
     * ⚠️ Un échec ici n'est PAS une erreur : la clé d'accès peut être sur un
     * autre appareil, ou la personne peut avoir annulé. On le dit et on laisse
     * la phrase de passe disponible, qui reste le chemin de secours.
     */
    async onUnlockWithPasskey() {
        this.state.busy = true;
        this.state.error = "";
        let octets = null;
        try {
            const res = await unlockWithPasskey(this.credentials);
            if (!res) {
                this.state.error = _t("None of the registered passkeys responded on this device. Use your passphrase."
                );
                return;
            }
            octets = res.keyBytes;
            this._key = await keyFromBytes(octets);
            await this._chargerJetons();
            // Un jeton cassé partout voudrait dire que la clé est mauvaise :
            // mieux vaut le dire que d'afficher des centaines de lignes de points.
            if (this.state.tokens.length && this.state.tokens.every((t) => t.broken)) {
                this._key = null;
                this.state.tokens = [];
                this.state.error = _t("This passkey no longer unlocks this vault. Use your passphrase."
                );
                return;
            }
            this._ouvrir();
            this.orm.call("bf.otp.vault", "touch_credential", [res.row_id]).catch(() => {});
        } catch (e) {
            this.state.error = e.message || _t("The passkey did not respond.");
        } finally {
            wipe(octets);
            this.state.busy = false;
        }
    }

    /**
     * Enrôle une clé d'accès. Redemande la phrase, exprès.
     *
     * ⚠️ On ne réutilise PAS la clé déjà en mémoire : ajouter un moyen d'ouvrir
     * un coffre est le genre de geste qu'on veut voir confirmé par ce que la
     * personne SAIT, pas seulement par le fait qu'un écran soit resté ouvert.
     * C'est aussi ce qui permet de ne manipuler les octets de la clé que le
     * temps de l'enrôlement.
     */
    async onEnrolPasskey(ev) {
        ev.preventDefault();
        this.state.error = "";
        // ⚠️ Le refus précédent doit tomber ICI, pas seulement à l'ouverture du
        // panneau : le geste qui suit un refus est justement de rebrancher un
        // autre authentificateur et de réessayer sans fermer l'écran. Sans ça,
        // l'avertissement survit à sa propre réfutation.
        this.state.prfRefus = false;
        if (!this.state.enrolPass) {
            this.state.error = _t("Enter your passphrase to confirm.");
            return;
        }
        this.state.busy = true;
        let octets = null;
        try {
            const v = this.state.vault;
            octets = await deriveKeyBytes(this.state.enrolPass, v.salt, v.iterations);
            const controle = await keyFromBytes(octets);
            try {
                await decryptText(controle, v.verifier, v.verifier_iv);
            } catch {
                this.state.error = _t("Incorrect passphrase.");
                return;
            }
            const scelle = await enrollPasskey(
                this.env.services.user?.name || _t("vault"),
                _t("OTP token vault"),
                octets
            );
            await this.orm.call("bf.otp.vault", "add_credential", [
                this.state.enrolName || _t("This device"),
                scelle.credential_id, scelle.prf_salt,
                scelle.wrapped_secret, scelle.wrapped_iv,
            ]);
            this.state.vault = await this.orm.call("bf.otp.vault", "get_my_vault", []);
            this.state.enrolPass = "";
            this.state.enrolName = "";
            this.notification.add(
                _t("Passkey registered. Keep your passphrase: it remains the only fallback if you lose this device."),
                { type: "success", sticky: true }
            );
        } catch (e) {
            // ⚠️ Un refus PRF n'est pas un échec à réessayer : la clé d'accès
            // a été créée et ne servira jamais. On sort du registre des
            // messages d'erreur pour expliquer, parce que la personne doit
            // faire deux choses — retirer la clé morte, et en prendre une
            // autre — et qu'aucune ligne rouge ne porte ça.
            if (e instanceof PrfNonRendu) {
                this.state.prfRefus = true;
            } else {
                this.state.error = e.message || _t("Enrollment failed.");
            }
        } finally {
            wipe(octets);
            this.state.busy = false;
        }
    }

    /** Ouvre le panneau des clés d'accès en repartant d'une ardoise propre. */
    onOpenKeys() {
        this.state.error = "";
        this.state.prfRefus = false;
        this.state.showKeys = true;
    }

    async onRemovePasskey(c) {
        await this.orm.call("bf.otp.vault", "remove_credential", [c.id]);
        this.state.vault = await this.orm.call("bf.otp.vault", "get_my_vault", []);
        this.notification.add(_t("Passkey removed."), { type: "info" });
    }

    async onCreateVault(ev) {
        ev.preventDefault();
        const phrase = this.passphraseRef.el?.value || "";
        const confirm = this.confirmRef.el?.value || "";
        if (phrase.length < 12) {
            this.state.error = _t("Choose a passphrase of at least twelve characters.");
            return;
        }
        if (phrase !== confirm) {
            this.state.error = _t("The two passphrases do not match.");
            return;
        }
        this.state.busy = true;
        this.state.error = "";
        try {
            const mat = await buildVaultMaterial(phrase, ITERATIONS);
            await this.orm.call("bf.otp.vault", "create_my_vault", [
                mat.salt, mat.iterations, mat.verifier, mat.verifier_iv,
            ]);
            this.state.vault = await this.orm.call("bf.otp.vault", "get_my_vault", []);
            this._key = mat.key;
            this.state.tokens = [];
            this._ouvrir();
            this.notification.add(
                _t("Vault created. Write your passphrase down elsewhere: no one can recover it, and without it the tokens are lost."),
                { type: "warning", sticky: true }
            );
        } finally {
            this.state.busy = false;
        }
    }

    // -- jetons --------------------------------------------------------------

    async _chargerJetons() {
        const lignes = await this.orm.call("bf.otp.token", "load_my_tokens", []);
        const jetons = [];
        for (const l of lignes) {
            let secret = null;
            let broken = false;
            try {
                secret = await decryptText(this._key, l.secret_cipher, l.secret_iv);
            } catch {
                // Un jeton qui ne déchiffre pas ne doit pas faire tomber les
                // autres : il s'affiche cassé, ce qui est une information.
                broken = true;
            }
            jetons.push({ ...l, _secret: secret, broken, code: "", left: 0 });
        }
        this.state.tokens = jetons;
        await this._recalculer();
    }

    _demarrerHorloge() {
        if (this._tick) {
            browser.clearInterval(this._tick);
        }
        this._tick = browser.setInterval(() => this._recalculer(), 1000);
    }

    async _recalculer() {
        const now = Date.now() / 1000;
        for (const t of this.state.tokens) {
            if (t.broken || !t._secret) {
                t.code = "······";
                t.left = 0;
                continue;
            }
            try {
                const bytes = base32Decode(t._secret);
                t.code = t.otp_type === "hotp"
                    ? await hotp(bytes, t.counter, t.digits, t.algorithm)
                    : await totp(bytes, now, t.period, t.digits, t.algorithm);
                t.left = t.otp_type === "hotp" ? t.period : secondsLeft(now, t.period);
            } catch {
                t.broken = true;
                t.code = "······";
            }
        }
    }

    _texteDe(t) {
        return [
            t.issuer, t.name, t.group_name,
            t.partner_id && t.partner_id[1],
            t.project_id && t.project_id[1],
        ].filter(Boolean).join(" ").toLowerCase();
    }

    /** Le terme cherché, normalisé. Vide quand on ne cherche rien. */
    get _requete() {
        return (this.state.search || "").trim().toLowerCase();
    }

    /**
     * Ce que la liste de tous les jours montre.
     *
     * ⚠️ L'archive en est exclue, mais seulement ICI. Elle reste chargée, et la
     * recherche la retrouve : voir `archiveTrouvee`. Une archive qu'on ne peut
     * plus chercher fait regretter d'avoir archivé, et la fois d'après on
     * n'archive plus rien.
     */
    get visibleTokens() {
        const q = this._requete;
        const liste = this.state.tokens.filter(
            (t) => !t.archived && (!q || this._texteDe(t).includes(q))
        );
        // Les favoris d'abord, toujours. Ensuite l'ordre demandé : par dernière
        // utilisation (le défaut, parce qu'on ne se sert vraiment que d'une
        // dizaine de jetons sur des centaines) ou par nom.
        return liste.sort((a, b) => {
            if (!!b.favorite !== !!a.favorite) {
                return b.favorite ? 1 : -1;
            }
            if (this.state.sortMode === "recent") {
                const va = a.last_used || "";
                const vb = b.last_used || "";
                if (va !== vb) {
                    return vb.localeCompare(va);
                }
            }
            return (a.issuer || a.name).localeCompare(b.issuer || b.name);
        });
    }

    /**
     * Les émetteurs qui portent plus d'un jeton, et eux seuls.
     *
     * 🔴 Le compte se fait sur TOUT le coffre, jamais sur la vue filtrée :
     * compté sur ce qui est visible, un mot tapé dans la recherche ferait
     * fondre un groupe de six à un, et les en-têtes sauteraient à chaque
     * frappe.
     *
     * ⚠️ Et seulement au-delà de un. Regrouper un émetteur qui n'a qu'un jeton
     * fabrique un en-tête par ligne : sur un coffre réel, presque autant d'émetteurs que de
     * jetons, ça remplacerait une liste par une liste deux fois plus haute.
     */
    get emetteursMultiples() {
        const n = new Map();
        // ⚠️ Hors archive : un émetteur dont le second token est archivé ne
        // doit pas fabriquer un en-tête au-dessus d'une seule ligne.
        for (const t of this.state.tokens.filter((x) => !x.archived)) {
            const e = (t.issuer || "").trim();
            if (e) {
                n.set(e, (n.get(e) || 0) + 1);
            }
        }
        return new Set([...n.entries()].filter(([, c]) => c > 1).map(([e]) => e));
    }

    /**
     * Le regroupement affiché.
     *
     * ⚠️ Les favoris sortent de leur groupe et forment le leur, en tête : un
     * favori qu'il faut aller chercher dans son groupe n'est plus un favori.
     * En dessous, on regroupe par l'étiquette libre si elle existe, sinon par
     * client — ce qui range un coffre importé sans qu'on ait rien à saisir.
     *
     * ⚠️ L'émetteur vient en DERNIER recours, après les trois champs qu'on a
     * pu remplir : il ne doit jamais défaire le rangement de quelqu'un qui,
     * lui, a saisi ses regroupements.
     */
    get groupes() {
        const favoris = [];
        const multiples = this.emetteursMultiples;
        const m = new Map();
        for (const t of this.visibleTokens) {
            if (t.favorite) {
                favoris.push(t);
                continue;
            }
            const emetteur = (t.issuer || "").trim();
            const g = t.group_name
                || (t.partner_id && t.partner_id[1])
                || (t.project_id && t.project_id[1])
                || (multiples.has(emetteur) ? emetteur : "")
                || _t("Ungrouped");
            if (!m.has(g)) {
                m.set(g, []);
            }
            m.get(g).push(t);
        }
        const reste = [...m.entries()].sort((a, b) => a[0].localeCompare(b[0]));
        const groupes = favoris.length
            ? [[_t("Favorites"), favoris], ...reste]
            : reste;
        // ⚠️ L'archive trouvée par la recherche ferme la liste, dans son propre
        // groupe et sous son propre nom. Elle ne se mêle jamais aux autres :
        // trouver un token qu'on avait rangé doit se voir comme tel, sinon on
        // le croit revenu de lui-même.
        const archivee = this.archiveTrouvee;
        return archivee.length
            ? [...groupes, [_t("In the archive"), archivee]]
            : groupes;
    }

    /**
     * Tout ce qui est archivé, pour le panneau de l'archive.
     *
     * ⚠️ Rangé par émetteur puis par compte, jamais par date d'archivage :
     * on vient ici chercher un compte précis, pas consulter un journal.
     */
    get archivedTokens() {
        return this.state.tokens
            .filter((t) => t.archived)
            .sort((a, b) => (a.issuer || a.name).localeCompare(b.issuer || b.name));
    }

    /**
     * Les tokens ARCHIVÉS que la recherche en cours trouve.
     *
     * 🔴 Vide tant qu'on ne cherche rien. Sans cette condition, l'archive
     * réapparaîtrait en permanence au bas de la liste et n'archiverait plus
     * rien du tout.
     */
    get archiveTrouvee() {
        const q = this._requete;
        if (!q) {
            return [];
        }
        return this.state.tokens.filter(
            (t) => t.archived && this._texteDe(t).includes(q)
        );
    }

    async toggleArchive(t) {
        const methode = t.archived ? "unarchive_token" : "archive_token";
        await this.orm.call("bf.otp.token", methode, [t.id]);
        t.archived = !t.archived;
        this.notification.add(
            t.archived
                ? _t("Moved to the archive. It still generates its codes there.")
                : _t("Taken out of the archive."),
            { type: "success" }
        );
    }

    openArchive() {
        this.state.error = "";
        this.state.showArchive = true;
    }

    async toggleFavorite(t) {
        t.favorite = await this.orm.call("bf.otp.token", "toggle_favorite", [t.id]);
    }

    toggleSort() {
        this.state.sortMode = this.state.sortMode === "recent" ? "name" : "recent";
    }

    // -- rattachement client / projet ---------------------------------------

    /**
     * Cherche une cible et RETIENT quel champ on remplit.
     *
     * ⚠️ Le champ visé se garde ici et non dans le gabarit : le déduire du
     * contenu des deux entrées au moment du clic donnait une règle illisible
     * et fausse dès qu'on modifiait un jeton qui portait déjà un client.
     *
     * Taper à nouveau DÉTACHE la cible précédente : sans ça, on croirait avoir
     * changé de client alors que l'ancien identifiant serait resté.
     */
    async chercherCible(modele, terme) {
        const champ = modele === "res.partner" ? "partner_id" : "project_id";
        this.state.lookupField = champ;
        this.state.form[champ] = false;
        if (!terme || terme.length < 2) {
            this.state.lookup = [];
            return;
        }
        this.state.lookup = await this.orm.call(
            "bf.otp.token", "name_search_targets", [modele, terme]
        );
    }

    choisirCible(ligne) {
        const champ = this.state.lookupField;
        if (!champ) {
            return;
        }
        this.state.form[champ] = ligne[0];
        this.state.form[champ.replace("_id", "_label")] = ligne[1];
        this.state.lookup = [];
        this.state.lookupField = "";
    }

    effacerCible(champ) {
        this.state.form[champ] = false;
        this.state.form[champ.replace("_id", "_label")] = "";
        this.state.lookup = [];
        this.state.lookupField = "";
    }

    isRevealed(t) {
        return !t.sensitive || !!this.state.revealed[t.id];
    }

    toggleReveal(t) {
        this.state.revealed[t.id] = !this.state.revealed[t.id];
    }

    displayCode(t) {
        if (!this.isRevealed(t)) {
            return "••• •••";
        }
        const c = t.code || "";
        // Un code se lit par groupes de trois, comme le montrent les vraies apps.
        return c.length === 6 ? `${c.slice(0, 3)} ${c.slice(3)}` : c;
    }

    async copyCode(t) {
        if (!this.isRevealed(t)) {
            this.toggleReveal(t);
            return;
        }
        await browser.navigator.clipboard.writeText(t.code);
        this.notification.add(_t("Code copied."), { type: "success" });
        // La date d'usage se pose au serveur, mais on la met tout de suite en
        // mémoire : sans ça le tri « les plus récents » ne bougerait qu'au
        // prochain chargement, et le geste paraîtrait sans effet.
        t.last_used = new Date().toISOString().slice(0, 19).replace("T", " ");
        this.orm.call("bf.otp.token", "touch_token", [t.id]).catch(() => {});
        if (t.otp_type === "hotp") {
            t.counter += 1;
            await this.orm.call("bf.otp.token", "bump_counter", [t.id, t.counter]);
            await this._recalculer();
        }
    }

    // -- ajout et modification ----------------------------------------------

    openForm(token = null) {
        this.state.form = token
            ? {
                  ...this._formVierge(), ...token, secret: "", id: token.id,
                  partner_id: token.partner_id ? token.partner_id[0] : false,
                  partner_label: token.partner_id ? token.partner_id[1] : "",
                  project_id: token.project_id ? token.project_id[0] : false,
                  project_label: token.project_id ? token.project_id[1] : "",
              }
            : this._formVierge();
        this.state.lookup = [];
        this.state.showForm = true;
        this.state.error = "";
    }

    onUriPasted() {
        const uri = (this.state.form.uri || "").trim();
        if (!uri.startsWith("otpauth://")) {
            return;
        }
        try {
            const p = parseOtpauth(uri);
            Object.assign(this.state.form, p, { uri: "" });
            this.notification.add(_t("Address read."), { type: "success" });
        } catch (e) {
            this.state.error = e.message;
        }
    }

    async saveToken(ev) {
        ev.preventDefault();
        const f = this.state.form;
        this.state.error = "";
        if (!f.name) {
            this.state.error = _t("The account is required.");
            return;
        }
        const values = {
            name: f.name, issuer: f.issuer, otp_type: f.otp_type,
            algorithm: f.algorithm, digits: parseInt(f.digits, 10),
            period: parseInt(f.period, 10), counter: parseInt(f.counter, 10) || 0,
            group_name: f.group_name, sensitive: !!f.sensitive,
            partner_id: f.partner_id || false,
            project_id: f.project_id || false,
        };
        if (f.secret) {
            try {
                base32Decode(f.secret);
            } catch (e) {
                this.state.error = e.message;
                return;
            }
            const { cipher, iv } = await encryptText(this._key, f.secret.replace(/[\s-]/g, "").toUpperCase());
            values.secret_cipher = cipher;
            values.secret_iv = iv;
        } else if (!f.id) {
            this.state.error = _t("The seed is required for a new token.");
            return;
        }
        this.state.busy = true;
        try {
            await this.orm.call("bf.otp.token", "save_token", [values, f.id]);
            this.state.showForm = false;
            await this._chargerJetons();
        } finally {
            this.state.busy = false;
        }
    }

    async removeToken(t) {
        this.dialog.add(
            ConfirmationDialog,
            {
                title: _t("Delete this token"),
                body: _t("\"%s\" will be removed from this vault. If you do not have the seed elsewhere, the second factor of this account becomes unrecoverable.",
                    `${t.issuer ? t.issuer + " · " : ""}${t.name}`
                ),
                confirmLabel: _t("Delete"),
                confirm: async () => {
                    await this.orm.call("bf.otp.token", "delete_token", [t.id]);
                    await this._chargerJetons();
                },
                cancel: () => {},
            }
        );
    }

    // -- import --------------------------------------------------------------

    /**
     * Lit ce qu'on lui colle, quel que soit d'où ça vient.
     *
     * Trois provenances, reconnues au contenu plutôt qu'à un menu : personne ne
     * sait nommer le format de son propre export, et se tromper de case donne
     * un refus incompréhensible.
     *
     * 1. Une adresse `otpauth-migration://` : l'export de Google Authenticator,
     *    lu par `otp_migration.js`. ⚠️ Elle porte les graines EN CLAIR.
     * 2. Un export Symbifox, chiffré par sa propre phrase.
     * 3. Un export du gestionnaire OTP de Nextcloud, chiffré ou non.
     *
     * Dans les trois cas, le déchiffrement et le rechiffrement se font DANS
     * CETTE PAGE : le serveur ne voit passer que du chiffré.
     */
    async runImport(ev) {
        ev.preventDefault();
        this.state.error = "";
        this.state.importNote = "";
        const texte = (this.state.importText || "").trim();
        if (!texte) {
            this.state.error = _t("Paste the content of your export first.");
            return;
        }
        this.state.busy = true;
        try {
            let brutes = [];
            let refuses = [];
            let note = "";

            if (estUneMigration(texte)) {
                const r = lireMigration(texte);
                brutes = r.comptes;
                refuses = r.refuses;
                if (r.lot) {
                    note = _t("This export is split: this is code %(index)s of a series of %(taille)s. Import the others too, or you will be missing tokens.",
                        { index: r.lot.index, taille: r.lot.taille }
                    );
                }
            } else {
                let data;
                try {
                    data = JSON.parse(texte);
                } catch {
                    this.state.error = _t("This is neither valid JSON nor an otpauth-migration:// address."
                    );
                    return;
                }
                if (estUnExportSymbifox(data)) {
                    if (!this.state.importPassword) {
                        this.state.error = _t("This Symbifox export is encrypted: enter the passphrase chosen at export time."
                        );
                        return;
                    }
                    let lu;
                    try {
                        lu = await lireExport(data, this.state.importPassword);
                    } catch (e) {
                        this.state.error = e instanceof PhraseIncorrecte
                            ? _t("This is not the passphrase for this export.")
                            : e.message;
                        return;
                    }
                    brutes = lu.entrees;
                    refuses = lu.refuses;
                } else {
                    const r = await this._lireExportNextcloud(data);
                    if (!r) {
                        return;
                    }
                    brutes = r.comptes;
                    refuses = r.refuses;
                }
            }

            const entries = [];
            for (const c of brutes) {
                const graine = (c.secret || "").replace(/[\s-]/g, "").toUpperCase();
                try {
                    base32Decode(graine);
                } catch {
                    refuses.push(c.name || "?");
                    continue;
                }
                const { cipher, iv } = await encryptText(this._key, graine);
                entries.push({
                    name: c.name || _t("Unnamed"),
                    issuer: c.issuer || "",
                    otp_type: (c.otp_type || "totp").toLowerCase() === "hotp" ? "hotp" : "totp",
                    algorithm: (c.algorithm || "SHA1").toUpperCase(),
                    digits: c.digits || 6,
                    period: c.period || 30,
                    counter: c.counter || 0,
                    group_name: c.group_name || "",
                    sensitive: !!c.sensitive,
                    favorite: !!c.favorite,
                    partner: c.partner || "",
                    project: c.project || "",
                    secret_cipher: cipher,
                    secret_iv: iv,
                });
            }
            if (!entries.length) {
                this.state.error = _t("No readable token in there.");
                return;
            }
            const rattaches = await this._resoudreRattachements(entries);
            const res = await this.orm.call("bf.otp.token", "import_tokens", [entries]);
            this.state.showImport = false;
            this.state.importText = "";
            this.state.importPassword = "";
            await this._chargerJetons();

            let msg = _t("%s token(s) imported.", res.created);
            if (res.skipped) {
                msg += " " + _t("%s already present, skipped.", res.skipped);
            }
            if (rattaches) {
                msg += " " + _t("%s client or project link(s) restored.", rattaches);
            }
            if (refuses.length) {
                msg += " " + _t("%s unreadable: %s.", refuses.length, refuses.slice(0, 5).join(", "));
            }
            if (note) {
                msg += " " + note;
            }
            this.notification.add(msg, {
                type: (refuses.length || note) ? "warning" : "success",
                sticky: !!(refuses.length || note),
            });
        } catch (e) {
            this.state.error = e.message || _t("Import failed.");
        } finally {
            this.state.busy = false;
        }
    }

    /**
     * La branche Nextcloud de l'import, sortie de `runImport` pour que les
     * trois provenances se lisent au même niveau.
     */
    async _lireExportNextcloud(data) {
        const comptes = data.accounts || data;
        if (!Array.isArray(comptes)) {
            this.state.error = _t("This file contains no \"accounts\" list, and it is not a Symbifox export."
            );
            return null;
        }
        const chiffreALaSource = !!data.iv;
        let cleSource = null;
        if (chiffreALaSource) {
            if (!this.state.importPassword) {
                this.state.error = _t("This export is encrypted: it needs the passphrase of the original Nextcloud vault."
                );
                return null;
            }
            cleSource = await this._cleNextcloud(this.state.importPassword, data.iv);
        }
        const sortie = [];
        const refuses = [];
        for (const c of comptes) {
            let graine = c.secret;
            if (chiffreALaSource) {
                graine = await this._dechiffrerNextcloud(cleSource, c.secret, data.iv);
                if (graine === null) {
                    refuses.push(c.name || "?");
                    continue;
                }
            }
            sortie.push({
                name: c.name, issuer: c.issuer, secret: graine,
                otp_type: (c.type || "totp"), algorithm: c.algorithm,
                digits: c.digits, period: c.period, counter: c.counter,
            });
        }
        return { comptes: sortie, refuses };
    }

    /**
     * Rétablit les rattachements d'un export Symbifox, par le NOM.
     *
     * ⚠️ Seulement quand le nom désigne UN SEUL client ou projet de cette
     * instance. Un import qui devine mal rattacherait des tokens au mauvais
     * client, ce qui est pire que de ne rien rattacher : la faute serait
     * invisible et se propagerait dans les rapports de fin de mandat.
     *
     * Une requête par nom DISTINCT, pas par token : un coffre entier ne porte
     * qu'une poignée de clients distincts.
     */
    async _resoudreRattachements(entries) {
        const paires = [["partner", "partner_id", "res.partner"],
                        ["project", "project_id", "project.project"]];
        let poses = 0;
        for (const [champTexte, champId, modele] of paires) {
            const noms = [...new Set(entries.map((e) => e[champTexte]).filter(Boolean))];
            const table = new Map();
            for (const nom of noms) {
                try {
                    const trouves = await this.orm.call(
                        "bf.otp.token", "name_search_targets", [modele, nom, 5]
                    );
                    const exacts = trouves.filter((l) => l[1] === nom);
                    if (exacts.length === 1) {
                        table.set(nom, exacts[0][0]);
                    }
                } catch {
                    // Un nom qui ne se cherche pas ne doit pas faire tomber
                    // l'import : le token entre, sans rattachement.
                }
            }
            for (const e of entries) {
                const cible = table.get(e[champTexte]);
                if (cible) {
                    e[champId] = cible;
                    poses += 1;
                }
                delete e[champTexte];
            }
        }
        return poses;
    }

    // -- export --------------------------------------------------------------

    /**
     * Écrit le coffre dans un fichier chiffré, et le fait télécharger.
     *
     * ⚠️ La phrase demandée ici n'est PAS celle du coffre, et l'écran le dit :
     * le fichier part ailleurs et vit plus longtemps que la session.
     *
     * L'export EN CLAIR est une autre fonction, plus bas, et il coûte trois
     * gestes. Les garder séparées est volontaire : un seul formulaire avec une
     * case à cocher aurait fini par être coché par habitude.
     */
    async onExport(ev) {
        ev.preventDefault();
        this.state.error = "";
        const phrase = this.state.exportPass || "";
        if (phrase.length < 12) {
            this.state.error = _t("Choose a passphrase of at least twelve characters for this file.");
            return;
        }
        if (phrase !== this.state.exportConfirm) {
            this.state.error = _t("The two passphrases do not match.");
            return;
        }
        this.state.busy = true;
        try {
            const { fichier, exportes, ignores } = await construireExport(
                this.state.tokens, phrase, ITERATIONS
            );
            if (!exportes) {
                this.state.error = _t("No readable token to export.");
                return;
            }
            const nom = `symbifox-tokens-${new Date().toISOString().slice(0, 10)}.json`;
            const blob = new Blob([JSON.stringify(fichier, null, 2)],
                                  { type: "application/json" });
            const url = URL.createObjectURL(blob);
            const lien = document.createElement("a");
            lien.href = url;
            lien.download = nom;
            lien.click();
            URL.revokeObjectURL(url);

            this.state.showExport = false;
            this.state.exportPass = "";
            this.state.exportConfirm = "";
            let msg = _t("%(nombre)s token(s) exported to %(fichier)s.",
                         { nombre: exportes, fichier: nom });
            if (ignores) {
                msg += " " + _t("%s unreadable in this vault, not exported.", ignores);
            }
            msg += " " + _t("Without this file's passphrase, no one can read it again.");
            this.notification.add(msg, { type: "success", sticky: true });
        } catch (e) {
            this.state.error = e.message || _t("Export failed.");
        } finally {
            this.state.busy = false;
        }
    }

    /** Le mot qu'il faut écrire pour ouvrir la porte de l'export en clair. */
    get motDeGarde() {
        return _t("PLAINTEXT");
    }

    /**
     * Déplie l'avertissement. Ne produit encore aucun fichier.
     *
     * ⚠️ Un geste pour lire, un autre pour faire. Le repli n'est pas de la
     * décoration : c'est ce qui empêche de télécharger un coffre ouvert en
     * cliquant au mauvais endroit d'un panneau qu'on avait ouvert pour autre
     * chose.
     */
    ouvrirPorteClaire() {
        this.state.error = "";
        this.state.clairOuvert = true;
        this.state.clairPass = "";
        this.state.clairMot = "";
    }

    /**
     * Écrit le coffre EN CLAIR dans un fichier, et le fait télécharger.
     *
     * 🔴 Trois contrôles, et aucun n'est là pour décorer :
     *
     * 1. **La phrase du coffre**, revérifiée contre le témoin. L'écran est
     *    peut-être ouvert depuis une heure, dans une pièce où d'autres passent.
     *    Produire un coffre ouvert se confirme par ce qu'on SAIT, pas par le
     *    fait qu'une page soit restée déverrouillée.
     * 2. **Un mot à écrire à la main.** Une case à cocher se coche par
     *    habitude ; un mot se tape en ayant lu ce qu'il y a au-dessus.
     * 3. **Le nom du fichier porte « EN-CLAIR »**, parce que le contrôle qui
     *    compte vraiment arrive trois mois plus tard, quand quelqu'un retrouve
     *    ce fichier dans ses téléchargements et doit comprendre en une seconde
     *    ce qu'il tient.
     *
     * ⚠️ La vérification de la phrase passe par `unlockVault`, la MÊME fonction
     * que l'écran verrouillé. Réécrire ici une comparaison maison aurait créé
     * un second chemin d'authentification, et c'est toujours le second qui est
     * plus faible que le premier.
     */
    async onExportClair(ev) {
        ev.preventDefault();
        this.state.error = "";
        if ((this.state.clairMot || "").trim().toUpperCase()
            !== this.motDeGarde.toUpperCase()) {
            this.state.error = _t("Type \"%s\" to confirm that this file will contain your seeds in readable form.",
                this.motDeGarde
            );
            return;
        }
        this.state.busy = true;
        try {
            const cle = await unlockVault(this.state.clairPass || "", this.state.vault);
            if (!cle) {
                this.state.error = _t("Incorrect vault passphrase.");
                return;
            }
            const { fichier, exportes, ignores } = construireExportClair(this.state.tokens);
            if (!exportes) {
                this.state.error = _t("No readable token to export.");
                return;
            }
            // La marque du nom de fichier est le mot de garde lui-même (« EN CLAIR » en
            // français, « PLAINTEXT » en anglais), sans espace dans un nom de fichier.
            const nom = `symbifox-tokens-${this.motDeGarde.replace(/\s+/g, "-")}-${new Date().toISOString().slice(0, 10)}.json`;
            const blob = new Blob([JSON.stringify(fichier, null, 2)],
                                  { type: "application/json" });
            const url = URL.createObjectURL(blob);
            const lien = document.createElement("a");
            lien.href = url;
            lien.download = nom;
            lien.click();
            URL.revokeObjectURL(url);

            this.state.showExport = false;
            this.state.clairOuvert = false;
            this.state.clairPass = "";
            this.state.clairMot = "";
            let msg = _t("%(nombre)s token(s) written IN PLAINTEXT to %(fichier)s.",
                { nombre: exportes, fichier: nom }
            );
            if (ignores) {
                msg += " " + _t("%s unreadable in this vault, not exported.", ignores);
            }
            msg += " " + _t("Whoever opens this file can generate your codes. Store it like a password, or delete it as soon as it has served its purpose."
            );
            this.notification.add(msg, { type: "warning", sticky: true });
        } catch (e) {
            this.state.error = e.message || _t("Export failed.");
        } finally {
            this.state.busy = false;
        }
    }

    // -- codes de relève -----------------------------------------------------

    get recoveries() {
        return (this.state.vault && this.state.vault.recoveries) || [];
    }

    openRecovery() {
        this.state.error = "";
        this.state.recovCode = "";
        this.state.recovName = "";
        this.state.recovPass = "";
        this.state.showRecovery = true;
    }

    /**
     * Fabrique un code de relève. Redemande la phrase, comme l'enrôlement d'une
     * clé d'accès et pour la même raison : ajouter une porte se confirme par ce
     * qu'on SAIT.
     */
    async onCreateRecovery(ev) {
        ev.preventDefault();
        this.state.error = "";
        if (!this.state.recovPass) {
            this.state.error = _t("Enter your passphrase to confirm.");
            return;
        }
        this.state.busy = true;
        let octets = null;
        try {
            const v = this.state.vault;
            octets = await deriveKeyBytes(this.state.recovPass, v.salt, v.iterations);
            const controle = await keyFromBytes(octets);
            try {
                await decryptText(controle, v.verifier, v.verifier_iv);
            } catch {
                this.state.error = _t("Incorrect passphrase.");
                return;
            }
            const code = genererCode();
            const scelle = await scellerPourCode(code, octets, v.iterations);
            await this.orm.call("bf.otp.vault", "add_recovery", [
                this.state.recovName || _t("Recovery code"),
                scelle.salt, scelle.iterations,
                scelle.wrapped_secret, scelle.wrapped_iv,
            ]);
            this.state.vault = await this.orm.call("bf.otp.vault", "get_my_vault", []);
            this.state.recovPass = "";
            this.state.recovName = "";
            // ⚠️ Le code s'affiche ICI et nulle part ailleurs. Il n'a pas été
            // envoyé, il n'est pas relisible, et fermer cet écran le perd.
            this.state.recovCode = code;
        } catch (e) {
            this.state.error = e.message || _t("Creation failed.");
        } finally {
            wipe(octets);
            this.state.busy = false;
        }
    }

    async onCopyRecoveryCode() {
        const code = this.state.recovCode;
        await browser.navigator.clipboard.writeText(code);
        this.notification.add(
            _t("Code copied. Paste it now where it belongs: it will not be shown again."),
            { type: "warning", sticky: true }
        );
        const fermerAvis = this.notification.add(
            _t("The vault will try to empty the clipboard in one minute; anything copied since will be erased too. A clipboard history (Windows, KDE) may keep the code, and leaving Odoo cancels the emptying: in those cases, clear it yourself."),
            { type: "info", sticky: true }
        );
        const reussi = () => {
            fermerAvis();
            this.notification.add(_t("Clipboard emptied."), { type: "success" });
        };
        const echec = () => {
            fermerAvis();
            this.notification.add(
                _t("The clipboard could not be emptied: clear it yourself."),
                { type: "danger", sticky: true }
            );
        };
        // ⚠️ Le minuteur n'est PAS annulé au démontage du coffre : quitter
        // l'écran pour aller coller le code ailleurs dans Odoo est le geste
        // attendu, et l'annuler laisserait le code dans le presse-papiers.
        browser.clearTimeout(this._vidagePressePapiers);
        this._vidagePressePapiers = browser.setTimeout(async () => {
            if (await viderPressePapiers(code)) {
                reussi();
            } else {
                viderAuProchainGeste(echec, reussi);
            }
        }, VIDAGE_CODE_RELEVE_MS);
    }

    onImprimerCode() {
        window.print();
    }

    async onRemoveRecovery(r) {
        this.dialog.add(
            ConfirmationDialog,
            {
                title: _t("Revoke this recovery code"),
                body: _t("\"%s\" will no longer unlock this vault. The envelope or record that holds it becomes useless, and it will need to be destroyed.",
                    r.name
                ),
                confirmLabel: _t("Revoke"),
                confirm: async () => {
                    await this.orm.call("bf.otp.vault", "remove_recovery", [r.id]);
                    this.state.vault = await this.orm.call("bf.otp.vault", "get_my_vault", []);
                    this.notification.add(_t("Recovery code revoked."), { type: "info" });
                },
                cancel: () => {},
            }
        );
    }

    /** Ouvre le coffre avec un code de relève, quand la phrase est perdue. */
    async onUnlockWithRecovery(ev) {
        ev.preventDefault();
        this.state.busy = true;
        this.state.error = "";
        let octets = null;
        try {
            const res = await ouvrirAvecCode(this.state.recovInput, this.recoveries);
            if (!res) {
                this.state.error = _t("This code does not unlock this vault.");
                return;
            }
            octets = res.keyBytes;
            this._key = await keyFromBytes(octets);
            await this._chargerJetons();
            this.state.recovInput = "";
            this._ouvrir();
            this.orm.call("bf.otp.vault", "touch_recovery", [res.row_id]).catch(() => {});
            this.notification.add(
                _t("Vault unlocked with a recovery code. This code has been used: if that was not planned, revoke it."),
                { type: "warning", sticky: true }
            );
        } catch (e) {
            this.state.error = e.message || _t("Unlock failed.");
        } finally {
            wipe(octets);
            this.state.busy = false;
        }
    }

    // -- corbeille -----------------------------------------------------------

    async openTrash() {
        this.state.error = "";
        this.state.trash = await this.orm.call("bf.otp.token", "load_my_trash", []);
        this.state.showTrash = true;
    }

    async restoreToken(t) {
        await this.orm.call("bf.otp.token", "restore_token", [t.id]);
        this.state.trash = await this.orm.call("bf.otp.token", "load_my_trash", []);
        await this._chargerJetons();
        this.notification.add(_t("Token restored to the vault."), { type: "success" });
    }

    /**
     * Détruit un token pour de bon.
     *
     * 🔴 C'est le SECOND geste, et le seul irréversible du module. Le premier
     * (la corbeille) est réversible exprès : jusqu'à la 18.0.10.0.0 il ne
     * l'était pas, et un clic de travers effaçait un deuxième facteur dont
     * personne n'avait la graine ailleurs.
     */
    async purgeToken(t) {
        this.dialog.add(
            ConfirmationDialog,
            {
                title: _t("Destroy this token"),
                body: _t("\"%s\" will be destroyed. No passphrase, no recovery code and no backup will bring it back.",
                    `${t.issuer ? t.issuer + " · " : ""}${t.name}`
                ),
                confirmLabel: _t("Destroy"),
                confirm: async () => {
                    await this.orm.call("bf.otp.token", "purge_token", [t.id]);
                    this.state.trash = await this.orm.call("bf.otp.token", "load_my_trash", []);
                    this.notification.add(_t("Token destroyed."), { type: "info" });
                },
                cancel: () => {},
            }
        );
    }

    async emptyTrash() {
        const combien = this.state.trash.length;
        this.dialog.add(
            ConfirmationDialog,
            {
                title: _t("Empty the trash"),
                body: _t("%s token(s) will be destroyed. Nothing will bring them back. If you are not sure, export your vault first.",
                    combien
                ),
                confirmLabel: _t("Destroy all"),
                confirm: async () => {
                    const n = await this.orm.call("bf.otp.token", "empty_trash", []);
                    this.state.trash = [];
                    this.notification.add(_t("%s token(s) destroyed.", n), { type: "info" });
                },
                cancel: () => {},
            }
        );
    }


    /**
     * Reproduit la dérivation du gestionnaire OTP de Nextcloud.
     *
     * ⚠️ Ce n'est PAS notre schéma et il ne faut pas s'en inspirer : là-bas la
     * clé est un simple SHA-256 de la phrase, sans étirement, et le vecteur est
     * le même pour tous les comptes d'un usager. On le reproduit uniquement
     * pour pouvoir lire un export existant, une fois, à l'import.
     */
    async _cleNextcloud(passphrase, ivHex) {
        const enc = new TextEncoder();
        const digest = await crypto.subtle.digest("SHA-256", enc.encode(passphrase));
        // Là-bas, `hash("sha256", …)` rend l'HEXADÉCIMAL, et `hex2bin` en fait
        // 32 octets : la clé est donc bien le condensat brut.
        return crypto.subtle.importKey("raw", digest, { name: "AES-CBC" }, false, ["decrypt"]);
    }

    async _dechiffrerNextcloud(key, cipherB64, ivHex) {
        try {
            const iv = new Uint8Array(ivHex.match(/../g).map((h) => parseInt(h, 16)));
            const bytes = Uint8Array.from(atob(cipherB64), (c) => c.charCodeAt(0));
            const clear = await crypto.subtle.decrypt({ name: "AES-CBC", iv }, key, bytes);
            return new TextDecoder().decode(clear);
        } catch {
            return null;
        }
    }
}

registry.category("actions").add("bf_otp.app", BfOtpApp);
