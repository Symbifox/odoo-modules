import { describe, expect, test } from "@odoo/hoot";
import { adresseLocale, PREFIXES } from "@bf_media_player/file_ecoute";
import { melange, PREFIXE_JELLYFIN, verser } from "@bf_media_player_jellyfin/mediatheque";

describe.current.tags("headless");

test("le lecteur admet les pistes relayées de Jellyfin, pas les images", () => {
    expect(PREFIXES).toInclude(PREFIXE_JELLYFIN);
    const piste = `/bf_media_player/jellyfin/3/${"a".repeat(32)}/${"b".repeat(64)}`;
    expect(adresseLocale(piste)).toBe(piste);
    expect(adresseLocale(`/bf_media_player/jellyfin_image/3/${"a".repeat(32)}/x`)).toBe(null);
    expect(adresseLocale("/bf_media_player/jellyfin/chercher")).toBe("/bf_media_player/jellyfin/chercher");
});

test("verser : la première piste joue, les suivantes attendent leur tour", () => {
    const appels = [];
    const lecteur = {
        ajouter(piste, options) {
            appels.push([piste.url, options.lancer]);
            return piste.url !== "refusee";
        },
    };
    const pistes = [{ titre: "A", url: "refusee" }, { titre: "B", url: "b" }, { titre: "C", url: "c" }];
    expect(verser(lecteur, pistes)).toBe(2);
    // Une piste refusée ne consomme pas le « lancer » : la suivante joue.
    expect(appels).toEqual([["refusee", true], ["b", true], ["c", false]]);
    appels.length = 0;
    expect(verser(lecteur, pistes, { lancer: false })).toBe(2);
    expect(appels.every(([_url, lancer]) => lancer === false)).toBe(true);
});

test("mélanger rend une copie qui garde chaque piste une fois", () => {
    const pistes = ["a", "b", "c", "d"];
    // Hasard figé : toujours 0, donc chaque élément part au début à son tour.
    const resultat = melange(pistes, () => 0);
    expect(resultat).toEqual(["b", "c", "d", "a"]);
    expect(pistes).toEqual(["a", "b", "c", "d"]);
    expect([...melange(pistes)].sort()).toEqual(pistes);
    expect(melange([])).toEqual([]);
});
