"""L'API que consulte l'application Android du coffre de tokens.

Trois choses seulement, parce qu'il n'y a rien d'autre à demander au serveur :
la marque de l'instance, l'appariement, et le contenu **chiffré** du coffre.

🔴 Aucune route ne peut rendre une graine, et ce n'est pas une politique, c'est
un fait : le serveur n'en détient aucune. `secret_cipher` est du chiffré dont la
clé se dérive d'une phrase de passe qui ne lui est jamais envoyée.

⚠️ `save_session=False` partout où l'authentification passe par le jeton
porteur : sans ça, chaque appel d'une application mobile crée une session Odoo
qui ne servira jamais et que rien ne nettoie.
"""
import datetime
import functools
import json
import logging
import re
import urllib.parse

from markupsafe import Markup
from werkzeug.utils import redirect as wz_redirect

from odoo import fields, http
from odoo.exceptions import AccessError, UserError
from odoo.http import request

_logger = logging.getLogger(__name__)

# ── Péremption locale : le coupe-circuit qui n'a besoin de personne ──────
#
# 🔴 Un jeton refusé rend 401, et l'application efface alors
# tout ce qu'elle garde. Mais le 401 n'arrive qu'au PROCHAIN appel : un
# téléphone en mode avion, ou une application jamais rouverte, garde ses
# données indéfiniment. C'est le seul cas que ni le 401 ni un message poussé ne
# couvrent, et c'est précisément celui d'un téléphone qui part avec la personne.
#
# Le serveur annonce donc un délai, et l'application s'efface d'elle-même au
# bout de ce délai SANS contact authentifié réussi. Le compteur ne se remet à
# zéro que sur une réponse authentifiée : `/ping` est public, le relire ne
# prouve rien et ne doit rien rallonger.
#
# ⚠️ La clé est PARTAGÉE par les cinq surfaces mobiles de la maison et
# recopiée dans chacune plutôt que mise en commun : aucun de ces modules ne
# dépend des autres, et le coffre de tokens surtout pas. Une valeur, cinq
# lecteurs, zéro dépendance.
CLE_PEREMPTION = "bf_mobile.wipe_after_days"
PEREMPTION_DEFAUT = 30


def _peremption_locale(env):
    """Jours sans contact authentifié au bout desquels l'app s'efface.

    Rend 0 quand la garde est volontairement désarmée.

    🔴 Clé ABSENTE n'est PAS zéro. Un paramètre jamais posé doit rendre le
    défaut, sinon la garde serait désarmée partout où personne n'a rien
    configuré, c'est-à-dire partout. L'état qu'on obtient sans rien faire doit
    être l'état sûr.
    """
    brut = env["ir.config_parameter"].sudo().get_param(CLE_PEREMPTION)
    if brut is None or brut is False or str(brut).strip() == "":
        return PEREMPTION_DEFAUT
    try:
        jours = int(str(brut).strip())
    except (TypeError, ValueError):
        _logger.warning(
            "Péremption locale : %r n'est pas un nombre de jours, "
            "le défaut de %s s'applique.", brut, PEREMPTION_DEFAUT)
        return PEREMPTION_DEFAUT
    return max(jours, 0)


BASE = "/bf_otp/mobile/v1"
API_VERSION = 1

# Le schéma de lien profond de l'application. Réglable, parce qu'un locataire
# peut publier l'application sous un autre identifiant de paquet.
PARAM_SCHEMAS = "bf_otp.mobile_redirect_schemes"
SCHEMAS_DEFAUT = "com.bluefoxconsultant.otp://"

# Les couleurs livrées par Odoo lui-même. Les laisser passer pour de la marque
# ferait porter le violet d'Odoo à une application qui se veut aux couleurs du
# locataire.
COULEURS_ODOO = {"#714B67", "#875A7B", "#212529", "#017E84"}


def _serialisable(valeur):
    """Rend en JSON ce que l'ORM produit et que `json` ignore.

    🔴 Payé en production le 2026-09-02, sur un vrai téléphone : `read()` rend
    `last_used` en `datetime`, et `json.dumps` lève. Un coffre neuf n'a aucun
    token utilisé, donc `last_used` y vaut `False`, qui se sérialise très bien :
    les essais passaient au vert et la route tombait dès qu'on avait touché un
    seul code. Un compte d'essai vide n'est pas un petit compte, c'est un compte
    qui n'a pas les valeurs qui cassent.

    ISO 8601, et le fuseau reste implicite en UTC comme partout dans Odoo.
    """
    if isinstance(valeur, datetime.datetime):
        return valeur.isoformat(sep=" ")
    if isinstance(valeur, datetime.date):
        return valeur.isoformat()
    raise TypeError("Type non sérialisable : %r" % type(valeur))


