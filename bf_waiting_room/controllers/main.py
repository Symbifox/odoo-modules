"""L'écran de la salle, et le seul canal par lequel il apprend quelque chose.

Trois routes, toutes publiques, toutes bornées par le jeton d'une salle :
la page, son état en JSON, et les médias de cette salle-là. Le jeton n'ouvre
rien d'autre — il ne donne ni la liste des salles, ni une présence, ni un
identifiant de personne, parce que rien de tout cela ne sort d'ici.

⚠️ L'ordre compte : on résout la salle AVANT de toucher à quoi que ce soit, et
on ne rend jamais un message qui distingue « jeton inconnu » de « salle
archivée ». Les deux répondent 404, et l'écran affiche la même page.
"""

import hmac
import io
import logging
import time
from collections import defaultdict, deque

from odoo import fields
from odoo.http import Controller, Stream, request, route
from odoo.modules.module import get_manifest

_logger = logging.getLogger(__name__)

# Un écran demande son état toutes les quelques secondes, toute la journée.
# Le plafond est large exprès : il ne vise pas l'écran.
_PLAFOND = 240
_FENETRE = 60
_VUES = defaultdict(deque)

# 🔴 Il y avait ici un second compteur, sur l'adresse seule, qui refusait TOUTE
# requête d'une adresse ayant trop échoué — y compris avec un jeton valide. Il
# a été retiré, et la raison mérite d'être gardée : « Régénérer le lien » le
# déclenchait à coup sûr. Un écran resté ouvert sur l'ancien jeton sonde toutes
# les cinq secondes, soit douze échecs par minute ; au bout de vingt, TOUTES
# les salles du locataire répondaient en erreur, parce que derrière un
# mandataire inverse elles partagent une adresse. Un garde-fou qui éteint le
# produit qu'il protège n'est pas un garde-fou.
#
# Ce qui borne le tâtonnement, c'est l'entropie : 192 bits pour une salle
# (`secrets.token_urlsafe(24)`), 144 pour un billet, et la recherche porte sur
# une colonne indexée. Deviner n'est pas une menace qu'un compteur rendrait
# moins probable.


# Prendre un billet ÉCRIT dans la base. Le plafond n'a donc rien à voir avec
# celui d'un écran qui lit : six billets par demi-heure et par adresse, c'est
# déjà large pour une famille qui arrive ensemble, et étroit pour un script.
_PLAFOND_BILLET = 6
_FENETRE_BILLET = 1800
_BILLETS = defaultdict(deque)

# Un dictionnaire indexé par adresse, sur une route publique, grossit tant
# qu'il y a des adresses neuves. Au-delà de ce seuil on balaie les entrées
# périmées : sans ça, un travailleur qui tourne des mois finit par porter une
# clé par visiteur.
_ADRESSES_MAX = 4096

# ⚠️ Un balayage déclenché par la SEULE taille parcourt tout le registre à
# chaque requête dès qu'il est plein, sans rien libérer si tout est frais. On
# le borne donc aussi dans le temps : au plus une passe par minute.
#
# 🔴 Et un horodatage PAR REGISTRE. Une seule globale partagée faisait que le
# registre de lecture, sollicité à chaque sondage, consommait le créneau : le
# registre de la route qui ÉCRIT n'était alors pratiquement jamais balayé.
_BALAYAGE_MIN = 60
_DERNIER_BALAYAGE = {}


def _balayer(registre, maintenant, fenetre):
    """⚠️ Les DEUX registres se balaient, pas seulement celui de lecture.

    La première version ne nettoyait que `_VUES`. Or c'est `_BILLETS`, celui de
    la route publique qui écrit, qui mérite le plus d'être borné : il grossit
    d'une clé par visiteur et sa fenêtre est une demi-heure.
    """
    cle = id(registre)
    if maintenant - _DERNIER_BALAYAGE.get(cle, 0.0) < _BALAYAGE_MIN:
        return
    _DERNIER_BALAYAGE[cle] = maintenant
    for cle in [c for c, vues in registre.items()
                if not vues or maintenant - vues[-1] > fenetre]:
        del registre[cle]


