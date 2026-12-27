"""Les routes de la médiathèque : chercher, puis écouter par le relais borné.

Toutes exigent une session d'usager INTERNE (vérifié dans `_serveurs_employes`,
pas seulement par `auth="user"`, qu'un usager du portail passe aussi), un
serveur ouvert aux employés de sa société, et une adresse signée pour lui.
"""

from odoo import http
from odoo.exceptions import AccessError
from odoo.http import request, route

from odoo.addons.bf_jellyfin.relais import relayer

GENRES = {"jellyfin": ("audio", ("audio/",)), "jellyfin_image": ("image", ("image/",))}


class MediathequeJellyfin(http.Controller):

    @route("/bf_media_player/jellyfin/chercher", type="json", auth="user", methods=["POST"])
    def chercher(self, serveur_id=None, terme="", album=None, artiste=None, debut=0, melanger=False):
        modele = request.env["bf.jellyfin.server"]
        serveurs = modele._serveurs_employes()
        if not serveurs:
            return {"serveurs": [], "serveur_id": False, "albums": [], "pistes": [], "encore": False}
        serveur = modele._serveur_employe(serveur_id if isinstance(serveur_id, int) else None)
        resultat = serveur._mediatheque(
            terme=terme if isinstance(terme, str) else "",
            album=album if isinstance(album, dict) else None,
            artiste=artiste if isinstance(artiste, dict) else None,
            debut=debut,
            melanger=melanger is True,
        )
        resultat.update({
            "serveurs": [{"id": s.id, "nom": s.name} for s in serveurs],
            "serveur_id": serveur.id,
        })
        return resultat

    @route(["/bf_media_player/jellyfin/<int:serveur_id>/<string:item>/<string:signature>",
            "/bf_media_player/jellyfin_image/<int:serveur_id>/<string:item>/<string:signature>"],
           type="http", auth="user", methods=["GET"], sitemap=False)
    def ecouter(self, serveur_id, item, signature, **kw):
        # werkzeug accepte HEAD sur une route GET : il ferait partir une
        # requête vers Jellyfin pour une réponse sans corps.
        if request.httprequest.method != "GET":
            raise request.not_found()
        route_nom = request.httprequest.path.split("/")[2]
        genre, types_admis = GENRES[route_nom]
        try:
            serveur = request.env["bf.jellyfin.server"]._serveur_employe(serveur_id)
        except AccessError:
            raise request.not_found() from None
        if serveur.id != serveur_id or not serveur._signature_valide(genre, item, signature):
            raise request.not_found()
        params = {"maxWidth": 300} if genre == "image" else None
        reponse = relayer(serveur, genre, item, request.httprequest.headers.get("Range"),
                          types_admis, contexte=f"Médiathèque, usager {request.env.uid}",
                          params=params)
        if reponse is None:
            raise request.not_found()
        # Propre à la personne : ni cache partagé, ni cache de longue durée.
        reponse.headers["Cache-Control"] = "private, max-age=3600" if genre == "image" else "private, no-store"
        return reponse