def _json(payload, status=200):
    return request.make_response(
        json.dumps(payload, default=_serialisable),
        headers=[("Content-Type", "application/json; charset=utf-8")],
        status=status,
    )


def _corps(**kw):
    """Le corps JSON de la requête, ou les paramètres de formulaire."""
    brut = request.httprequest.get_data(as_text=True)
    if brut:
        try:
            return json.loads(brut)
        except ValueError:
            pass
    return kw


def _redirection_permise(redirect):
    """Vrai quand la cible est un schéma d'application de cette instance.

    🔴 Sans ce contrôle, `/auth/start` est une redirection ouverte qui remet un
    code d'échange vivant à l'URL que l'appelant nomme.
    """
    schemas = (request.env["ir.config_parameter"].sudo().get_param(PARAM_SCHEMAS)
               or SCHEMAS_DEFAUT)
    permis = tuple(s.strip() for s in schemas.split(",") if s.strip())
    return bool(redirect) and bool(permis) and redirect.startswith(permis)


# ── Page d'accord à l'appariement ────────────────────────────────────────
# Reprise de `bf_sms_archive`, qui avait fermé ce
# trou chez lui : `/auth/start` émettait le code sur un simple GET authentifié
# et repartait aussitôt vers le schéma de l'application. Une application tierce
# du téléphone qui déclare ce schéma ouvrait l'URL dans le navigateur où la
# personne est connectée, avec SON défi PKCE, et obtenait un jeton porteur sur
# le coffre (sel, témoin, chiffrés : de quoi attaquer la phrase hors ligne)
# sans que personne ne voie rien. PKCE ne protège pas contre l'initiateur.
# Dupliquée plutôt que partagée : `bf_otp` ne dépend d'aucun module maison.
_ENTETES_ACCORD = [
    ("Content-Type", "text/html; charset=utf-8"),
    # Jamais dans un cadre : une page tierce qui l'encadrerait en transparence
    # ferait toucher « Autoriser » à l'aveugle (détournement de clic).
    ("X-Frame-Options", "DENY"),
    # ⚠️ Pas de `form-action` : Chrome l'applique aussi à la REDIRECTION qui
    # suit l'envoi du formulaire, et le retour vers le schéma de l'application
    # serait bloqué sans un mot.
    ("Content-Security-Policy",
     "frame-ancestors 'none'; default-src 'none'; style-src 'unsafe-inline'"),
    # La page porte le jeton CSRF de la session.
    ("Cache-Control", "no-store"),
    ("Referrer-Policy", "no-referrer"),
]

_STYLE_ACCORD = Markup(
    "body{margin:0;background:#f4f5f7;color:#1f2328;"
    "font:16px/1.5 system-ui,-apple-system,'Segoe UI',Roboto,sans-serif}"
    "main{max-width:26rem;margin:0 auto;padding:2rem 1.25rem}"
    "h1{font-size:1.35rem;line-height:1.3;margin:0 0 1.25rem}"
    "dl{background:#fff;border:1px solid #d8dce1;border-radius:.5rem;"
    "padding:.25rem 1rem;margin:0 0 1.25rem}"
    "dt{font-size:.8rem;color:#57606a;margin-top:.75rem}"
    "dd{margin:0 0 .75rem;overflow-wrap:anywhere}"
    "small{color:#57606a}"
    "p{margin:0 0 1.5rem;color:#3d444d}"
    "button{display:block;width:100%;font:inherit;font-weight:600;"
    "padding:.8rem;border-radius:.5rem;margin-bottom:.75rem;cursor:pointer}"
    ".oui{background:#1f2328;color:#fff;border:1px solid #1f2328}"
    ".non{background:#fff;color:#1f2328;border:1px solid #8c959f}"
)