def _plafond_atteint(cle):
    """Limitation de débit par adresse, en mémoire du processus.

    ⚠️ Chaque travailleur a la sienne : c'est un garde-fou contre le
    tâtonnement, pas une serrure. Dit ici plutôt que promis ailleurs.
    """
    maintenant = time.monotonic()
    if len(_VUES) > _ADRESSES_MAX:
        _balayer(_VUES, maintenant, _FENETRE)
    vues = _VUES[cle]
    while vues and maintenant - vues[0] > _FENETRE:
        vues.popleft()
    if len(vues) >= _PLAFOND:
        return True
    vues.append(maintenant)
    return False


def _plafond_billet_atteint(cle):
    """Même garde-fou, plafond propre à l'écriture.

    ⚠️ L'adresse ne sert qu'ici, en mémoire, et n'est jamais écrite en base :
    une file d'attente n'a aucune raison de garder d'où les gens se connectent.

    ⚠️ Et le plafond est par TRAVAILLEUR, comme celui de la lecture : derrière
    quatre travailleurs, c'est quatre fois ce nombre. C'est un garde-fou contre
    le tâtonnement, pas un quota.
    """
    maintenant = time.monotonic()
    if len(_BILLETS) > _ADRESSES_MAX:
        _balayer(_BILLETS, maintenant, _FENETRE_BILLET)
    vues = _BILLETS[cle]
    while vues and maintenant - vues[0] > _FENETRE_BILLET:
        vues.popleft()
    if len(vues) >= _PLAFOND_BILLET:
        return True
    vues.append(maintenant)
    return False


def _adresse(token=None):
    """La clé du plafond : l'adresse, et le jeton quand il y en a un.

    ⚠️ Indexer sur la seule adresse fait s'effondrer TOUTES les salles du
    locataire ensemble : derrière un mandataire inverse sans `proxy_mode`, les
    requêtes portent la même adresse, et vingt écrans en sondage épuisent une
    clé unique. Le jeton sépare les salles.
    """
    try:
        brut = request.httprequest.remote_addr or "?"
    except Exception:  # noqa: BLE001
        brut = "?"
    return f"{brut}|{token}" if token else brut


# 🔴 Odoo sert /static/ avec `max-age=604800` : sans numéro dans l'adresse, un
# écran qui se recharge garde l'ancien JavaScript jusqu'à une semaine après une
# mise à jour (un correctif du premier appel n'arrivait pas aux écrans).
VERSION_RESSOURCES = (get_manifest("bf_waiting_room") or {}).get("version", "")


def reinitialiser_plafonds():
    """Vider les compteurs. Pour les essais, qui partagent le processus.

    ⚠️ Les deux registres sont des globales de module : sans ce vidage, une
    classe d'essais consomme le plafond de la suivante, et la suite rougit
    pour une raison qu'aucun nom d'essai ne laisse deviner.
    """
    _VUES.clear()
    _BILLETS.clear()


def _entetes(reponse):
    reponse.headers["X-Content-Type-Options"] = "nosniff"
    reponse.headers["Referrer-Policy"] = "same-origin"
    reponse.headers.setdefault("X-Frame-Options", "SAMEORIGIN")
    return reponse


def _salle(token):
    """La salle que ce jeton désigne, ou rien.

    La recherche se fait en sudo : la page est publique et personne n'a de
    droit de lecture sur le modèle. La comparaison qui suit est constante,
    pour que la durée de la réponse ne raconte pas le jeton.
    """
    if not token or len(token) < 16:
        return request.env["bf.waiting.room"].sudo().browse()
    salle = request.env["bf.waiting.room"].sudo().search(
        [("access_token", "=", token)], limit=1,
    )
    if not salle or not hmac.compare_digest(salle.access_token or "", token):
        return request.env["bf.waiting.room"].sudo().browse()
    # ⚠️ Jamais `salle.lang` directement : une langue désinstallée depuis le
    # réglage de la salle ferait lever `Invalid language code` à la première
    # traduction, et l'état répondrait 400 pendant que la page, elle, continue
    # de rendre. L'écran resterait allumé sur un squelette.
    return salle.with_context(lang=salle._langue_ecran())


