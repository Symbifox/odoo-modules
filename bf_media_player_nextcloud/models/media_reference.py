"""La source « nextcloud » : un fichier du panneau Nextcloud, par son chemin.

Deux formes, comme les deux routes d'aperçu du panneau :
- sur une fiche : `{"source": "nextcloud", "model", "res_id", "chemin"}` ;
- à la racine de l'appli : `{"source": "nextcloud", "racine": true, "chemin"}`.

La résolution passe par les MÊMES gardes que l'aperçu (`_resolve_path`,
`_resolve_path_standalone` : droits sur la fiche, chemin sous la racine), puis
exige la connexion Nextcloud de la personne (`_nc_person`) : l'aperçu parle en
son nom, et sans connexion il répond 403 (vérifié avec une
seconde personne jamais connectée). Les droits de Nextcloud sur le
fichier lui-même ne se savent qu'en le demandant : l'aperçu les rejoue à
chaque lecture, et le lecteur marque la piste en erreur s'il refuse.
"""
import posixpath
from urllib.parse import urlencode

from odoo import _, api, models
from odoo.exceptions import ValidationError

from odoo.addons.bf_media_player.models.media_reference import entier_positif

# Le pendant serveur d'EXTENSIONS_ECOUTABLES (static/src/panneau.js).
EXTENSIONS_ECOUTABLES = {"mp3", "ogg", "oga", "opus", "flac", "wav", "m4a", "aac", "mp4", "webm"}
MAX_CHEMIN = 1000


def est_ecoutable(chemin):
    nom = posixpath.basename(chemin)
    point = nom.rfind(".")
    return point > 0 and nom[point + 1:].lower() in EXTENSIONS_ECOUTABLES


class MediaPlayerReference(models.AbstractModel):
    _inherit = "bf.media.player.reference"

    @api.model
    def _resoudre_nextcloud(self, ref, cache):
        chemin = ref.get("chemin")
        if not isinstance(chemin, str) or not chemin.strip() or len(chemin) > MAX_CHEMIN:
            raise ValidationError(_("Invalid Nextcloud path."))
        if not est_ecoutable(chemin):
            raise ValidationError(_("This file is not audio or video."))
        navigateur = self.env["bf.nc.browser"]
        if ref.get("racine") is True:
            config = navigateur._resolve_path_standalone(chemin)[0]
            route, params = "root_preview", {"rel_path": chemin}
            propre = {"source": "nextcloud", "racine": True, "chemin": chemin}
        else:
            modele, res_id = ref.get("model"), ref.get("res_id")
            if not isinstance(modele, str) or modele not in self.env or not entier_positif(res_id):
                raise ValidationError(_("Invalid Nextcloud record."))
            config = navigateur._resolve_path(modele, res_id, chemin)[0]
            route, params = "preview", {"model": modele, "res_id": res_id, "rel_path": chemin}
            propre = {"source": "nextcloud", "model": modele, "res_id": res_id, "chemin": chemin}
        config._nc_person()
        return {
            "titre": posixpath.basename(chemin.rstrip("/")),
            "url": f"/bf_nc_browser/{route}?{urlencode(params)}",
            "ref": propre,
        }