def _rebondir(demande, **params):
    """Retour vers le lien profond de l'application, `state` toujours joint.

    ⚠️ Les échecs repartent par le lien profond en `?error=`, jamais en page
    HTML : une page d'erreur laisserait l'application attendre pour toujours un
    retour qui n'arrive pas. 303 après le POST de la page d'accord, pour que le
    navigateur ne renvoie pas le formulaire.
    """
    redirect = demande["redirect"]
    sep = "&" if "?" in redirect else "?"
    requete = urllib.parse.urlencode({**params, "state": demande["state"]})
    code = 303 if request.httprequest.method == "POST" else 302
    return wz_redirect(f"{redirect}{sep}{requete}", code=code)


def _page_accord(demande):
    """La page qui dit à la personne ce qu'elle s'apprête à autoriser.

    Sans JavaScript, lisible sur un téléphone, dans la langue de l'usager. Rien
    de secret n'y figure. Toute valeur venue de l'URL est échappée (`Markup`
    échappe ce qu'on lui interpole).
    """
    env = request.env
    user = env.user
    champs = Markup("").join(
        Markup('<input type="hidden" name="%s" value="%s"/>') % (nom, demande[nom])
        for nom in ("redirect", "state", "code_challenge",
                    "code_challenge_method", "device_name"))
    appareil = Markup("")
    if demande["device_name"]:
        appareil = Markup("<dt>%s</dt><dd>%s</dd>") % (
            env._("Device"), demande["device_name"])
    page = Markup(
        '<!DOCTYPE html><html lang="%(lang)s"><head><meta charset="utf-8"/>'
        '<meta name="viewport" content="width=device-width, initial-scale=1"/>'
        '<meta name="robots" content="noindex"/>'
        "<title>Symbifox Tokens</title><style>%(style)s</style></head>"
        "<body><main><h1>%(titre)s</h1>"
        "<dl><dt>%(l_compte)s</dt><dd>%(nom)s<br/><small>%(login)s</small></dd>"
        "%(appareil)s"
        "<dt>%(l_acces)s</dt><dd>%(acces)s</dd></dl>"
        "<p>%(avis)s</p>"
        '<form method="post" action="%(action)s">'
        '<input type="hidden" name="csrf_token" value="%(csrf)s"/>%(champs)s'
        '<button class="oui" type="submit" name="decision" value="allow">%(oui)s</button>'
        '<button class="non" type="submit" name="decision" value="deny">%(non)s</button>'
        "</form></main></body></html>"
    ) % {
        "lang": (env.lang or "en_US").split("_")[0],
        "style": _STYLE_ACCORD,
        "titre": env._("An app wants to access your OTP token vault"),
        "l_compte": env._("Account"),
        "nom": user.name or "",
        "login": user.login or "",
        "appareil": appareil,
        "l_acces": env._("Access requested"),
        "acces": env._("Your OTP token vault, encrypted (the passphrase is "
                       "still needed to open it)"),
        "avis": env._("Only allow this if you just started signing in from the "
                      "app on your phone."),
        "action": f"{BASE}/auth/consent",
        "csrf": request.csrf_token(),
        "champs": champs,
        "oui": env._("Allow"),
        "non": env._("Deny"),
    }
    return request.make_response(page, headers=_ENTETES_ACCORD)


def _exiger_base64(valeur, nom, minimum, maximum, urlsafe=False):
    """Refuse ce qui n'est pas du base64 d'une taille plausible, en levant
    une UserError que l'enveloppe traduit en 400 propre."""
    import base64
    import binascii
    if not isinstance(valeur, str) or not valeur:
        raise UserError("%s manquant" % nom)
    try:
        if urlsafe:
            octets = base64.urlsafe_b64decode(valeur + "=" * (-len(valeur) % 4))
        else:
            octets = base64.b64decode(valeur, validate=True)
    except (binascii.Error, ValueError):
        raise UserError("%s n'est pas du base64" % nom)
    if not minimum <= len(octets) <= maximum:
        raise UserError("%s : %d octets, attendu entre %d et %d"
                        % (nom, len(octets), minimum, maximum))


