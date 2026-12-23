"""La boîte Symbifox dans le panneau latéral de l'extension de navigateur (18.0.11.80.0).

🔴 Mesuré : une extension ne peut PAS lever seule le refus
d'Odoo d'être mis en cadre. Chromium (124 et 158) n'applique pas une règle
``declarativeNetRequest`` aux cadres de ses propres pages, et Firefox 160 affiche
``xfoBlocked`` dans sa barre latérale. Seul le serveur peut le permettre.

Ce fichier le permet aux SEULES origines d'extension que des appareils appariés
ont déclarées (paramètre ``ext`` de ``/extension/arrivals``) :

* une origine est ``chrome-extension://`` + 32 lettres a-p (l'identifiant de
  Chromium), ou ``moz-extension://`` + un UUID (Firefox en tire un par
  installation), en entier (``fullmatch`` : un ``$`` laisserait passer un saut de
  ligne final, que werkzeug refuse ensuite dans un en-tête, et le cadre tombait
  pour tout le monde). Rien d'autre ne
  s'enregistre, même en sudo ;
* seulement les appareils actifs, d'un interne actif, vus depuis moins de
  ``TOKEN_IDLE_DAYS``. ⚠️ L'identifiant Chromium est le même pour toutes les
  installations d'un paquet : révoquer un appareil ne ferme le cadre de cette
  origine que si aucun autre appareil actif ne la déclare. Le contenu du cadre,
  lui, dépend de la session Odoo du navigateur, pas du jeton ;
* jamais ``chrome-extension:`` ni ``moz-extension:`` en entier : toute
  extension installée pourrait alors mettre Symbifox en cadre.

Les pages touchées :

* la page de connexion (``/web/login``, aussi sous un préfixe de langue du site
  web), pour qu'une session expirée se rouvre dans le panneau : seulement quand
  le navigateur la charge en CADRE (``Sec-Fetch-Dest: iframe``), sinon la liste
  des origines serait servie à quiconque l'ouvre ; ``'self'`` y reste ;
* le client web (``/odoo``, ``/odoo/…``, ``/web``) : seulement session ouverte,
  avec les SEULES origines des appareils de la personne, et sans ``'self'``
  (Odoo l'interdisait même à sa propre origine, ``X-Frame-Options: DENY``).
  🔴 PAS de condition sur ``Sec-Fetch-Dest`` ici : le travailleur de service
  d'Odoo 18 (portée ``/odoo``) intercepte toute navigation qui accepte du HTML,
  cadres compris, et la refait lui-même ; la requête arrive alors sans
  ``Sec-Fetch-Dest: iframe`` (mesuré : le cadre du
  panneau refusé alors que le serveur répondait juste à un ``curl``). Un
  chargement ordinaire porte donc aussi ``frame-ancestors <ses origines>`` :
  la même fermeture que ``DENY``, sauf pour les extensions de la personne.
``X-Frame-Options`` reste (les navigateurs qui lisent ``frame-ancestors``
l'ignorent alors) ; une politique qu'Odoo n'aurait pas posée n'est jamais réécrite.

Interrupteur : le paramètre système ``bf_email_management.extension_frame`` à
``0`` coupe tout (le panneau repasse en fenêtre à la relève suivante).
"""
import logging
import re

from odoo import api, fields, http, models
from odoo.exceptions import AccessError, ValidationError
from odoo.http import request

from .bf_email_mobile_device import TOKEN_IDLE_DAYS

_logger = logging.getLogger(__name__)

ORIGINE_EXTENSION = re.compile(
    r"chrome-extension://[a-p]{32}"
    r"|moz-extension://[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}")
# 20 × 53 octets au plus : l'en-tête reste loin des 4 Ko de tampon d'un mandataire
# inverse courant (au-delà, « upstream sent too big header » et un 502 pour tous).
ORIGINES_MAX = 20
PARAM_INTERRUPTEUR = "bf_email_management.extension_frame"
# Les politiques qu'Odoo pose lui-même : la seule qu'on élargit (connexion), ou
# aucune (client web).
POLITIQUE_ODOO = "frame-ancestors 'self'"
CONNEXION = re.compile(r"(?:/[a-z]{2,3}(?:_[A-Za-z0-9]{2,4})?)?/web/login")


def origine_valide(origine):
    return isinstance(origine, str) and bool(ORIGINE_EXTENSION.fullmatch(origine))


def page_de_connexion(chemin):
    return bool(CONNEXION.fullmatch(chemin or ""))


def chemin_du_client(chemin):
    chemin = chemin or ""
    return (chemin in ("/web", "/web/", "/odoo") or chemin.startswith("/odoo/")
            or page_de_connexion(chemin))


def cadre_actif(env):
    valeur = env["ir.config_parameter"].sudo().get_param(PARAM_INTERRUPTEUR, "1")
    return str(valeur).strip().lower() not in ("0", "false", "non", "no", "")


