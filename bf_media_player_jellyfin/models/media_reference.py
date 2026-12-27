"""La source « jellyfin » : `{"source": "jellyfin", "serveur": <id>, "item": <identifiant>}`.

Résolue pour qui écoute : le serveur doit lui être ouvert (`_serveur_employe`),
la piste doit être du son dans la bibliothèque des employés, et l'adresse rendue
est signée pour CET usager. Une référence recopiée d'une autre bibliothèque, ou
d'un serveur fermé à la personne, revient vide.
"""
from odoo import _, api, models
from odoo.exceptions import AccessError, ValidationError

from odoo.addons.bf_media_player.models.media_reference import entier_positif


class MediaPlayerReference(models.AbstractModel):
    _inherit = "bf.media.player.reference"

    @api.model
    def _resoudre_jellyfin(self, ref, cache):
        serveur_id = ref.get("serveur")
        if not entier_positif(serveur_id):
            raise ValidationError(_("Invalid Jellyfin server."))
        serveur = self.env["bf.jellyfin.server"]._serveur_employe(serveur_id)
        if serveur.id != serveur_id:
            raise AccessError(_("No Jellyfin server is open to you."))
        piste = serveur._piste_de_la_bibliotheque(ref.get("item"), cache)
        return {"titre": piste["titre"], "url": piste["url"], "ref": piste["ref"]}
