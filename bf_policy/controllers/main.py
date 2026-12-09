"""Public controllers serving the Blue Fox OS policy plane.

GET  /api/v1/policy/me        merged policy for an authenticated *person*
                              (?seat=<code>: the shared seat profile's, for the
                              person installing it)
POST /api/v1/policy/enroll    give the machine an identity of its own
GET  /api/v1/policy/machine   merged policy for an enrolled *machine*
POST /api/v1/policy/departure-done
                              compte rendu d'un ordre de depart par le poste
                              : jeton de machine + identifiant de
                              l'ordre + `done`, `failed` ou `refused`. C'est un
                              compte rendu `done` en mode effacement qui
                              archive la fiche, et non l'inverse.
GET  /bf_policy/extensions/update.xml
                              update manifest of the Symbifox browser extensions
                              this module serves (public, no secret)

Authentication on /me and /enroll: Authorization: Bearer <token> only,
validated against the org's Authentik userinfo endpoint. ONE claim (the org's
``identity_claim``, email by default) is matched against the Odoo login; no
match or several matches is a refusal. This is the path used by the Anaconda
%pre device flow. An Odoo browser session does not open /me or /enroll.

Whoever the bearer resolves to must then pass ``org.is_user_authorized``,
which refuses portal, archived and out-of-company users in every mode.

Second factor (18.0.2.15.1): when the org has ``mfa_required`` on, /me
and /enroll also require ``mfa`` in the ``amr`` claim of the access token (a
JWT, read once userinfo has accepted it). Authentik does not return ``amr`` from
userinfo, only in the token. A refusal is a 403 BEFORE any machine record or
escrow is written; the installer then falls back to a standalone, unmanaged
machine. /machine is not concerned: no human is present at a re-sync.

Shared seats (18.0.2.12.0): the installer passes a seat profile code (``?seat=``
on /me, ``seat_profile`` in the /enroll body). The person authenticating must
still pass ``is_user_authorized``: they are the installer, not the owner. The
machine is enrolled for the profile, and /machine then serves the profile's
policy for as long as the profile is active and the org stays in sssd mode.

/machine is different by design: no human is present when the re-sync timer
fires, so it authenticates with the per-machine secret issued at enrolment
(``Authorization: Bearer bfos-machine <token>``) and serves the policy of the
user that machine was enrolled for. See bf.policy.machine for what that secret
can and cannot do.

⚠️ Un ordre de depart en vol change ce que /machine rend : des qu'un ordre attend, la reponse est la charge
``bf-policy/order-v1``, qui ne porte QUE l'ordre, autorise ou pas. La charge
``bf-policy/v2`` ne porte plus jamais ``departure.order`` — il finissait dans
un ``policy-public.json`` en 0644, et un agent qui ne connait pas ce bloc
l'ignorait en sortant 0, unite verte.

⚠️ L'en-tete ``X-BFOS-Capabilities`` : le poste y annonce, a
chaque synchronisation, ce que son agent sait faire — ``departure`` quand il
sait lire une charge d'ordre et l'executer. Facultatif, sans secret, sans
droit : il sert a ce que l'ecran de confirmation REFUSE de poser un ordre sur
un poste qui ne l'a pas annonce, au lieu de parier. « Remis » n'etait pas
« remis a un agent qui sait le lire ».

The caller must pass the org's authorization policy (provision_mode) before the
payload is returned. Two secrets can appear in a response: the enrolment
token, which /enroll returns exactly once and never again, and, for orgs in
sssd login mode only, the LDAP bind password that the machine needs to write
its sssd.conf (give that directory account read-only rights).
"""
from __future__ import annotations

import base64
import binascii
import json
import logging
import os
import re
import urllib.error
import urllib.request

from xml.sax.saxutils import escape as xml_escape

from odoo import http
from odoo.http import request
from odoo.tools import config

from ..models.bf_policy import (
    EN_TETE_CAPACITES, RESULTATS_DE_COMPTE_RENDU, EnrolConflict,
    capacites_annoncees, _une_ligne)

_logger = logging.getLogger(__name__)

_USERINFO_TIMEOUT = 10

# Un jeton machine voyage dans le meme en-tete Authorization qu'un porteur
# Authentik, prefixe de ce marqueur. Deux raisons : garder un seul schema
# d'authentification cote client, et pouvoir RECONNAITRE un jeton machine
# envoye par erreur a /me — sinon il partirait en validation chez Authentik,
# qui repondrait « invalide » sans dire pourquoi.
_MACHINE_PREFIX = "bfos-machine "