def _salle_inscription(token):
    """La salle dont le jeton D'INSCRIPTION est celui-ci, et qui l'a ouverte.

    Jeton distinct de celui de l'écran : le QR affiché dans la pièce se
    photographie, et il ne doit donner que le droit de prendre un billet.
    """
    if not token or len(token) < 16:
        return request.env["bf.waiting.room"].sudo().browse()
    salle = request.env["bf.waiting.room"].sudo().search(
        [("checkin_token", "=", token), ("self_checkin", "=", True)], limit=1,
    )
    if not salle or not hmac.compare_digest(salle.checkin_token or "", token):
        return request.env["bf.waiting.room"].sudo().browse()
    return salle.with_context(lang=salle._langue_ecran())


# Combien de temps un envoi répété retombe sur le billet déjà pris.
_DOUBLE_APPUI = 120


def _billet_recent(salle):
    """Le billet que CETTE session vient de prendre dans CETTE salle, s'il est frais."""
    try:
        memoire = request.session.get("bf_attente_billets") or {}
        jeton, quand = memoire.get(str(salle.id), (None, 0))
    except Exception:  # noqa: BLE001
        return None
    if not jeton or time.time() - quand > _DOUBLE_APPUI:
        return None
    presence = request.env["bf.waiting.entry"].sudo().search(
        [("access_token", "=", jeton), ("room_id", "=", salle.id)], limit=1,
    )
    return jeton if presence else None


def _retenir_billet(salle, jeton):
    try:
        memoire = dict(request.session.get("bf_attente_billets") or {})
        memoire[str(salle.id)] = (jeton, time.time())
        request.session["bf_attente_billets"] = memoire
    except Exception:  # noqa: BLE001
        pass


def _dessiner_qr(adresse):
    """Le QR en PNG, dessiné ici plutôt que demandé à une route publique.

    `qrcode` est déjà une dépendance d'Odoo ; on ne l'ajoute pas au manifeste
    pour autant, et un environnement qui ne l'aurait pas rend simplement un
    écran sans QR au lieu d'une erreur.
    """
    try:
        import qrcode
    except ImportError:  # pragma: no cover
        _logger.warning("qrcode absent : l'écran rendra sans code d'inscription")
        return None
    code = qrcode.QRCode(box_size=8, border=2)
    code.add_data(adresse)
    code.make(fit=True)
    tampon = io.BytesIO()
    code.make_image(fill_color="black", back_color="white").save(tampon, format="PNG")
    return tampon.getvalue()


def _presence(token):
    """La présence que ce jeton désigne, ou rien.

    Même prudence que pour la salle : longueur minimale, recherche en sudo,
    puis comparaison à durée constante.
    """
    if not token or len(token) < 16:
        return request.env["bf.waiting.entry"].sudo().browse()
    entree = request.env["bf.waiting.entry"].sudo().search(
        [("access_token", "=", token)], limit=1,
    )
    if not entree or not hmac.compare_digest(entree.access_token or "", token):
        return request.env["bf.waiting.entry"].sudo().browse()
    salle = entree.room_id
    # ⚠️ Une salle archivée éteint son écran (la recherche l'exclut) ; son
    # billet doit s'éteindre aussi, sinon le jeton continue de servir le nom
    # de la salle, son horloge et l'appel en cours jusqu'à la purge.
    if not salle or not salle.active:
        return request.env["bf.waiting.entry"].sudo().browse()
    return entree.with_context(lang=salle._langue_ecran())


