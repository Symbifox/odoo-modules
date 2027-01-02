/** @odoo-module **/
// Présentation des numéros et des interlocuteurs.
// Fonctions pures : rien ici ne parle au PBX ni à Odoo.

/**
 * Numéro lisible pour un poste au Québec : 5145550142, 15145550142 et
 * +15145550142 → (514) 555-0142 (le +1 n'apprend rien ici). Un poste, même
 * normalisé en « +1004 » par le journal, redevient 1004. Un numéro étranger
 * ou tout ce qui n'est pas un numéro reste tel quel.
 */
export function formatNumber(raw) {
    const s = String(raw || "").trim();
    if (!s) return "";
    if (!/^[+\d\s().-]+$/.test(s)) return s;
    const d = s.replace(/\D/g, "");
    if (d.length >= 2 && d.length <= 6) return d;
    const local = d.length === 11 && d[0] === "1" ? d.slice(1) : d;
    if (local.length === 10 && (d.length === 11 || !s.startsWith("+"))) {
        return `(${local.slice(0, 3)}) ${local.slice(3, 6)}-${local.slice(6)}`;
    }
    return s;
}

/** Initiales d'un nom (« Alex Exemple » → « AE ») ; rien pour un numéro. */
export function initials(name) {
    const s = String(name || "").trim();
    if (!s || /^[+\d\s().*#-]+$/.test(s)) return "";
    const mots = s.replace(/\(.*?\)/g, " ").split(/[\s-]+/).filter((m) => /\p{L}/u.test(m));
    if (!mots.length) return "";
    const premier = mots[0][0];
    const dernier = mots.length > 1 ? mots[mots.length - 1][0] : "";
    return (premier + dernier).toUpperCase();
}

/** Teinte stable tirée du nom : la même personne garde la même couleur. */
export function avatarHue(name) {
    const s = String(name || "");
    let h = 0;
    for (let i = 0; i < s.length; i++) h = (h * 31 + s.charCodeAt(i)) >>> 0;
    return h % 360;
}
