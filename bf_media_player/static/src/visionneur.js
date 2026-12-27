/** @odoo-module **/
/*
 * « Écouter en arrière-plan » dans le visionneur de fichiers d'Odoo : le
 * fichier passe à la file d'écoute, le visionneur se ferme, et le son continue
 * pendant qu'on travaille. Le bouton ne paraît que pour un fichier que le
 * visionneur lit déjà (`isVideo`, qui couvre aussi le son ; voir
 * bf_file_viewer_formats pour les formats qu'Odoo ignore).
 */
import { patch } from "@web/core/utils/patch";
import { FileViewer } from "@web/core/file_viewer/file_viewer";
import { useService } from "@web/core/utils/hooks";
import { adresseLocale } from "./file_ecoute";

patch(FileViewer.prototype, {
    setup() {
        super.setup(...arguments);
        this.bfLecteur = useService("bf_media_player");
    },

    get bfPeutEcouter() {
        const fichier = this.state.file;
        return Boolean(
            fichier && fichier.isVideo && !fichier.uploading && adresseLocale(fichier.defaultSource)
        );
    },

    bfEcouter() {
        const fichier = this.state.file;
        // Fermer le visionneur retire sa balise <video> de la page, et le
        // navigateur met en pause un élément média retiré : pas de double son.
        // La référence (la pièce jointe, par son numéro) est ce qu'on partagera ;
        // l'adresse, elle, peut porter un jeton d'accès propre à cette personne.
        const ref = Number.isInteger(fichier.id) && fichier.id > 0 ? { source: "piece", id: fichier.id } : null;
        if (this.bfLecteur.ajouter({ titre: fichier.displayName, url: fichier.defaultSource, ref })) {
            this.close();
        }
    },
});