class BfWaitingRoomDisplay(Controller):

    @route("/attente/<string:token>", type="http", auth="public", website=False, sitemap=False)
    def affichage(self, token, **kw):
        if _plafond_atteint(_adresse(token)):
            raise request.not_found()
        salle = _salle(token)
        if not salle:
            raise request.not_found()
        # ⚠️ La page ne porte AUCUNE donnée : elle porte le jeton et va
        # chercher son état. Sérialiser l'état dans un `<script>` du gabarit
        # exposerait une évasion par `</script>`, que l'échappement HTML de
        # QWeb ne couvre pas à l'intérieur d'un script.
        valeurs = {
            "jeton": token,
            "titre": salle.name,
            "html_data": {"lang": salle._langue_ecran().replace("_", "-")},
        }
        reponse = request.render("bf_waiting_room.affichage", dict(valeurs, v=VERSION_RESSOURCES))
        return _entetes(reponse)

    @route("/attente/<string:token>/etat", type="http", auth="public", website=False, sitemap=False)
    def etat(self, token, **kw):
        if _plafond_atteint(_adresse(token)):
            return request.make_json_response({"erreur": "trop de demandes"}, status=429)
        salle = _salle(token)
        if not salle:
            raise request.not_found()
        reponse = request.make_json_response(self._etat(salle, token))
        reponse.headers["Cache-Control"] = "no-store"
        return _entetes(reponse)

    @route("/attente/<string:token>/qr", type="http", auth="public",
           website=False, sitemap=False)
    def qr(self, token, **kw):
        """L'image du QR d'inscription, servie sous le jeton de l'ÉCRAN.

        Le jeton d'inscription est encodé DANS l'image et n'apparaît nulle part
        ailleurs : ni dans la charge utile de l'état, ni dans une chaîne de
        requête, donc ni dans les journaux du mandataire.
        """
        if _plafond_atteint(_adresse(token)):
            raise request.not_found()
        salle = _salle(token)
        if not salle or not salle.self_checkin:
            raise request.not_found()
        base = salle.env["ir.config_parameter"].sudo().get_param("web.base.url") or ""
        image = _dessiner_qr(f"{base}/attente/inscription/{salle.checkin_token}")
        if image is None:
            raise request.not_found()
        reponse = request.make_response(image, headers=[
            ("Content-Type", "image/png"),
            ("Content-Length", len(image)),
            ("Cache-Control", "no-store"),
        ])
        return _entetes(reponse)

    @route("/attente/<string:token>/media/<int:media_id>", type="http", auth="public",
           website=False, sitemap=False)
    def media(self, token, media_id, **kw):
        if _plafond_atteint(_adresse(token)):
            raise request.not_found()
        salle = _salle(token)
        if not salle:
            raise request.not_found()
        # Le média doit appartenir à CETTE salle. Sans ce filtre, un jeton
        # valide servirait les fichiers de toutes les salles du locataire.
        media = salle.media_ids.filtered(lambda m: m.id == media_id)
        if not media or not media._diffusable() or not media.a_un_fichier:
            raise request.not_found()
        # Une piste d'ambiance ne se sert pas quand l'écran n'a pas le droit de
        # la faire entendre : l'état ne la nomme plus, la route non plus.
        if media.media_type == "audio" and not salle._son_a_l_ecran():
            raise request.not_found()
        flux = Stream.from_binary_field(media, "content")
        flux.download_name = media.filename or media.name
        flux.as_attachment = False
        return _entetes(flux.get_response())

    # --- Prendre un billet soi-même -------------------------------------------

    @route("/attente/inscription/<string:token>", type="http", auth="public",
           website=False, sitemap=False, methods=["GET"])
    def prendre(self, token, **kw):
        if _plafond_atteint(_adresse(token)):
            raise request.not_found()
        salle = _salle_inscription(token)
        if not salle:
            raise request.not_found()
        env = salle.env
        valeurs = {
            "jeton": token,
            "titre": salle.name,
            "html_data": {"lang": salle._langue_ecran().replace("_", "-")},
            "salle": salle,
            "ouverte": salle._ouverte(),
            "motifs": salle.service_ids.filtered(lambda m: m.active and m.self_service),
            "erreur": kw.get("erreur"),
            "mots": {
                "titre": env._("Prendre un billet"),
                "motif": env._("Que venez-vous faire ?"),
                "prendre": env._("Prendre mon billet"),
                "fermee": env._("Cette salle est fermée en ce moment."),
                "trop": env._("Trop de billets ont été pris depuis cet appareil. "
                              "Adressez-vous au comptoir."),
                "motif_refuse": env._("Ce motif n'est pas offert ici. "
                                      "Choisissez-en un autre."),
                "attente": env._("Attente estimée"),
            },
        }
        return _entetes(request.render("bf_waiting_room.prendre", dict(valeurs, v=VERSION_RESSOURCES)))

    @route("/attente/inscription/<string:token>", type="http", auth="public",
           website=False, sitemap=False, methods=["POST"])
    def prendre_poster(self, token, motif_id=None, **kw):
        """Créer la présence, puis envoyer la personne sur SON billet.

        ⚠️ L'ordre compte : on vérifie la salle, l'ouverture et le motif AVANT
        d'écrire quoi que ce soit. Et l'étiquette est toujours un billet de la
        salle : personne ne choisit ce qui s'affichera sur l'écran public.
        """
        salle = _salle_inscription(token)
        if not salle:
            raise request.not_found()

        # ⚠️ On vérifie AVANT de consommer le plafond. Six tentatives refusées
        # pour une salle fermée verrouillaient la personne une demi-heure alors
        # que rien n'avait été écrit.
        if not salle._ouverte():
            return request.redirect(f"/attente/inscription/{token}?erreur=fermee")

        motif = salle.env["bf.waiting.service"].browse()
        if motif_id:
            try:
                voulu = int(motif_id)
            except (TypeError, ValueError):
                voulu = 0
            motif = salle.service_ids.filtered(
                lambda m: m.id == voulu and m.active and m.self_service
            )
            if not motif:
                return request.redirect(f"/attente/inscription/{token}?erreur=motif")

        # ⚠️ Un double appui sur un téléphone envoie deux fois le formulaire.
        # Sans garde, ce sont deux billets, deux places dans la file, et deux
        # rangs faussés pour tout le monde. La session suffit à le voir.
        recent = _billet_recent(salle)
        if recent:
            return request.redirect(f"/attente/billet/{recent}")

        if _plafond_billet_atteint(_adresse(token)):
            return request.redirect(f"/attente/inscription/{token}?erreur=plafond")

        entree = salle.env["bf.waiting.entry"].sudo().create({
            "room_id": salle.id,
            "service_id": motif.id if motif else False,
            "source": "libre",
        })
        _retenir_billet(salle, entree.access_token)
        return request.redirect(f"/attente/billet/{entree.access_token}")

    @route("/attente/billet/<string:token>", type="http", auth="public",
           website=False, sitemap=False)
    def billet(self, token, **kw):
        if _plafond_atteint(_adresse(token)):
            raise request.not_found()
        entree = _presence(token)
        if not entree:
            raise request.not_found()
        salle = entree.room_id
        valeurs = {
            "jeton": token,
            "titre": salle.name,
            "html_data": {"lang": salle._langue_ecran().replace("_", "-")},
        }
        return _entetes(request.render("bf_waiting_room.billet", dict(valeurs, v=VERSION_RESSOURCES)))

    @route("/attente/billet/<string:token>/etat", type="http", auth="public",
           website=False, sitemap=False)
    def billet_etat(self, token, **kw):
        if _plafond_atteint(_adresse(token)):
            return request.make_json_response({"erreur": "trop de demandes"}, status=429)
        entree = _presence(token)
        if not entree:
            raise request.not_found()
        reponse = request.make_json_response(self._etat_billet(entree))
        reponse.headers["Cache-Control"] = "no-store"
        return _entetes(reponse)

    def _etat_billet(self, entree):
        """Ce que la personne voit de SA place dans la file.

        🔴 L'appel en cours n'est servi QUE si la salle attribue des billets.
        En étiquette libre, une étiquette peut être un nom : la page à jeton de
        quelqu'un servirait alors le nom d'une autre personne à un porteur
        distant et non authentifié. L'écran de la salle, lui, est dans la
        pièce ; cette page-ci est partout.

        Et une visite close ne sert plus l'état vivant de la salle : son jeton
        vit encore jusqu'à la purge, il n'a plus rien à dire.
        """
        salle = entree.room_id
        env = salle.env
        close = entree.state in ("done", "no_show", "left")
        devant = entree._devant()
        recordset = env["bf.waiting.entry"].browse([e.id for e in devant])
        estimation = salle._estimation(entrees_devant=recordset)
        appelee = env["bf.waiting.entry"].browse()
        if not close and salle.label_mode == "ticket":
            # ⚠️ Le tri porte aussi sur l'identifiant : deux appels dans la
            # même seconde ont sinon un ordre indéterminé, et « le dernier
            # appelé » change d'une requête à l'autre.
            appelee = salle.entry_ids.filtered(
                lambda e: e.state in ("called", "serving")
            ).sorted(key=lambda e: (e.called_at or e.arrived_at, e.id), reverse=True)[:1]
        return {
            "salle": salle.name,
            "etiquette": entree.label,
            "motif": entree.service_id._nom_public() if entree.service_id else "",
            "etat": entree.state,
            "rang": entree.position,
            "heure": salle._maintenant().strftime("%H:%M"),
            "appel": appelee.label if appelee else "",
            # 🔴 SON poste à elle, pas celui du dernier appel de la salle. La
            # première version envoyait la personne au bureau de quelqu'un
            # d'autre dès qu'un second appel suivait le sien, et ne disait
            # jamais rien du tout en étiquette libre.
            "poste": (entree.station_id._nom_public() if entree.station_id else ""),
            "poste_appel": (appelee.station_id._nom_public()
                            if appelee and appelee.station_id else ""),
            "attente": ({"connue": False, "affichee": False, "minutes": None,
                         "texte": "", "note": ""} if close
                        else self._texte_attente(salle, estimation)),
            "mots": {
                "votre_billet": env._("Votre billet"),
                "rang": env._("Personnes devant vous"),
                "attente": env._("Attente estimée"),
                "appel": env._("Au tour de"),
                "a_vous": env._("C'est à vous"),
                "en_service": env._("Vous êtes au poste"),
                "close": env._("Cette visite est terminée."),
                "absente": env._("Vous n'avez pas répondu à l'appel. "
                                 "Adressez-vous au comptoir."),
            },
        }

    # --- L'état, tel que l'écran a le droit de le connaître --------------------

    def _etat(self, salle, token):
        """Ce que l'écran reçoit : des étiquettes, une durée, du média.

        Aucun identifiant de présence, aucun nom de personne, aucun champ qui
        ne serve pas à l'affichage. Ce qui n'est pas ici ne peut pas fuir.
        """
        ouvertes = salle.entry_ids.filtered(lambda e: e.state in ("waiting", "called", "serving"))
        appelees = ouvertes.filtered(lambda e: e.state in ("called", "serving")).sorted(
            key=lambda e: (e.called_at or e.arrived_at, e.id), reverse=True,
        )
        attente = ouvertes.filtered(lambda e: e.state == "waiting").sorted(
            key=lambda e: (-int(e.priority or "0"), e.arrived_at or fields.Datetime.now(), e.id)
        )
        estimation = salle._estimation()

        maintenant = salle._maintenant()
        son = salle._son_a_l_ecran()
        diffusables = salle.media_ids.filtered(lambda m: m._diffusable())
        # 🔴 Le QR ne se construit PLUS à partir d'une adresse mise dans la
        # charge utile : `value=` y aurait porté le jeton d'inscription en
        # clair, et quiconque lit l'état de l'écran — donc quiconque a le lien
        # de l'écran — y aurait trouvé le droit d'écriture publique. L'image
        # est maintenant servie par une route bornée au jeton de l'ÉCRAN, et
        # le jeton d'inscription ne quitte jamais le serveur.
        # Un jeu se calcule une fois par sondage, pas deux : le
        # crochet lit un sondage entier, choix compris.
        jeux = {m.id: m._jeu_public() for m in diffusables}
        return {
            # L'écran se recharge quand elle change (le lecteur suit le module).
            "version": VERSION_RESSOURCES,
            "mots": self._mots(salle),
            "salle": salle.name,
            "heure": maintenant.strftime("%H:%M"),
            "ouverte": salle._ouverte(),
            "fermeture": salle.closing_label or "",
            "carillon": salle.chime_on_call,
            "voix": salle.speak_on_call,
            "qr": f"/attente/{token}/qr" if salle.self_checkin else "",
            "appels": [
                {"etiquette": e.label, "poste": e.station_id._nom_public() if e.station_id else ""}
                for e in appelees[:4]
            ],
            "suite": [e.label for e in attente[: max(0, salle.next_labels)]],
            "en_attente": len(attente),
            "attente": self._texte_attente(salle, estimation),
            "message": salle.message or "",
            "zone": salle.media_zone,
            "medias": [
                {
                    "type": m.media_type,
                    "titre": m.name,
                    "src": m._src_public(token),
                    "texte": m.text or "",
                    "duree": m.duration_seconds,
                    # Le son d'une vidéo : la salle l'autorise, elle est
                    # ouverte, ET le média le déclare. Sinon la vidéo reste
                    # muette, comme avant.
                    "son": bool(son and m.has_audio),
                    # Un jeu sans manche jouable ne part pas : l'écran n'a
                    # rien à montrer d'une case vide.
                    "jeu": jeux[m.id] or None,
                }
                for m in diffusables.filtered(lambda m: m.media_type != "audio")
                if m.media_type == "texte"
                or (jeux[m.id] and jeux[m.id].get("manches"))
                or m._src_public(token)
            ],
            # 🔴 Les pistes d'ambiance ne partent QUE si l'écran a le droit de
            # les faire entendre : hors des heures d'ouverture, ou dans une
            # salle qui n'a pas autorisé le son, la liste est vide et l'écran
            # coupe la piste en cours.
            "ambiance": [
                {"titre": m.name, "src": m._src_public(token)}
                for m in diffusables.filtered(lambda m: m.media_type == "audio")
                if son and m._src_public(token)
            ],
            "son_autorise": son,
        }

    def _mots(self, salle):
        """Les libellés de l'écran, dans la langue de la salle.

        Ils voyagent avec l'état plutôt que d'être figés dans la page : un
        écran ouvert depuis trois jours suit ainsi un changement de langue au
        rafraîchissement suivant, sans qu'on aille le rouvrir.
        """
        env = salle.env
        return {
            "appel": env._("Au tour de"),
            "suite": env._("Ensuite"),
            "attente": env._("Attente estimée"),
            "vide": env._("Personne n'attend en ce moment."),
            "personnes": env._("en attente"),
            "ferme": env._("Fermé"),
            "ferme_a": env._("Ferme à"),
            "billet": env._("Prenez votre billet"),
            "son": env._("Touchez l'écran pour activer le son"),
            "hors_ligne": env._("Écran hors ligne"),
            # Le jeu entre les vidéos.
            "jeu_quiz": env._("Quiz"),
            "jeu_vrai_faux": env._("Vrai ou faux ?"),
            "jeu_devinette": env._("Devinette"),
            "jeu_reponse": env._("Réponse"),
        }

    def _texte_attente(self, salle, estimation):
        """La phrase que l'écran affiche, et la seule qui soit vraie.

        Une salle sans base de calcul ne dit pas « 0 minute » : elle dit
        qu'elle ne sait pas. Une base déclarée le dit aussi, en plus petit.
        """
        env = salle.env
        if not salle.show_estimate:
            return {"connue": False, "affichee": False, "minutes": None, "texte": "", "note": ""}
        if estimation["minutes"] is None:
            return {
                "connue": False,
                "affichee": True,
                "minutes": None,
                "texte": env._("Non estimée"),
                "note": env._("Cette salle n'a pas encore assez de passages mesurés."),
            }
        if estimation["minutes"] == 0:
            return {
                "connue": True,
                "affichee": True,
                "minutes": 0,
                "texte": env._("Sans attente"),
                "note": "",
            }
        note = ""
        if estimation["source"] in ("declaree_motif", "declaree_salle"):
            note = env._("Estimation provisoire, fondée sur une durée déclarée.")
        elif estimation["source"] == "mesuree_salle" and salle.service_ids:
            note = env._("Mesurée sur l'ensemble de la salle, tous motifs confondus.")
        reste = salle._minutes_avant_fermeture()
        if reste is not None and estimation["minutes"] > reste:
            note = (note + " " if note else "") + env._(
                "Cette attente dépasse l'heure de fermeture.")
        return {
            "connue": True,
            "affichee": True,
            "minutes": estimation["minutes"],
            "texte": env._("environ %s min", estimation["minutes"]),
            "note": note,
        }
