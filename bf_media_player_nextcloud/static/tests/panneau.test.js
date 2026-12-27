import { describe, expect, test } from "@odoo/hoot";
import { adresseLocale, PREFIXES } from "@bf_media_player/file_ecoute";
import { estEcoutable, PREFIXES_NEXTCLOUD, referenceNextcloud } from "@bf_media_player_nextcloud/panneau";

describe.current.tags("headless");

test("le lecteur admet l'aperçu du panneau, pas le téléchargement", () => {
    for (const prefixe of PREFIXES_NEXTCLOUD) {
        expect(PREFIXES).toInclude(prefixe);
    }
    expect(adresseLocale("/bf_nc_browser/preview?model=res.partner&res_id=4&rel_path=a.mp3"))
        .toBe("/bf_nc_browser/preview?model=res.partner&res_id=4&rel_path=a.mp3");
    expect(adresseLocale("/bf_nc_browser/root_preview?rel_path=Musique%2Fa.ogg"))
        .toBe("/bf_nc_browser/root_preview?rel_path=Musique%2Fa.ogg");
    expect(adresseLocale("/bf_nc_browser/download?rel_path=a.mp3")).toBe(null);
    expect(adresseLocale("/bf_nc_browser/root_download?rel_path=a.mp3")).toBe(null);
    expect(adresseLocale("https://ailleurs.example/bf_nc_browser/preview?rel_path=a.mp3")).toBe(null);
});

test("seuls les fichiers audio et vidéo s'écoutent", () => {
    for (const nom of ["a.mp3", "B.OGG", "c.flac", "d.wav", "e.m4a", "f.opus", "g.mp4", "h.webm", "i.aac"]) {
        expect(estEcoutable({ name: nom, is_dir: false })).toBe(true, { message: nom });
    }
    for (const nom of ["a.pdf", "b.docx", "c.png", "mp3", ".mp3", "d.mp3.txt", "e"]) {
        expect(estEcoutable({ name: nom, is_dir: false })).toBe(false, { message: nom });
    }
    expect(estEcoutable({ name: "Musique.mp3", is_dir: true })).toBe(false);
    expect(estEcoutable(null)).toBe(false);
    expect(estEcoutable({ is_dir: false })).toBe(false);
});

test("la référence d'un fichier suit les paramètres de son aperçu", () => {
    expect(referenceNextcloud({ model: "res.partner", res_id: 4, rel_path: "Son/a.mp3" }))
        .toEqual({ source: "nextcloud", model: "res.partner", res_id: 4, chemin: "Son/a.mp3" });
    expect(referenceNextcloud({ model: "res.partner", res_id: "4", rel_path: "a.mp3" }).res_id).toBe(4);
    expect(referenceNextcloud({ rel_path: "Musique/a.ogg" }))
        .toEqual({ source: "nextcloud", racine: true, chemin: "Musique/a.ogg" });
    for (const faux of [null, {}, { rel_path: "" }, { model: "res.partner", rel_path: "a.mp3" },
        { model: "res.partner", res_id: 0, rel_path: "a.mp3" }, { model: 4, res_id: 4, rel_path: "a.mp3" },
        { res_id: 4, rel_path: "a.mp3" }]) {
        expect(referenceNextcloud(faux)).toBe(null, { message: JSON.stringify(faux) });
    }
});