# Forme de l'UUID tire par la machine. Volontairement large (un uuid4 canonique
# passe, un identifiant maison aussi) mais borne : la valeur arrive d'un client
# non authentifie au moment ou on la lit, et elle finit dans un index SQL.
_MACHINE_UUID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{7,63}$")

_MAX_ENROL_BODY = 4096  # de quoi porter 3 champs courts, pas un televersement


def _seat_profile(org, code):
    """Active seat profile ``code`` of ``org``, or ``(None, error_response)``.

    Returns ``(profile, error)``; ``(empty, None)`` when no code was given.
    Unknown, archived and other-org codes get the same answer."""
    Profile = request.env["bf.policy.seat.profile"].sudo()
    code = str(code or "").strip()
    if not code:
        return Profile, None
    profile = Profile.search([("org_id", "=", org.id), ("code", "=", code)], limit=1)
    if not profile:
        return None, _json_response({"error": "unknown seat profile"}, 404)
    if org.login_mode != "sssd":
        return None, _json_response(
            {"error": "shared seats need the directory login (sssd)"}, 409)
    return profile, None


def _json_response(payload: dict, status: int = 200):
    return request.make_response(
        json.dumps(payload),
        headers=[
            ("Content-Type", "application/json; charset=utf-8"),
            ("Cache-Control", "no-store, no-cache, must-revalidate"),
        ],
        status=status,
    )


def _introspect(userinfo_url: str, token: str) -> dict | None:
    """Validate the bearer token via the IdP userinfo endpoint.

    Returns the claims dict on success, None on any failure (so the caller
    answers 401 rather than leaking IdP error detail).
    """
    if not userinfo_url:
        return None
    req = urllib.request.Request(userinfo_url)
    req.add_header("Authorization", f"Bearer {token}")
    req.add_header("Accept", "application/json")
    try:
        with urllib.request.urlopen(req, timeout=_USERINFO_TIMEOUT) as resp:
            if resp.status != 200:
                return None
            return json.loads(resp.read().decode())
    except (urllib.error.URLError, ValueError, TimeoutError) as exc:
        _logger.warning("[bf_policy] userinfo validation failed: %s", exc)
        return None


def _jwt_claims(token: str) -> dict:
    """Revendications d'un jeton d'acces JWT, SANS verifier la signature.

    Acceptable ici et seulement ici : on ne l'appelle qu'apres que le point
    userinfo du fournisseur a accepte ce jeton-la, ce qui prouve qu'il l'a
    emis tel quel. On lit ce qu'il y a ecrit ; on ne l'authentifie pas.
    Rend {} si le jeton n'est pas un JWT lisible.
    """
    parts = (token or "").split(".")
    if len(parts) != 3:
        return {}
    try:
        payload = parts[1] + "=" * (-len(parts[1]) % 4)
        claims = json.loads(base64.urlsafe_b64decode(payload.encode()).decode())
    except (ValueError, UnicodeDecodeError, binascii.Error):
        return {}
    return claims if isinstance(claims, dict) else {}


def _amr_values(claims) -> list[str]:
    """Methodes d'authentification du jeton (revendication `amr`, RFC 8176).

    Une liste de chaines, ou une chaine seule (meme lecture que `_has_mfa` de
    bf_policy_live). Tout le reste (absent, objet, nombre) vaut liste vide :
    `{"mfa": true}` n'est pas un `amr`, et un jeton opaque n'a pas de
    revendications lisibles.
    """
    amr = claims.get("amr") if isinstance(claims, dict) else None
    if isinstance(amr, str):
        amr = [amr]
    if not isinstance(amr, list):
        return []
    return [v for v in amr if isinstance(v, str)]


def _has_mfa(claims) -> bool:
    """Vrai si le jeton dit qu'un second facteur a ete presente."""
    return "mfa" in _amr_values(claims)


def _issued_to(claims: dict, client_id: str) -> bool:
    """Le jeton a-t-il ete emis pour ce client (aud ou azp) ?"""
    if not client_id:
        return False
    aud = claims.get("aud")
    auds = aud if isinstance(aud, list) else [aud]
    return client_id in auds or claims.get("azp") == client_id


