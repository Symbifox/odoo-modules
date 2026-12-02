# -*- coding: utf-8 -*-
import logging
import secrets

from psycopg2 import IntegrityError
from werkzeug.exceptions import NotFound

from odoo import http
from odoo.exceptions import UserError
from odoo.http import request

_logger = logging.getLogger(__name__)

# Le témoin de l'appareil : un nombre au hasard, sans rien dedans. La base n'en
# garde que l'empreinte (`bf.wheel.attendee.device_hash`).
COOKIE = "bf_wheel_device"
COOKIE_AGE = 30 * 24 * 3600


class WheelCheckin(http.Controller):
    """La page qu'ouvre le code QR projeté : une personne s'y inscrit au tirage.

    Personne connectée : elle confirme, sous le nom de son compte. Personne sans
    compte : elle donne un nom pour ce tirage seulement, sans créer de compte.
    """

    def _wheel(self, token):
        # Un jeton fait 24 caractères ; une longueur folle ne mérite pas une
        # requête à la base.
        if not token or len(token) > 64:
            raise NotFound()
        wheel = request.env["bf.wheel"].sudo().search([("checkin_token", "=", token)], limit=1)
        if not wheel:
            raise NotFound()
        return wheel

    def _device_token(self):
        return request.httprequest.cookies.get(COOKIE) or False

    def _render(self, wheel, values):
        response = request.render("bf_wheel.checkin_page", values)
        if not self._device_token():
            # 🔴 `path="/"`, pas "/roue" : la page se sert aussi sous un préfixe de
            # langue (`/en/roue/...`), où un témoin borné à /roue n'est pas envoyé.
            # Chaque visite y posait un témoin neuf, et la garde de l'appareil ne
            # voyait plus rien (constaté avec curl).
            response.set_cookie(
                COOKIE, secrets.token_urlsafe(24), max_age=COOKIE_AGE, path="/",
                httponly=True, samesite="Lax",
                secure=request.httprequest.scheme == "https")
        return response

    # `website=True` comme les routes du Sondage d'Odoo : sans Site web, l'attribut
    # ne fait rien ; avec lui, la mise en page du site exige un `website` dans le
    # contexte et tombe en 500 (KeyError: 'website') s'il manque.
    @http.route("/roue/<string:token>", type="http", auth="public", methods=["GET"],
                website=True, sitemap=False)
    def checkin_page(self, token, **kwargs):
        wheel = self._wheel(token)
        user = request.env.user
        presence = wheel._find_attendee(user=user, device_token=self._device_token())
        return self._render(wheel, wheel._checkin_values(user, presence))

    @http.route("/roue/<string:token>/inscrire", type="http", auth="public",
                methods=["POST"], website=True, sitemap=False)
    def checkin_submit(self, token, first_name="", last_name="", pseudonym="", **kwargs):
        """🔴 L'inscription est un POST, jamais le GET du code QR.

        Une page qui inscrit à l'ouverture inscrirait aussi qui ne l'a pas
        voulu : une image cachée dans un courriel suffirait, et le pont de
        l'assemblée noterait cette personne présente au quorum.
        """
        wheel = self._wheel(token)
        user = request.env.user
        device = self._device_token()
        try:
            # Un point de sauvegarde autour de TOUT l'appel : une erreur levée après
            # la création (par un pont, par exemple) ne doit rien laisser d'écrit.
            with request.env.cr.savepoint():
                name = None
                if user._is_public():
                    name = wheel._guest_name(first_name, last_name, pseudonym)
                wheel._register_attendee(user=user, device_token=device, name=name)
        except IntegrityError as erreur:
            _logger.info("roue %s : inscription en double écartée par la base (%s)",
                         wheel.id, erreur.pgcode)
            # Deux touches simultanées : l'autre requête a inscrit cet appareil, et
            # l'instantané de celle-ci ne le voit pas encore. Une nouvelle requête,
            # elle, le verra : la page dira « Votre présence est notée ».
            return request.redirect("/roue/%s" % token, local=True)
        except UserError as erreur:
            presence = wheel._find_attendee(user=user, device_token=device)
            values = wheel._checkin_values(
                user, presence, error=erreur.args[0],
                form={"first_name": first_name, "last_name": last_name, "pseudonym": pseudonym})
            return self._render(wheel, values)
        return request.redirect("/roue/%s" % token, local=True)