class BfEmailMobileDeviceCadre(models.Model):
    _inherit = "bf.email.mobile.device"

    extension_origin = fields.Char(
        string="Origine de l'extension", readonly=True, copy=False,
        help="Déclarée par l'extension de navigateur à sa relève. Seule cette "
             "origine peut afficher Symbifox dans le panneau latéral.")

    @api.model_create_multi
    def create(self, vals_list):
        if not self.env.su and any(v.get("extension_origin") for v in vals_list):
            raise AccessError("L'origine de l'extension ne se pose pas à la main.")
        return super().create(vals_list)

    def write(self, vals):
        # Une origine plantée à la main (« Mes appareils », RPC) ouvrirait le
        # cadre à une autre extension : seul le sudo de la relève l'écrit.
        if "extension_origin" in vals and not self.env.su:
            raise AccessError("L'origine de l'extension ne se modifie pas à la main.")
        return super().write(vals)

    @api.constrains("extension_origin")
    def _check_extension_origin(self):
        for device in self:
            if device.extension_origin and not origine_valide(device.extension_origin):
                raise ValidationError(
                    "Origine d'extension refusée : seule une origine chrome-extension:// "
                    "ou moz-extension:// complète s'enregistre.")

    def _navigateur_declarer_origine(self, origine):
        """Retient l'origine déclarée par l'extension ; rend vrai si le cadre lui est
        VRAIMENT permis (dans la liste que la page de la personne recevra).

        N'écrit que si elle change (la première relève, une réinstallation) :
        la ligne d'appareil n'est pas réécrite à chaque minute."""
        self.ensure_one()
        # L'interrupteur coupé : la liste est vide, `frame` le dit.
        if not origine_valide(origine):
            return False
        if self.extension_origin != origine:
            self.sudo().write({"extension_origin": origine})
        return origine in self._navigateur_origines_cadre(self.user_id.id)

    @api.model
    def _navigateur_origines_cadre(self, uid=None):
        """Les origines permises (celles des appareils de ``uid`` s'il est donné),
        des plus récemment vues aux plus anciennes."""
        if not cadre_actif(self.env):
            return []
        self.env["bf.email.mobile.device"].flush_model(
            ["extension_origin", "active", "last_seen", "user_id"])
        self.env.cr.execute("""
            SELECT d.extension_origin, MAX(COALESCE(d.last_seen, d.create_date)) AS vu
              FROM bf_email_mobile_device d
              JOIN res_users u ON u.id = d.user_id
             WHERE d.active AND u.active AND NOT u.share
               AND (%s IS NULL OR d.user_id = %s)
               AND d.extension_origin IS NOT NULL
               AND COALESCE(d.last_seen, d.create_date)
                   >= (now() at time zone 'utc') - make_interval(days => %s)
             GROUP BY d.extension_origin
             ORDER BY vu DESC
             LIMIT %s""", [uid, uid, TOKEN_IDLE_DAYS, ORIGINES_MAX])
        # Revalidées ici aussi : une ligne écrite en SQL ne passe pas la contrainte.
        return [o for (o, _vu) in self.env.cr.fetchall() if origine_valide(o)]


class IrHttpCadreNavigateur(models.AbstractModel):
    _inherit = "ir.http"

    @classmethod
    def _authenticate_explicit(cls, auth):
        """Une session web ouverte par le jeton d'un poste meurt avec
        lui. Révoquer l'appareil (« Mes appareils », Dissocier, ou 90 jours
        sans appel) déconnecte aussi le navigateur qu'il avait connecté ; sans
        ceci, la session vivait sa vie de session Odoo ordinaire, prolongée à
        chaque clic, et la révocation ne fermait rien.

        Les sessions ouvertes par mot de passe ne portent pas la clé : une
        requête de plus seulement pour les autres."""
        session = getattr(request, "session", None)
        poste = session.get("bf_email_device_id") if session is not None else None
        if poste and session.uid is not None:
            vivant = False
            try:
                with request.env.cr.savepoint(flush=False):
                    vivant = request.env["bf.email.mobile.device"]._web_session_device_alive(poste)
            except Exception:  # colonne absente pendant une montée, etc.
                _logger.warning("bf_email_management : poste %s non vérifié", poste, exc_info=True)
                vivant = True
            if not vivant:
                _logger.info("bf.email : session web du poste révoqué %s fermée.", poste)
                # Effacée sur disque TOUT DE SUITE : la requête lève ensuite
                # (route authentifiée) et Odoo n'enregistre pas la session
                # d'une requête en erreur. Sans ceci le fichier gardait
                # l'usager, et un appareil réactivé la ressuscitait.
                http.root.session_store.delete(session)
                session.logout(keep_db=True)
                request.env = api.Environment(request.env.cr, None, session.context)
        return super()._authenticate_explicit(auth)

    @classmethod
    def _post_dispatch(cls, response):
        super()._post_dispatch(response)
        try:
            cls._navigateur_ouvrir_cadre(response)
        except Exception:  # un en-tête ne casse jamais une page
            # Au pire, la page garde le refus d'Odoo : le panneau propose la fenêtre.
            _logger.warning("bf_email_management : cadre de l'extension non ouvert", exc_info=True)

    @classmethod
    def _navigateur_ouvrir_cadre(cls, response):
        httpreq = getattr(request, "httprequest", None)
        if httpreq is None or not getattr(request, "env", None):
            return
        if not chemin_du_client(httpreq.path):
            return
        connexion = page_de_connexion(httpreq.path)
        if connexion:
            if httpreq.headers.get("Sec-Fetch-Dest") != "iframe":
                return
            uid = None
        else:
            uid = request.session.uid
            if not uid:
                return
        entetes = response.headers
        politique = entetes.get("Content-Security-Policy")
        if politique not in (None, "", POLITIQUE_ODOO):
            return
        # Le point de sauvegarde : une lecture qui échoue (colonne pas encore
        # montée, délai dépassé) n'avorte pas la transaction de la page.
        with request.env.cr.savepoint(flush=False):
            origines = request.env["bf.email.mobile.device"].sudo()._navigateur_origines_cadre(uid)
        if not origines:
            return
        tete = [POLITIQUE_ODOO] if connexion else ["frame-ancestors"]
        entetes["Content-Security-Policy"] = " ".join([*tete, *origines])