def _match_user(claim_value: str):
    """Usager dont le login est exactement `claim_value`, a la casse pres.

    Rend ``(user, error)``. Pas d'ILIKE : `_` et `%` y sont des jokers, et un
    courriel qui en contient designerait quelqu'un d'autre. Archives compris
    dans la recherche, pour que le refus dise « non autorise » plutot que de
    laisser croire a un jeton inconnu.
    """
    value = (claim_value or "").strip()
    if not value:
        return None, "no usable identity claim"
    request.env.cr.execute(
        "SELECT id FROM res_users WHERE lower(login) = lower(%s) LIMIT 2",
        (value,))
    ids = [row[0] for row in request.env.cr.fetchall()]
    if len(ids) > 1:
        return None, "identity matches several users"
    if not ids:
        return None, None
    return request.env["res.users"].sudo().with_context(
        active_test=False).browse(ids[0]), None


def _request_host() -> str:
    """The host the operator typed at GRUB. Behind a reverse proxy the original
    host arrives in X-Forwarded-Host; fall back to the werkzeug host for
    non-proxied dev.

    ⚠️ With ``proxy_mode`` on, ProxyFix has already folded X-Forwarded-Host
    into ``httprequest.host``, keeping the LAST hop (the one our own proxy
    wrote). Reading the raw header here and keeping its FIRST element picked
    whatever the client had put in front: « X-Forwarded-Host: b, a » chose
    org b while Odoo itself routed the request to a. Without ``proxy_mode``
    (dev), the header's last hop stands in for ProxyFix.
    """
    httprequest = request.httprequest
    if config.get("proxy_mode"):
        return httprequest.host or ""
    forwarded = httprequest.headers.get("X-Forwarded-Host") or ""
    last_hop = forwarded.split(",")[-1].strip()
    return last_hop or httprequest.host or ""


def _capacites() -> list[str]:
    """Ce que l'agent du poste ANNONCE savoir faire, pour CETTE requete.

    « Ordre remis au poste » ne voulait pas dire
    « remis a un agent qui sait le lire ». Un poste du parc dont l'image ne
    porte pas encore l'assistant recevait l'ordre, l'ignorait en sortant 0 avec
    une unite verte, et la fiche l'affichait « remis » pour toujours — aucun
    des deux bouts ne pouvait le savoir, parce que le poste n'annoncait rien.
    Il l'annonce maintenant ici, et l'ecran de confirmation refuse de poser un
    ordre sur un poste qui ne l'a pas annonce.

    L'en-tete est FACULTATIF et son absence n'est pas une erreur : un poste
    d'avant cette version n'en envoie pas, et c'est exactement l'information
    qu'on cherchait. Il ne porte aucun secret, rien ne s'authentifie avec lui,
    et il ne donne aucun droit — il ne sert qu'a ce que l'ecran refuse plutot
    que de parier.
    """
    return capacites_annoncees(
        request.httprequest.headers.get(EN_TETE_CAPACITES) or "")


def _client_ip() -> str:
    # proxy_mode = True → remote_addr is the ProxyFix-corrected client; the
    # client-supplied X-Forwarded-For must not be trusted for the audit log.
    return request.httprequest.remote_addr or "unknown"


def _select_org():
    """Route the request to a bf.policy.org. Returns ``(org, error_response)``;
    exactly one of the two is falsy."""
    Org = request.env["bf.policy.org"].sudo()
    host = _request_host()
    org, status = Org._select_for_host(host)
    if status == 503:
        return None, _json_response({"error": "no policy configured"}, 503)
    if status == 404:
        _logger.warning("[bf_policy] no policy for host=%r", host)
        return None, _json_response(
            {"error": "no policy configured for this domain"}, 404)
    return org, None


def _authorization() -> str:
    return request.httprequest.headers.get("Authorization", "") or ""