def _authentifie(fn):
    """Résout le jeton porteur, bascule l'environnement, ou répond 401."""
    @functools.wraps(fn)
    def enveloppe(self, *args, **kw):
        entete = request.httprequest.headers.get("Authorization", "")
        jeton = entete[7:].strip() if entete.startswith("Bearer ") else None
        appareil = request.env["bf.otp.device"]._resolve(jeton)
        if not appareil:
            return _json({"error": "unauthorized"}, 401)
        # 🔴 Battement hors transaction : voir ``_touch_last_seen``. Écrire
        # ``last_seen`` ici mettait un UPDATE de la ligne d'appareil dans la
        # transaction de CHAQUE requête, et deux appels simultanés du même
        # téléphone s'annulaient l'un l'autre sous REPEATABLE READ.
        appareil._touch_last_seen()
        request.update_env(user=appareil.user_id.id)
        # Le téléphone n'envoie ni cookie de session ni Accept-Language : sans ceci, les
        # messages des modèles (`_()`) renvoyés à l'application, et qu'elle affiche tels
        # quels, sortiraient dans la langue par défaut de la requête, pas dans la sienne.
        installees = {code for code, _nom in request.env["res.lang"].get_installed()}
        langue = appareil.user_id.lang
        request.update_context(lang=langue if langue in installees else "en_US")
        try:
            # 🔴 Le point de reprise n'est PAS décoratif. Attraper une erreur
            # métier et rendre un JSON au lieu de la laisser remonter empêche
            # Odoo d'annuler la requête : l'écriture refusée reste en base et
            # la transaction se valide quand même à la fin. Mesuré ici : le
            # garde « pas de graine en clair » levait bien, la route répondait
            # bien 400, et le token à graine lisible était bel et bien créé.
            # Une écriture refusée qui persiste est pire qu'une absence de
            # garde, parce qu'elle donne l'illusion d'un refus.
            with request.env.cr.savepoint():
                return fn(self, appareil, *args, **kw)
        except (UserError, AccessError) as exc:
            return _json({"error": str(exc)}, 400)
        except (TypeError, ValueError):
            # ⚠️ Trace complète, pas une ligne d'information. Ces deux
            # exceptions sont presque toujours la faute de l'appelant, mais pas
            # toujours : un défaut de sérialisation d'ici tombe dans la même
            # branche, et le journaliser comme « requête mal formée » l'a fait
            # passer pour une erreur du téléphone pendant qu'il venait du
            # serveur. Payé le 2026-09-02.
            _logger.exception("API mobile du coffre : requête refusée")
            return _json({"error": "bad_request"}, 400)
        except Exception:  # noqa: BLE001
            _logger.exception("API mobile du coffre : erreur inattendue")
            return _json({"error": "server_error"}, 500)
    return enveloppe


def _marque():
    """L'identité visuelle de l'instance, pour que l'application la porte.

    Lue **défensivement**. `report_brand_*` vient de `bluefox_branding`, qui
    peut ne pas être installé ; `primary_color` et `secondary_color` sont des
    champs natifs de `res.company` et servent de repli. ⚠️ Le module s'appelle
    `bluefox_branding` et non `bf_branding`, et sa présence ne se sonde pas par
    `ir.module.module`, que la plupart des comptes ne peuvent pas lire : on lit
    les champs, avec repli.

    Une instance sans aucune marque est une instance normale, pas une erreur :
    l'application possède le défaut Symbifox.

    ⚠️ Les couleurs sont validées en `#RRGGBB` avant d'être envoyées. Une valeur
    mal saisie atteindrait sinon un analyseur de couleur sur le téléphone, et
    « l'application ne s'ouvre plus » est une mauvaise façon d'apprendre que
    quelqu'un a tapé « bleu » dans un champ de configuration.
    """
    societe = request.env.company.sudo()

    def couleur(*noms):
        for nom in noms:
            if nom not in societe._fields:
                continue
            valeur = (societe[nom] or "").strip()
            if (re.fullmatch(r"#[0-9A-Fa-f]{6}", valeur)
                    and valeur.upper() not in COULEURS_ODOO):
                return valeur.upper()
        return None

    return {
        "name": societe.name or "",
        "primary": couleur("report_brand_primary", "primary_color"),
        "dark": couleur("report_brand_dark", "secondary_color"),
        "logo_url": "/web/binary/company_logo",
    }


