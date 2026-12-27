import { describe, expect, test } from "@odoo/hoot";
import { FileModel } from "@web/core/file_viewer/file_model";
import { Attachment } from "@mail/core/common/attachment_model";
import { TYPES_LISIBLES } from "@bf_file_viewer_formats/formats";

describe.current.tags("headless");

function fichier(Classe, mimetype) {
    const f = Object.create(Classe.prototype);
    f.mimetype = mimetype;
    return f;
}

test("les deux classes du visionneur lisent les formats ajoutés", () => {
    for (const Classe of [FileModel, Attachment]) {
        for (const type of TYPES_LISIBLES) {
            expect(fichier(Classe, type).isVideo).toBe(true, { message: `${Classe.name} ${type}` });
        }
        expect(fichier(Classe, "AUDIO/FLAC").isVideo).toBe(true);
    }
});

test("les quatre types d'Odoo restent lisibles", () => {
    for (const type of ["audio/mpeg", "video/x-matroska", "video/mp4", "video/webm"]) {
        expect(fichier(FileModel, type).isVideo).toBe(true);
        expect(fichier(Attachment, type).isVideo).toBe(true);
    }
});

test("un type qui n'est pas du son ni de la vidéo ne devient pas lisible", () => {
    for (const type of ["application/zip", "application/octet-stream", "audio/midi", "", undefined]) {
        expect(fichier(FileModel, type).isVideo).toBe(false);
        expect(fichier(Attachment, type).isVideo).toBe(false);
    }
});