def _resolve_person(org, require_mfa=False):
    """Resolve the *person* behind the request, from an Authentik bearer.

    ``require_mfa`` (the org's ``mfa_required``, passed by /me and /enroll
    only) also demands ``mfa`` in the token's ``amr`` claim. Checked AFTER the
    authorization, so a portal user still reads « not authorized ».

    Returns ``(user, error_response)``; exactly one of the two is falsy."""
    auth = _authorization()
    if not auth.startswith("Bearer "):
        return None, _json_response({"error": "authentication required"}, 401)
    credential = auth[len("Bearer "):].strip()
    if credential.startswith(_MACHINE_PREFIX):
        # Repondre precisement plutot que de faire valider un jeton machine
        # par Authentik, qui dirait juste « invalide ».
        return None, _json_response(
            {"error": "machine token: use /api/v1/policy/machine"}, 401)
    claims = _introspect(org.authentik_userinfo_url, credential)
    if not isinstance(claims, dict):
        return None, _json_response(
            {"error": "invalid or unverifiable token"}, 401)
    if org.token_audience_check and not _issued_to(
            _jwt_claims(credential), org.oidc_client_id or ""):
        _logger.warning("[bf_policy] bearer not issued to %r ip=%s",
                        org.oidc_client_id, _client_ip())
        return None, _json_response(
            {"error": "token not issued to the install client"}, 401)
    user, problem = _match_user(str(claims.get(org.identity_claim or "email") or ""))
    if problem:
        _logger.warning("[bf_policy] identity refused (%s) ip=%s",
                        problem, _client_ip())
        return None, _json_response({"error": problem}, 403)
    if not user:
        return None, _json_response({"error": "authentication required"}, 401)
    if not org.is_user_authorized(user):
        _logger.warning("[bf_policy] user %s not authorized ip=%s",
                        user.login, _client_ip())
        return None, _json_response(
            {"error": "user not authorized to provision"}, 403)
    if require_mfa:
        claims_jwt = _jwt_claims(credential)
        if not _has_mfa(claims_jwt):
            # amr n'est pas un secret : le journaliser dit si le fournisseur
            # a vu un mot de passe seul, rien, ou un jeton opaque.
            _logger.warning(
                "[bf_policy] second factor required: user %s amr=%s ip=%s",
                user.login, _amr_values(claims_jwt) or "-", _client_ip())
            return None, _json_response({"error": "second factor required"}, 403)
    return user, None


def _resolve_machine(org, aussi_archivees=False):
    """Machine derriere un `Authorization: Bearer bfos-machine <jeton>`.

    Rend ``(machine, error_response)``. Memes refus, mot pour mot, que ceux que
    /machine rendait avant la factorisation : un jeton inconnu, revoque, ou
    presente sur le domaine d'un autre locataire recoit la meme reponse, pour
    ne rien apprendre a qui essaie.

    ⚠️ `aussi_archivees` n'est passe QUE par le compte rendu de depart, et
    seulement pour reconnaitre un REJEU : un effacement confirme archive
    la fiche, donc le poste qui rejoue son compte rendu perdu recevait 401 et
    ne redemarrait jamais. L'appelant verifie que c'est bien un rejeu exact
    avant de s'en servir, et rend sinon ce 401-la.
    """
    auth = _authorization()
    token = ""
    if auth.startswith("Bearer "):
        credential = auth[len("Bearer "):].strip()
        if credential.startswith(_MACHINE_PREFIX):
            token = credential[len(_MACHINE_PREFIX):].strip()
    if not token:
        return None, _json_response({"error": "machine token required"}, 401)
    machine = request.env["bf.policy.machine"].sudo()._authenticate(
        token, aussi_archivees=aussi_archivees)
    if not machine or machine.org_id != org:
        _logger.warning("[bf_policy] machine token refused ip=%s host=%r",
                        _client_ip(), _request_host())
        return None, _json_response({"error": "invalid machine token"}, 401)
    return machine, None