class BfOtpMobileApi(http.Controller):

    # ── Découverte ────────────────────────────────────────────────────
    @http.route(f"{BASE}/ping", type="http", auth="public", methods=["GET"],
                csrf=False, save_session=False)
    def ping(self, **kw):
        """Sonde publique : l'application s'habille avant toute connexion.

        Public à dessein. Un nom de société et deux couleurs ne révèlent rien :
        le domaine dit déjà à qui appartient ce serveur. En échange,
        l'application n'a pas d'écran gris avant de savoir chez qui elle est.
        """
        return _json({
            "ok": True,
            "module": "bf_otp",
            # Le délai de péremption locale : voir `_peremption_locale`.
            "wipe_after_days": _peremption_locale(request.env),
            # ⚠️ Plus de « version » depuis la 18.0.12.4.1 (audit de sécurité,
            # point D) : cette sonde est PUBLIQUE, et la version exacte du module
            # désignait à qui cherche une version vulnérable les instances à
            # viser. Ni l'application ni l'extension ne la lisaient ; le contrat
            # se lit dans `api`.
            "api": API_VERSION,
            "branding": _marque(),
            # ⚠️ L'application ne doit PAS déduire le RP ID de l'adresse
            # saisie : « bluefoxconsultant.com » et « www.bluefoxconsultant.com »
            # sont deux parties de confiance différentes pour WebAuthn, et une
            # clé enrôlée sous l'une n'ouvre rien sous l'autre. Le serveur dit
            # lequel il utilise, une fois pour toutes.
            "rp_id": request.httprequest.host.split(":")[0],
            # L'application doit savoir avant de lancer un appariement
            # que le serveur exigera un vérificateur.
            "pkce": "S256",
        })

    # ── Appariement ───────────────────────────────────────────────────
    @http.route(f"{BASE}/auth/start", type="http", auth="user", methods=["GET"],
                csrf=False)
    def auth_start(self, **kw):
        """Valide la demande et REND la page d'accord. Aucun code n'est émis ici.

        `auth="user"` : ouverte dans le navigateur du téléphone, cette route
        profite de la session Odoo existante ; sinon Odoo montre sa page de
        connexion, qui mène elle-même à Authentik, puis revient ici.

        🔴 Jusqu'à la 18.0.12.3.2, ce GET émettait le code et
        rebondissait aussitôt vers l'application, sans rien montrer. Seul le
        POST « Autoriser » de `/auth/consent` l'émet désormais.
        """
        erreur, demande = self._appariement(kw)
        if erreur is not None:
            return erreur
        if request.env["bf.otp.device"]._plafond_atteint(request.env.user.id):
            return _rebondir(demande, error="too_many_devices")
        return _page_accord(demande)

    @http.route(f"{BASE}/auth/consent", type="http", auth="user",
                methods=["POST"], csrf=True)
    def auth_consent(self, **kw):
        """Réponse de la page d'accord. `csrf=True` : sans le jeton de la
        session, Odoo refuse le POST avant de nous appeler.

        ⚠️ Tout est REVALIDÉ : les champs cachés viennent du navigateur, donc de
        n'importe qui. L'usager, lui, vient de la session, jamais du formulaire.
        """
        erreur, demande = self._appariement(kw)
        if erreur is not None:
            return erreur
        if kw.get("decision") != "allow":
            _logger.info("Coffre de tokens : appariement refusé par %s sur la "
                         "page d'accord", request.env.user.login)
            return _rebondir(demande, error="access_denied")
        try:
            code = request.env["bf.otp.device"]._issue_pending(
                request.env.user.id, name=demande["device_name"],
                challenge=demande["code_challenge"])
        except UserError:
            return _rebondir(demande, error="too_many_devices")
        return _rebondir(demande, code=code)

    def _appariement(self, kw):
        """Valide une demande : `(réponse d'erreur, None)` ou `(None, demande)`.

        UNE définition pour le GET et le POST, sans quoi la page d'accord
        finirait par accepter ce que la page d'ouverture refuse.
        """
        redirect = kw.get("redirect") or ""
        if not _redirection_permise(redirect):
            return request.make_response(
                request.env._("Redirect not allowed."), status=400,
                headers=[("Content-Type", "text/plain; charset=utf-8")]), None
        demande = {
            "redirect": redirect,
            "state": kw.get("state") or "",
            "code_challenge": (kw.get("code_challenge") or "").strip(),
            "code_challenge_method": (kw.get("code_challenge_method") or "S256").upper(),
            "device_name": (kw.get("device_name") or "").strip()[:120],
        }
        if not request.env.user.has_group("bf_otp.group_otp_user"):
            return _rebondir(demande, error="no_access"), None
        if not demande["code_challenge"] or demande["code_challenge_method"] != "S256":
            return _rebondir(demande, error="pkce_required"), None
        return None, demande

    @http.route(f"{BASE}/auth/exchange", type="http", auth="public",
                methods=["POST"], csrf=False, save_session=False)
    def auth_exchange(self, **kw):
        donnees = _corps(**kw)
        appareil = request.env["bf.otp.device"]._exchange(
            (donnees.get("code") or "").strip(),
            (donnees.get("code_verifier") or "").strip())
        if not appareil:
            return _json({"error": "invalid_or_expired_code"}, 401)
        request.update_env(user=appareil.user_id.id)
        reponse = _json({
            "token": appareil.sudo().device_token,
            "user_id": appareil.user_id.id,
            "user_name": appareil.user_id.name or "",
        })
        # ⚠️ Scellé APRÈS la construction de la réponse, jamais avant : le clair
        # n'existe plus que dans ce corps HTTP, l'empreinte suffit ensuite.
        appareil._seal()
        return reponse

    @http.route(f"{BASE}/logout", type="http", auth="public", methods=["POST"],
                csrf=False, save_session=False)
    @_authentifie
    def logout(self, appareil, **kw):
        appareil.sudo().write({"active": False})
        return _json({"ok": True})

    # ── Le coffre, chiffré ────────────────────────────────────────────
    @http.route(f"{BASE}/vault", type="http", auth="public", methods=["GET"],
                csrf=False, save_session=False)
    @_authentifie
    def vault(self, appareil, **kw):
        coffre = request.env["bf.otp.vault"].get_my_vault()
        return _json({"vault": coffre or None, "branding": _marque()})

    @http.route(f"{BASE}/tokens", type="http", auth="public", methods=["GET"],
                csrf=False, save_session=False)
    @_authentifie
    def tokens(self, appareil, **kw):
        return _json({"tokens": request.env["bf.otp.token"].load_my_tokens()})

    # ── Clés d'accès : la MÊME que sur le site ────────────────────────
    @http.route(f"{BASE}/credential/add", type="http", auth="public",
                methods=["POST"], csrf=False, save_session=False)
    @_authentifie
    def credential_add(self, appareil, **kw):
        """Enregistre une clé d'accès enrôlée depuis le téléphone.

        ⚠️ Le scellé arrive tout fait : l'application a dérivé le secret PRF et
        chiffré la clé du coffre avec, exactement comme le navigateur. Le
        serveur ne vérifie aucune signature WebAuthn et n'a pas à le faire, il
        n'accorde aucun droit sur la foi de cette clé.

        🔴 L'identifiant de partie de confiance est le DOMAINE, pas
        l'application : c'est ce qui fait qu'une clé enrôlée ici ouvre aussi le
        coffre depuis le site, et l'inverse. Android ne l'autorise que si le
        domaine publie la déclaration Digital Asset Links correspondante.
        """
        d = _corps(**kw)
        # ⚠️ Forme et taille avant écriture. Le modèle ne valide rien de
        # ces champs, et sans borne un client pouvait y ranger des mégaoctets
        # ou n'importe quel texte, que le site tenterait ensuite de décoder.
        _exiger_base64(d.get("credential_id"), "credential_id", 16, 1024, urlsafe=True)
        _exiger_base64(d.get("prf_salt"), "prf_salt", 16, 64)
        _exiger_base64(d.get("wrapped_secret"), "wrapped_secret", 32, 256)
        _exiger_base64(d.get("wrapped_iv"), "wrapped_iv", 12, 16)
        # Le nom par défaut se lit dans le coffre de la personne : dans sa langue, que
        # `_authentifie` a posée sur la requête.
        request.env["bf.otp.vault"].add_credential(
            (d.get("name") or request.env._("Phone")).strip()[:120],
            d.get("credential_id"), d.get("prf_salt"),
            d.get("wrapped_secret"), d.get("wrapped_iv"))
        return _json({"ok": True, "vault": request.env["bf.otp.vault"].get_my_vault()})

    @http.route(f"{BASE}/credential/remove", type="http", auth="public",
                methods=["POST"], csrf=False, save_session=False)
    @_authentifie
    def credential_remove(self, appareil, **kw):
        d = _corps(**kw)
        request.env["bf.otp.vault"].remove_credential(int(d.get("id") or 0))
        return _json({"ok": True, "vault": request.env["bf.otp.vault"].get_my_vault()})

    # ── Ajouter un token, lu au code QR sur le téléphone ──────────────
    @http.route(f"{BASE}/token/save", type="http", auth="public",
                methods=["POST"], csrf=False, save_session=False)
    @_authentifie
    def token_save(self, appareil, **kw):
        """Enregistre un token dont la graine a été chiffrée SUR le téléphone.

        🔴 Un code QR `otpauth://` contient la graine en clair. Elle est donc
        lue, chiffrée et effacée dans l'application ; ce qui arrive ici est du
        chiffré, comme tout le reste. Le garde du modèle refuse d'ailleurs
        qu'une graine base32 ou une adresse `otpauth://` entre dans
        `secret_cipher` : si l'application cessait de chiffrer, l'écriture
        échouerait au lieu de remplir la base de graines.

        ⚠️ `save_token` filtre lui-même les champs permis. On ne rajoute pas de
        filtre ici : deux listes de champs autorisées finissent toujours par
        diverger, et c'est celle du modèle qui fait autorité.
        """
        d = _corps(**kw)
        valeurs = d.get("values") if isinstance(d.get("values"), dict) else d
        identifiant = request.env["bf.otp.token"].save_token(
            valeurs, token_id=d.get("token_id") or None)
        return _json({
            "ok": True,
            "id": identifiant,
            "tokens": request.env["bf.otp.token"].load_my_tokens(),
        })

    # ── Usage : ce que « taper pour copier » remonte ──────────────────
    @http.route(f"{BASE}/touch", type="http", auth="public", methods=["POST"],
                csrf=False, save_session=False)
    @_authentifie
    def touch(self, appareil, **kw):
        """Horodate un token qui vient d'être copié.

        ⚠️ Le tri « les plus récents » ne veut rien dire si seul le site
        alimente la date. Sans cette route, copier depuis le téléphone laisserait
        le token au fond de la liste, et l'ordre paraîtrait figé.
        """
        donnees = _corps(**kw)
        request.env["bf.otp.token"].touch_token(int(donnees.get("token_id") or 0))
        return _json({"ok": True})

    # ── L'archive : le même rangement que sur le site ─────────────────
    @http.route(f"{BASE}/archive", type="http", auth="public", methods=["POST"],
                csrf=False, save_session=False)
    @_authentifie
    def archive(self, appareil, **kw):
        """Range un token dans l'archive, ou l'en ressort.

        ⚠️ Le rangement doit franchir les surfaces, sinon il n'en est pas un :
        archiver sur le site et retrouver la liste intacte sur le téléphone
        donnerait deux coffres au lieu d'un, et personne n'archiverait plus.

        ⚠️ Rien ici ne touche `active`. Le téléphone n'a AUCUNE route vers la
        corbeille, et c'est volontaire : le geste irréversible se fait là où
        l'on peut lire l'avertissement en entier.
        """
        donnees = _corps(**kw)
        token_id = int(donnees.get("token_id") or 0)
        # 🔴 `bool()` ne suffit pas. Un corps de FORMULAIRE livre des chaînes, et
        # `bool("false")` vaut True : « désarchiver » aurait archivé. Les autres
        # routes coercent déjà (`int(...)`), celle-ci doit lire les deux formes.
        brut = donnees.get("archived")
        ranger = (brut if isinstance(brut, bool)
                  else str(brut).strip().lower() in ("1", "true", "yes", "on"))
        Token = request.env["bf.otp.token"]
        if ranger:
            Token.archive_token(token_id)
        else:
            Token.unarchive_token(token_id)
        return _json({"ok": True, "archived": ranger})

    @http.route(f"{BASE}/bump", type="http", auth="public", methods=["POST"],
                csrf=False, save_session=False)
    @_authentifie
    def bump(self, appareil, **kw):
        """Avance le compteur d'un token HOTP.

        🔴 Un HOTP est à usage unique : son compteur DOIT avancer là où le code
        est produit, sinon le téléphone et le site rendent éternellement le même
        code et le service le refuse au deuxième usage.
        """
        donnees = _corps(**kw)
        request.env["bf.otp.token"].bump_counter(
            int(donnees.get("token_id") or 0), int(donnees.get("counter") or 0))
        return _json({"ok": True})
