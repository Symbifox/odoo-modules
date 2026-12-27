import base64
import binascii
import json

from odoo.http import Controller, request, route

#: Le témoin qui passe une piste partagée du lien au client web : lu puis
#: effacé par le service du lecteur au chargement suivant (voir partage.js).
TEMOIN_PARTAGE = "bf_media_player_ecouter"
MAX_LIEN = 2048


def decoder_reference(texte):
    """La référence portée par un lien de partage (base64url d'un JSON), sinon None."""
    if not isinstance(texte, str) or not texte or len(texte) > MAX_LIEN:
        return None
    try:
        ref = json.loads(base64.urlsafe_b64decode(texte + "=" * (-len(texte) % 4)).decode("utf-8"))
    except (binascii.Error, ValueError, UnicodeDecodeError):
        return None
    return ref


class Lecteur(Controller):

    @route("/bf_media_player/resoudre", type="json", auth="user", methods=["POST"])
    def resoudre(self, references=None):
        """Résoudre des références de pistes pour la personne connectée (voir le modèle)."""
        return request.env["bf.media.player.reference"]._resoudre(references)

    @route("/bf_media_player/ecouter", type="http", auth="user", methods=["GET"], sitemap=False)
    def ecouter_partage(self, r=None, **kw):
        """Un lien de partage : la piste passe à la file de qui clique, sous SES droits.

        Le lien ne porte aucun droit : seulement une référence, que le client web
        fera résoudre (`/bf_media_player/resoudre`). Rien n'est résolu ici : une
        référence fausse ou fermée à la personne revient vide là-bas, et le dit.
        """
        reponse = request.redirect("/odoo")
        ref = decoder_reference(r)
        if request.env["bf.media.player.reference"]._forme_valable(ref):
            # Réécrit, jamais recopié : le témoin ne porte que l'alphabet base64url.
            propre = base64.urlsafe_b64encode(json.dumps(ref).encode()).decode().rstrip("=")
            reponse.set_cookie(TEMOIN_PARTAGE, propre, max_age=120, path="/", samesite="Lax",
                               secure=request.httprequest.scheme == "https")
        return reponse


class PositionDEcoute(Controller):

    @route("/bf_media_player/position", type="json", auth="user", methods=["POST"])
    def garder_position(self, ref=None, position=0, duree=0, fini=False):
        """Où en est la personne dans un épisode (Loi 25 : elle seule la lit, voir media_podcast)."""
        return request.env["bf.media.position"].garder(ref, position, duree, fini)