class BfPolicyController(http.Controller):
    @http.route("/api/v1/policy/me", type="http", auth="public",
                csrf=False, methods=["GET"])
    def policy_me(self, **kwargs):
        org, error = _select_org()
        if error:
            return error
        user, error = _resolve_person(org, require_mfa=bool(org.mfa_required))
        if error:
            return error
        # Le mot de passe de liaison LDAP ne part qu'a un jeton emis au client
        # d'installation, meme quand la verification d'audience est coupee :
        # un jeton d'une autre application du meme fournisseur obtient la
        # politique, pas le compte de service de l'annuaire. Vaut aussi pour la
        # politique d'un poste partage (?seat=).
        credential = _authorization()[len("Bearer "):].strip()
        own_client = _issued_to(_jwt_claims(credential), org.oidc_client_id or "")
        profile, error = _seat_profile(org, kwargs.get("seat"))
        if error:
            return error
        if profile:
            _logger.info("[bf_policy] served seat policy %s to installer=%s ip=%s bind=%s",
                         profile.code, user.login, _client_ip(),
                         "oui" if own_client else "non")
            return _json_response(org.get_policy_json(
                user, bind_password=own_client, seat_profile=profile), 200)
        _logger.info("[bf_policy] served policy for user=%s ip=%s bind=%s",
                     user.login, _client_ip(), "oui" if own_client else "non")
        return _json_response(
            org.get_policy_json(user, bind_password=own_client), 200)

    # ------------------------------------------------------------------ enrol
    @http.route("/api/v1/policy/enroll", type="http", auth="public",
                csrf=False, methods=["POST"])
    def policy_enroll(self, **kwargs):
        """Donne une identite propre a la machine en cours d'installation.

        Appele depuis le %pre, juste apres le device flow, pendant que le
        porteur de l'operateur est encore en main — c'est le seul moment ou une
        personne autorisee est demontrablement devant la machine.
        """
        org, error = _select_org()
        if error:
            return error
        # Refus du second facteur AVANT _enrol : aucune fiche, aucun sequestre.
        user, error = _resolve_person(org, require_mfa=bool(org.mfa_required))
        if error:
            return error

        raw = request.httprequest.get_data(cache=False)[:_MAX_ENROL_BODY]
        try:
            payload = json.loads(raw.decode() or "{}")
        except (ValueError, UnicodeDecodeError):
            payload = None
        if not isinstance(payload, dict):
            return _json_response({"error": "malformed JSON body"}, 400)

        machine_uuid = str(payload.get("machine_uuid") or "").strip()
        if not _MACHINE_UUID_RE.match(machine_uuid):
            return _json_response({"error": "invalid machine_uuid"}, 400)
        profile, error = _seat_profile(org, payload.get("seat_profile"))
        if error:
            return error

        try:
            machine, token = request.env["bf.policy.machine"].sudo()._enrol(
                org, user,
                machine_uuid=machine_uuid,
                hostname=str(payload.get("hostname") or "")[:253],
                os_version=str(payload.get("os_version") or "")[:128],
                amr=", ".join(_amr_values(_jwt_claims(
                    _authorization()[len("Bearer "):].strip()))),
                seat_profile=profile or None,
            )
        except EnrolConflict:
            _logger.warning(
                "[bf_policy] enrol conflict for uuid=%r user=%s ip=%s",
                machine_uuid, user.login, _client_ip())
            return _json_response(
                {"error": "machine already enrolled for another user or seat"}, 409)
        if not machine:
            # Seul cas restant : UUID d'une machine revoquee (cf. _enrol).
            _logger.warning("[bf_policy] enrol refused for uuid=%r ip=%s",
                            machine_uuid, _client_ip())
            return _json_response({"error": "machine revoked"}, 403)

        # Sequestre de la phrase de passe du disque. Optionnel, et
        # volontairement NON bloquant : un enrolement reste valide meme si le
        # depot echoue. C'est l'installateur qui tranche ensuite — il ne se sert
        # de la phrase qu'il a tiree QUE si `disk_escrowed` revient vrai, et
        # retombe sinon sur la saisie manuelle. Le pire scenario, un disque
        # ferme par une phrase que personne ne detient, est ainsi impossible.
        disk_escrowed, escrow_error = False, ""
        if org.disk_escrow:
            passphrase = payload.get("disk_passphrase")
            if isinstance(passphrase, str) and passphrase:
                disk_escrowed, escrow_error = machine._escrow_disk_passphrase(
                    passphrase)
            else:
                escrow_error = "aucune phrase fournie"
        else:
            escrow_error = "sequestre desactive pour cette organisation"

        _logger.info(
            "[bf_policy] enrolled machine=%s user=%s ip=%s escrow=%s",
            machine.hostname, user.login, _client_ip(),
            "oui" if disk_escrowed else f"non ({escrow_error})")
        return _json_response({
            "machine_id": machine.id,
            "machine_uuid": machine.machine_uuid,
            # Rendu UNE fois. Odoo n'en garde que le sha256.
            "token": token,
            "endpoint": f"https://{org._effective_domain()}/api/v1/policy/machine",
            "hostname": machine.hostname,
            "user": user.login,
            "seat_profile": profile.code if profile else "",
            # ⚠️ Contrat avec le %pre : tant que ce drapeau n'est pas vrai, la
            # phrase generee cote machine ne doit servir a rien.
            "disk_escrowed": disk_escrowed,
            "disk_escrow_error": "" if disk_escrowed else escrow_error,
        }, 200)

    # ---------------------------------------------------------------- machine
    @http.route("/api/v1/policy/machine", type="http", auth="public",
                csrf=False, methods=["GET"])
    def policy_machine(self, **kwargs):
        """Sert la politique a une machine enrolee, sans personne devant."""
        org, error = _select_org()
        if error:
            return error

        # Jeton inconnu, revoque (archive → invisible de _authenticate), ou
        # presente sur le domaine d'un autre locataire : meme reponse, pour ne
        # rien apprendre a qui essaie.
        machine, error = _resolve_machine(org)
        if error:
            return error

        capacites = _capacites()

        # --- UN SEUL CHEMIN D'ORDRE, ET IL PASSE D'ABORD -------
        # Des qu'un ordre attend, c'est la charge `bf-policy/order-v1` qui est
        # servie, que l'usager soit encore autorise ou non. Deux defauts
        # fermes d'un coup :
        # 1. Sur le chemin v2, l'ordre partait en cle additive du bloc
        #    `departure` et atterrissait dans `policy-public.json` (0644) : la
        #    personne visee y lisait qu'un effacement etait en route, et le
        #    fichier etait reecrit a chaque passage tant que l'ordre echouait.
        # 2. Un agent qui ne connait pas ce bloc l'IGNORAIT en sortant 0,
        #    unite verte, et la fiche disait « Ordre remis au poste » pour
        #    toujours. Avec un schema a elle, il tombe sur « reponse hors
        #    schema », n'ecrit rien, garde sa politique, et sa synchro le dit.
        # ⚠️ Et la raison d'origine tient toujours : sortir la personne du
        # groupe autorise est LE geste de depart courant, donc l'ordre doit
        # passer meme quand /machine repondrait 403.
        if machine._order_block():
            machine._touch(_client_ip(), capacites)
            machine._mark_order_delivered()
            _logger.warning(
                "[bf_policy] machine=%s : un ordre de depart attend — charge "
                "d'ordre servie (capacites=%r)",
                machine.hostname, ", ".join(capacites))
            return _json_response(org.get_departure_only_json(machine), 200)

        if machine.seat_profile_id:
            profile = machine.seat_profile_id
            # Profil archive ou organisation repassee en comptes locaux : le
            # poste garde sa derniere politique connue et ne recoit plus rien.
            if not profile.active or org.login_mode != "sssd":
                _logger.warning("[bf_policy] machine=%s : seat profile %s inactive",
                                machine.hostname, profile.code)
                return _json_response({"error": "seat profile inactive"}, 403)
            machine._touch(_client_ip())
            _logger.info("[bf_policy] served seat policy %s to machine=%s ip=%s",
                         profile.code, machine.hostname, _client_ip())
            # Pas de mot de passe de liaison non plus : la synchro d'un poste
            # partage reecrit sssd.conf avec le mot de passe deja en place.
            return _json_response(org.get_policy_json(
                request.env["res.users"], bind_password=False,
                seat_profile=profile, machine=machine), 200)

        user = machine.user_id
        if not user or not org.is_user_authorized(user):
            # L'autorisation se rejoue a chaque synchronisation : sortir
            # quelqu'un du groupe autorise doit couper ses postes, pas
            # seulement l'empecher d'en installer un neuf.
            _logger.warning("[bf_policy] machine=%s : user %s no longer authorized",
                            machine.hostname, user.login if user else "?")
            return _json_response({"error": "user not authorized to provision"}, 403)

        # ⚠️ PLUS DE `_mark_order_delivered()` ICI. Aucun ordre ne peut etre
        # en vol a ce point : le chemin d'ordre est passe au-dessus et ne
        # retombe jamais ici. L'appel serait donc mort — et un appel mort
        # finit par se lire comme une garantie, ce qu'il n'est plus.
        machine._touch(_client_ip(), capacites)
        _logger.info("[bf_policy] served policy to machine=%s user=%s ip=%s",
                     machine.hostname, user.login, _client_ip())
        # Sans le mot de passe de liaison LDAP : sur un poste
        # personnel, la synchro ne reapplique pas sssd, elle ne fait que
        # reecrire provisioning.json. L'y remettre a chaque passage defaisait
        # le retrait fait a l'installation. (Un poste PARTAGE, lui, reapplique
        # sssd en reprenant le mot de passe deja en place : branche ci-dessus.)
        return _json_response(
            org.get_policy_json(user, bind_password=False), 200)

    # ------------------------------------------------- compte rendu de depart
    # `save_session=False`, comme la route des extensions juste en dessous :
    # le poste n'a pas de session Odoo a tenir, et laisser Odoo en ouvrir une
    # (et poser son cookie) a chaque compte rendu ne sert qu'a remplir la table
    # des sessions.
    @http.route("/api/v1/policy/departure-done", type="http", auth="public",
                csrf=False, methods=["POST"], save_session=False)
    def departure_done(self, **kwargs):
        """Le poste rend compte d'un ordre de verrouillage ou d'effacement.

        Pourquoi une route a part de /machine : le poste doit pouvoir rendre
        compte APRES avoir detruit ses emplacements de cles, alors qu'il n'a
        plus rien a synchroniser et qu'il va redemarrer. Melanger les deux
        aurait fait du compte rendu un effet de bord d'une lecture.

        Le jeton de machine authentifie l'appelant ; `order_id` dit DE QUEL
        ordre il parle. Aucun des deux n'autorise a ecrire autre chose que
        l'etat de cet ordre-la, sur cette fiche-la.

        TROIS RESULTATS, decrits dans static/schema/order.v1.json :
        - `done`    : execute. En mode effacement, archive la fiche et marque
                      le sequestre a retirer — mais c'est la PAROLE du poste.
        - `failed`  : bute, et retentera a la synchronisation suivante.
        - `refused` : la garde du poste a refuse l'ordre, parce qu'il ne nomme
                      pas SA machine. ⚠️ Le cas n'est PAS une reinstallation :
                      elle tire un UUID neuf, donc une fiche neuve. C'est un
                      `/etc/bluefox/machine.json` qui n'appartient pas au
                      poste — image restauree sur un autre materiel, poste
                      clone, disque deplace. L'ordre reste pose et se lit comme
                      demandant un geste humain : comparer l'UUID de la fiche a
                      celui du poste, reenroler le clone, annuler cet ordre-ci.
                      ⚠️ Sans ce mot, le serveur rendait 400, le poste prenait
                      le 400 pour un refus definitif, et la fiche restait
                      « ordre remis » indefiniment alors que le poste avait dit
                      qu'il n'executerait pas.
        Tout autre mot est un 400 : un vocabulaire ouvert ferait entrer des
        etats que la fiche ne sait pas afficher.
        """
        org, error = _select_org()
        if error:
            return error
        machine, refus_jeton = _resolve_machine(org)

        raw = request.httprequest.get_data(cache=False)[:_MAX_ENROL_BODY]
        try:
            payload = json.loads(raw.decode() or "{}")
        except (ValueError, UnicodeDecodeError):
            payload = None
        if not isinstance(payload, dict):
            payload = None
        # `_une_ligne` AVANT le modele : le detail arrive du poste, et un
        # saut de ligne dedans fabrique une fausse ligne de journal, avec son
        # faux niveau et son faux module. Aplati ici ET dans le modele, parce
        # que `_close_order` est aussi appele hors de cette route.
        result = str((payload or {}).get("result") or "").strip()
        order_id = _une_ligne((payload or {}).get("order_id"))[:128]

        if refus_jeton:
            # ⚠️ UN POSTE QUE SON PROPRE COMPTE RENDU A ARCHIVE. Un
            # effacement confirme archive la fiche : le poste qui rejoue son
            # compte rendu — parce que la coupure Wi-Fi a emporte l'accuse —
            # ne se reconnaissait plus et recevait 401. Il ne redemarrait donc
            # jamais, et tant qu'il tourne la cle maitresse est dans le noyau,
            # donc l'effacement reste reversible.
            # On ne retrouve la fiche archivee que pour un REJEU EXACT, et le
            # refus d'avant sort sinon mot pour mot — rien n'est appris a qui
            # essaie, et AUCUNE trace n'est ecrite sur une fiche revoquee.
            rejeu, _ignore = _resolve_machine(org, aussi_archivees=True)
            if not (payload is not None and rejeu
                    and rejeu._est_un_rejeu(order_id, result)):
                return refus_jeton
            machine = rejeu

        if payload is None:
            return _json_response({"error": "malformed JSON body"}, 400)
        if result not in RESULTATS_DE_COMPTE_RENDU:
            return _json_response(
                {"error": "result must be one of %s"
                          % ", ".join(RESULTATS_DE_COMPTE_RENDU)}, 400)
        ok, reason = machine._close_order(
            order_id,
            result,
            detail=_une_ligne(payload.get("detail"))[:255],
        )
        if not ok:
            # 409 et non 403 : l'appelant est bien la machine, c'est l'ordre
            # qui ne colle pas. Le poste doit pouvoir distinguer « on ne me
            # reconnait pas » de « cet ordre n'est plus d'actualite ».
            # ⚠️ UNE EXCEPTION, ET ELLE EVITE UN POSTE ALLUME POUR TOUJOURS :
            # le rejeu EXACT du dernier ordre ferme repond 200. Un accuse
            # perdu par une coupure Wi-Fi laissait sinon le poste sans jamais
            # redemarrer — et avec lui la fenetre ou l'effacement est encore
            # reversible, la cle maitresse etant dans le noyau tant que le
            # volume est ouvert.
            return _json_response({"error": reason}, 409)
        _logger.warning(
            "[bf_policy] compte rendu de depart recu de %s : %s (%s)",
            machine.hostname, result, reason)
        return _json_response({"accepted": True, "result": result}, 200)

    # --- Extensions Symbifox hors boutique --------------------------------
    # Brave, sur un poste Blue Fox OS, interroge cette adresse pour chaque
    # extension « symbifox » imposee par la politique. On lui repond au format
    # gupdate de Chromium : pour chaque id, la version courante et l'adresse du
    # paquet CRX3 signe, servi en statique par ce module.
    #
    # Public par necessite : le navigateur n'a aucune session a presenter. Rien
    # de secret ici, les paquets sont signes et leur signature fixe leur id :
    # un paquet altere en chemin serait refuse par le navigateur, pas installe.
    @http.route("/bf_policy/extensions/update.xml", type="http", auth="public",
                methods=["GET"], csrf=False, save_session=False)
    def extensions_update(self, **kwargs):
        org, error = _select_org()
        if error:
            return error
        domain = org._effective_domain()
        if not domain:
            return request.make_response("", status=404)
        return request.make_response(
            _extensions_update_xml(domain, _hosted_extensions()),
            headers=[("Content-Type", "application/xml; charset=utf-8"),
                     ("Cache-Control", "no-store")])


