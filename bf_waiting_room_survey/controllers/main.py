"""Le jeu répondu depuis le billet : les routes de l'écran et celles du billet.

Toutes publiques, toutes bornées par un jeton : celui de l'ÉCRAN pour ouvrir
une manche et en lire l'agrégat, celui d'un BILLET pour lire sa manche et y
répondre. Mêmes plafonds, même 404 pour « inconnu » et « archivé » que les
routes de la salle.

⚠️ Les deux routes qui écrivent ne prennent que du JSON (`Content-Type:
application/json`). Un formulaire d'un autre site ne peut pas en envoyer sans
une requête préalable que le navigateur refuse : c'est la garde CSRF de ces
routes, qui n'ont pas de jeton de formulaire.
"""

import json
import re

from odoo.addons.bf_waiting_room.controllers.main import (
    _adresse,
    _entetes,
    _plafond_atteint,
    _presence,
    _salle,
)
from odoo.http import Controller, request, route

from ..models.waiting_game import etat_billet, ouvrir_manche, reste_ms

_CORPS_MAX = 2048
_CLE_JEU = re.compile(r"^jeu-(\d{1,9})$")


def _json(donnees, statut=200):
    reponse = request.make_json_response(donnees, status=statut)
    reponse.headers["Cache-Control"] = "no-store"
    return _entetes(reponse)


def _corps():
    """Le corps JSON de la requête, ou None s'il n'en est pas un."""
    requete = request.httprequest
    if requete.mimetype != "application/json":
        return None
    # La taille annoncée d'abord : on ne lit pas un corps démesuré. Sans
    # taille annoncée (envoi par morceaux), `get_data` lirait tout avant le
    # contrôle : refusé, un navigateur l'annonce toujours.
    if not requete.content_length or requete.content_length > _CORPS_MAX:
        return None
    # ⚠️ `cache=True` : quand Odoo REJOUE la requête après une erreur de
    # sérialisation (voulue, voir `ouvrir_manche`), le corps doit se relire.
    # Sans cache, le rejeu lisait un corps vide.
    brut = requete.get_data(cache=True)
    if len(brut) > _CORPS_MAX:
        return None
    try:
        corps = json.loads(brut or b"{}")
    except ValueError:
        return None
    return corps if isinstance(corps, dict) else None


class JeuDuBillet(Controller):

    # --- L'écran -----------------------------------------------------------

    @route("/attente/<string:token>/jeu/ouvrir", type="http", auth="public", methods=["POST"],
           csrf=False, website=False, sitemap=False)
    def ouvrir(self, token, **kw):
        if _plafond_atteint(_adresse(token)):
            return _json({"erreur": "trop de demandes"}, 429)
        salle = _salle(token)
        if not salle:
            raise request.not_found()
        corps = _corps()
        if corps is None:
            return _json({"erreur": "json attendu"}, 415)
        trouve = _CLE_JEU.match(str(corps.get("cle") or ""))
        if not trouve:
            return _json({"manche": None})
        media = salle.media_ids.filtered(lambda m: m.id == int(trouve.group(1)))
        if not media:
            return _json({"manche": None})
        question = corps.get("question")
        manche = ouvrir_manche(media, corps.get("n"), question if isinstance(question, str) else None)
        if not manche:
            return _json({"manche": None})
        # Le temps restant selon le SERVEUR : l'écran attend qu'il soit écoulé
        # pour révéler la réponse.
        return _json({"manche": manche.id, "reste_ms": reste_ms(manche)})

    @route("/attente/<string:token>/jeu/resultat/<int:manche_id>", type="http", auth="public",
           website=False, sitemap=False)
    def resultat(self, token, manche_id, **kw):
        if _plafond_atteint(_adresse(token)):
            return _json({"erreur": "trop de demandes"}, 429)
        salle = _salle(token)
        if not salle:
            raise request.not_found()
        manche = request.env["bf.waiting.game.round"].sudo().browse(manche_id).exists()
        if not manche or manche.room_id != salle:
            raise request.not_found()
        # Rien tant que la manche est ouverte : deux lectures successives
        # diraient le choix de chaque nouveau votant.
        return _json({} if manche._ouverte() else manche._resultat_ecran())

    @route("/attente/<string:token>/jeu/palmares", type="http", auth="public",
           website=False, sitemap=False)
    def palmares(self, token, **kw):
        if _plafond_atteint(_adresse(token)):
            return _json({"erreur": "trop de demandes"}, 429)
        salle = _salle(token)
        if not salle:
            raise request.not_found()
        return _json({"rangs": salle._palmares()})

    # --- Le billet ---------------------------------------------------------

    @route("/attente/billet/<string:token>/jeu", type="http", auth="public",
           website=False, sitemap=False)
    def billet_jeu(self, token, **kw):
        if _plafond_atteint(_adresse(token)):
            return _json({"erreur": "trop de demandes"}, 429)
        entree = _presence(token)
        if not entree:
            raise request.not_found()
        etat = etat_billet(entree)
        etat["mots"] = {
            "jeu": entree.env._("Le jeu"),
            "envoyee": entree.env._("Réponse envoyée. Le résultat paraît à la fin du temps."),
            "juste": entree.env._("Bonne réponse !"),
            "faux": entree.env._("Pas cette fois. Réponse :"),
            "merci": entree.env._("Merci d'avoir répondu !"),
            "secondes": entree.env._("s"),
            "erreur": entree.env._("La réponse n'a pas été reçue."),
        }
        return _json(etat)

    @route("/attente/billet/<string:token>/jeu/repondre", type="http", auth="public",
           methods=["POST"], csrf=False, website=False, sitemap=False)
    def billet_repondre(self, token, **kw):
        if _plafond_atteint(_adresse(token)):
            return _json({"erreur": "trop de demandes"}, 429)
        entree = _presence(token)
        if not entree:
            raise request.not_found()
        corps = _corps()
        if corps is None:
            return _json({"erreur": "json attendu"}, 415)
        manche_id = corps.get("manche")
        if not isinstance(manche_id, int) or isinstance(manche_id, bool):
            return _json({"refus": "manche"}, 400)
        manche = request.env["bf.waiting.game.round"].sudo().browse(manche_id).exists()
        if not manche:
            return _json({"refus": "manche"}, 400)
        refus = manche._repondre(entree, corps.get("choix"))
        if refus:
            return _json({"refus": refus}, 409 if refus == "deja" else 400)
        return _json({"ok": True})
