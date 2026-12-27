/** @odoo-module **/
/*
 * Le visionneur de fichiers d'Odoo 18 décide qu'un fichier se lit par une liste
 * de quatre types MIME (`isVideo` de web/.../file_viewer/file_model.js). Tout
 * le reste s'ouvre en téléchargement, même quand le navigateur sait le lire.
 *
 * On élargit la liste, et seulement elle. Les variantes comptent : le type
 * vient tantôt du navigateur au téléversement (Chrome dit « audio/x-m4a »,
 * Firefox « audio/mp4 »), tantôt de Python côté serveur (« audio/x-wav »).
 * Une variante oubliée, c'est un fichier qui se télécharge chez une personne
 * et se lit chez sa voisine.
 *
 * ⚠️ Deux classes portent le mélange (`FileModel` de web, `Attachment` de
 * mail) : le mélange est appliqué à la construction de chaque classe, donc on
 * patche les DEUX prototypes. N'en patcher qu'un laisse le chatter, ou le
 * visionneur autonome, sur l'ancienne liste.
 */
import { patch } from "@web/core/utils/patch";
import { FileModel } from "@web/core/file_viewer/file_model";
import { Attachment } from "@mail/core/common/attachment_model";

export const TYPES_LISIBLES = new Set([
    // Ogg (Vorbis, Opus) et Opus nu
    "audio/ogg",
    "audio/opus",
    "video/ogg",
    // FLAC
    "audio/flac",
    "audio/x-flac",
    // WAV, sous tous ses noms
    "audio/wav",
    "audio/x-wav",
    "audio/wave",
    "audio/vnd.wave",
    // M4A et AAC
    "audio/mp4",
    "audio/x-m4a",
    "audio/m4a",
    "audio/aac",
    "audio/x-aac",
    // WebM audio seul, et le MP3 sous son nom non normalisé
    "audio/webm",
    "audio/mp3",
]);

const elargir = {
    get isVideo() {
        return super.isVideo || TYPES_LISIBLES.has((this.mimetype || "").toLowerCase());
    },
};

patch(FileModel.prototype, elargir);
patch(Attachment.prototype, elargir);