_EXTENSIONS_DIR = os.path.join(os.path.dirname(os.path.dirname(__file__)),
                               "static", "extensions")
_EXT_ID_RE = re.compile(r"^[a-p]{32}$")
# Les attributs sont entre apostrophes : `escape` ne les echappe pas d'office.
_XML_ATTR = {"'": "&apos;", '"': "&quot;"}
_VERSION_RE = re.compile(r"^\d+(\.\d+){0,3}$")


def _hosted_extensions() -> dict:
    """index.json des paquets servis, filtre : un id, une version, un fichier
    present. Une entree mal formee est ecartee plutot que servie : elle
    promettrait au navigateur un paquet qu'il ne trouverait pas."""
    try:
        with open(os.path.join(_EXTENSIONS_DIR, "index.json"), encoding="utf-8") as f:
            index = json.load(f)
    except (OSError, ValueError):
        return {}
    ok = {}
    for ext_id, info in (index or {}).items():
        if not (_EXT_ID_RE.match(ext_id or "") and isinstance(info, dict)
                and _VERSION_RE.match(str(info.get("version", "")))):
            continue
        if os.path.isfile(os.path.join(_EXTENSIONS_DIR, f"{ext_id}.crx")):
            ok[ext_id] = str(info["version"])
    return ok


def _extensions_update_xml(domain: str, hosted: dict) -> str:
    apps = "".join(
        f"  <app appid='{ext_id}'>"
        f"<updatecheck codebase='https://{xml_escape(domain, _XML_ATTR)}/bf_policy/static/extensions/{ext_id}.crx'"
        f" version='{version}' /></app>\n"
        for ext_id, version in sorted(hosted.items()))
    return ("<?xml version='1.0' encoding='UTF-8'?>\n"
            "<gupdate xmlns='http://www.google.com/update2/response' protocol='2.0'>\n"
            f"{apps}</gupdate>\n")
