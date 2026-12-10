"""La page de l'invité externe : son lien personnel, sans compte.

`/approbation/<ligne>/<jeton>` : la demande, le document figé et son
empreinte, puis « J'approuve » ou « Je demande une correction » avec un motif.

Gardes (patron de bf_sign, corrigé là où il cède) :

* jeton comparé à temps constant, en octets (`compare_digest` sur des chaînes
  non ASCII lève une erreur : un lien trafiqué donnait une erreur 500) ;
* au plus 10 jetons faux par adresse IP ET par ligne en 5 minutes (par ligne :
  derrière un mandataire sans `proxy_mode`, tous les invités partagent une
  adresse, et un plafond par adresse seule les coupait tous) ;
* un collègue (compte interne) ne répond pas par lien : il est renvoyé dans
  Odoo, où son identité est sa session ;
* le code par courriel, si la demande l'exige, est lié à la SESSION du
  navigateur et non à la ligne : un lien transféré après vérification n'ouvre
  rien chez quelqu'un d'autre. Il ne part que sur un clic (POST) : les filtres
  de courrier qui ouvrent les liens pour les vérifier n'en déclenchent pas ;
* le gabarit ne reçoit que des dictionnaires, jamais une fiche en sudo ;
* page non indexée, jamais en cache, jamais dans un cadre, sans Referer ;
* le document se télécharge (jamais affiché dans la page de notre domaine),
  et seulement s'il a encore l'empreinte prise à l'envoi.
"""
import hashlib
import hmac
import logging
import threading
import time
from collections import defaultdict

from markupsafe import Markup

from odoo import fields, http
from odoo.exceptions import UserError
from odoo.http import request
from odoo.tools import is_html_empty
from odoo.tools.misc import format_date, format_datetime

_logger = logging.getLogger(__name__)

_verrou = threading.Lock()
_echecs = defaultdict(list)
ECHECS_MAX = 10
FENETRE = 300  # secondes

CLE_SESSION = "bf_approval_codes"
ID_MAX = 2 ** 31 - 1
MOTIF_MAX = 2000


def _ip():
    """L'adresse du client, celle de la socket : `proxy_mode` l'a déjà
    corrigée derrière le mandataire. Lire X-Forwarded-For nous-mêmes ferait
    confiance à un en-tête que le client choisit (même règle que bf_sign)."""
    try:
        return request.httprequest.remote_addr or "inconnue"
    except Exception:  # noqa: BLE001
        return "inconnue"


def _agent():
    try:
        return request.httprequest.headers.get("User-Agent", "")[:512]
    except Exception:  # noqa: BLE001
        return ""


def _bloquee(ligne_id):
    cle = (_ip(), ligne_id)
    maintenant = time.monotonic()
    with _verrou:
        recents = [t for t in _echecs.get(cle, ()) if t > maintenant - FENETRE]
        if recents:
            _echecs[cle] = recents
        else:
            _echecs.pop(cle, None)  # rien ne s'accumule
        return len(recents) >= ECHECS_MAX


def _noter_echec(ligne_id):
    with _verrou:
        _echecs[(_ip(), ligne_id)].append(time.monotonic())


def _garder(reponse, csp="frame-ancestors 'none'"):
    reponse.headers["X-Robots-Tag"] = "noindex, nofollow"
    reponse.headers["Referrer-Policy"] = "no-referrer"
    reponse.headers["Cache-Control"] = "no-store"
    reponse.headers["X-Frame-Options"] = "DENY"
    reponse.headers["Content-Security-Policy"] = csp
    return reponse


class ApprovalLink(http.Controller):

    # ------------------------------------------------------------ le jeton
    @staticmethod
    def _ligne(ligne_id, jeton):
        """La ligne du jeton, en sudo, ou None."""
        if not jeton or not 0 < ligne_id <= ID_MAX or _bloquee(ligne_id):
            return None
        ligne = request.env["bf.approval.line"].sudo().browse(
            ligne_id).exists()
        attendu = (ligne.access_token or "") if ligne else ""
        if not attendu or not hmac.compare_digest(
                attendu.encode(), jeton.encode("utf-8", "replace")):
            _noter_echec(ligne_id)
            _logger.info("bf_approval: jeton refusé pour la ligne %s (%s)",
                         ligne_id, _ip())
            return None
        # Une ligne servie par un autre canal (la signature) n'a pas de page
        # ici : son jeton n'est jamais parti, il ne doit rien ouvrir.
        if not ligne.user_id and ligne._canal_externe() != "link":
            return None
        return ligne

    @staticmethod
    def _code_ok(ligne):
        if not ligne._code_exige():
            return True
        return ligne.id in (request.session.get(CLE_SESSION) or [])

    @staticmethod
    def _etape(ligne):
        demande = ligne.request_id
        if demande.state == "cancelled":
            return "cancelled"
        # Le code d'abord, quel que soit l'état : après la réponse ou la
        # clôture, la page montre encore la demande, le document et le motif
        # de l'invité.
        if not ApprovalLink._code_ok(ligne):
            return "code"
        if ligne.decision != "pending":
            return "answered"
        if demande.state != "in_progress":
            return "closed"
        return "answer"

    def _refuser_interne(self, ligne):
        """Un collègue répond dans Odoo : sa session dit qui il est."""
        return request.redirect(
            f"/odoo/bf.approval.request/{ligne.request_id.id}")

    # ------------------------------------------------------------ la page
    def _rendre(self, ligne, jeton, erreur=None, info=None, motif=""):
        lang = ligne._langue_invite()
        request.update_context(lang=lang)
        ligne = ligne.with_context(lang=lang)
        demande = ligne.request_id
        etape = self._etape(ligne)
        env = request.env(context=dict(request.env.context, lang=lang))
        # L'heure de l'invité si son contact la dit, sinon celle du demandeur.
        tz = ligne.partner_id.tz or demande.requester_id.tz \
            or "America/Toronto"
        ouvert = etape in ("answer", "answered", "closed")
        base = f"/approbation/{ligne.id}/{jeton}"

        valeurs = {
            # Une variable et non un nœud texte du gabarit : voir le gabarit.
            "doctype": Markup("<!DOCTYPE html>"),
            "brand": ligne._marque(),
            "etape": etape,
            "erreur": erreur,
            "info": info,
            "base": base,
            "motif": motif or "",
            "html_lang": "en" if lang.startswith("en") else lang[:2],
            "demande": {
                "name": demande.name or "",
                "reference": demande.reference or "",
                "requester": demande.requester_id.name or "",
                "deadline": format_date(env, demande.deadline,
                                        lang_code=lang)
                if demande.deadline else "",
                "res_name": demande.res_name or "",
                "res_model_name": demande.res_model_name or "",
            },
            "personne": {
                "name": ligne.partner_id.name or "",
                "decision": ligne.decision,
                "date": format_datetime(env, ligne.decision_date, tz=tz,
                                        dt_format="d MMMM y, HH:mm",
                                        lang_code=lang)
                if ligne.decision_date else "",
                "comment": ligne.comment or "",
            },
            "masque": self._masquer(ligne.invited_email),
            "document": None,
        }
        if ouvert:
            # Ce que la demande dit et montre, seulement une fois l'identité
            # établie (le code, si la demande l'exige).
            description = demande.description
            valeurs["demande"]["description"] = Markup(description) \
                if description and not is_html_empty(description) else ""
            valeurs["demande"]["required"] = demande.required_count
            valeurs["demande"]["received"] = (demande.required_count
                                              - demande.pending_count)
            if demande.document_file:
                valeurs["document"] = {
                    "name": demande.document_filename or "document",
                    "url": f"{base}/document",
                    "sha256": demande.document_sha256 or "",
                }
        reponse = request.render("bf_approval.approval_link_page", valeurs)
        return _garder(reponse)

    @staticmethod
    def _masquer(courriel):
        courriel = courriel or ""
        if "@" not in courriel:
            return ""
        local, _sep, domaine = courriel.partition("@")
        return f"{local[:1]}***@{domaine}"

    @http.route("/approbation/<int:ligne_id>/<string:jeton>", type="http",
                auth="public", methods=["GET"], sitemap=False)
    def approval_page(self, ligne_id, jeton, **kw):
        ligne = self._ligne(ligne_id, jeton)
        if not ligne:
            raise request.not_found()
        if ligne.user_id:
            return self._refuser_interne(ligne)
        if not ligne.link_opened_on:
            ligne.link_opened_on = fields.Datetime.now()
        return self._rendre(ligne, jeton)

    @http.route("/approbation/<int:ligne_id>/<string:jeton>/repondre",
                type="http", auth="public", methods=["POST"], sitemap=False)
    def approval_answer(self, ligne_id, jeton, decision=None, motif=None,
                        **kw):
        ligne = self._ligne(ligne_id, jeton)
        if not ligne:
            raise request.not_found()
        if ligne.user_id:
            return self._refuser_interne(ligne)
        # Un NUL fait lever psycopg2 (erreur 500) : il n'a rien à faire ici.
        motif = (motif or "").replace("\x00", "").strip()[:MOTIF_MAX]
        if self._etape(ligne) != "answer" \
                or decision not in ("approved", "changes"):
            return self._rendre(ligne, jeton, erreur="not_open")
        if decision == "changes" and not motif:
            return self._rendre(ligne, jeton, erreur="reason_missing")
        try:
            # Un point de sauvegarde : une erreur levée après l'écriture de la
            # réponse ne doit pas la laisser en place sous une page d'échec.
            with request.env.cr.savepoint():
                ligne._repondre(decision, motif or None, par_lien=True,
                                ip=_ip(), agent=_agent())
        except UserError:
            # Une réponse déjà donnée (deux clics, deux onglets) ou une
            # demande close entre-temps : `_repondre` refuse avant d'écrire,
            # et la page dit l'état réel.
            ligne.invalidate_recordset()
            return self._rendre(ligne, jeton, erreur="not_open")
        return request.redirect(f"/approbation/{ligne.id}/{jeton}")

    # ------------------------------------------------------------ le code
    @http.route("/approbation/<int:ligne_id>/<string:jeton>/code/envoyer",
                type="http", auth="public", methods=["POST"], sitemap=False)
    def approval_code_send(self, ligne_id, jeton, **kw):
        ligne = self._ligne(ligne_id, jeton)
        if not ligne:
            raise request.not_found()
        if ligne.user_id:
            return self._refuser_interne(ligne)
        if self._etape(ligne) != "code":
            return request.redirect(f"/approbation/{ligne.id}/{jeton}")
        if ligne._code_envoyer():
            return self._rendre(ligne, jeton, info="code_sent")
        return self._rendre(ligne, jeton, erreur="code_wait")

    @http.route("/approbation/<int:ligne_id>/<string:jeton>/code",
                type="http", auth="public", methods=["POST"], sitemap=False)
    def approval_code_check(self, ligne_id, jeton, code=None, **kw):
        ligne = self._ligne(ligne_id, jeton)
        if not ligne:
            raise request.not_found()
        if ligne.user_id:
            return self._refuser_interne(ligne)
        if self._etape(ligne) != "code":
            return request.redirect(f"/approbation/{ligne.id}/{jeton}")
        if ligne._code_verifier((code or "").replace("\x00", "")):
            # Réassigner la liste : la muter sur place ne marque pas la
            # session comme modifiée, et elle ne serait pas enregistrée.
            deja = list(request.session.get(CLE_SESSION) or [])
            request.session[CLE_SESSION] = deja + [ligne.id]
            return request.redirect(f"/approbation/{ligne.id}/{jeton}")
        return self._rendre(ligne, jeton, erreur="code_wrong")

    # -------------------------------------------------------- le document
    @http.route("/approbation/<int:ligne_id>/<string:jeton>/document",
                type="http", auth="public", methods=["GET"], sitemap=False)
    def approval_document(self, ligne_id, jeton, **kw):
        ligne = self._ligne(ligne_id, jeton)
        if not ligne or ligne.user_id:
            raise request.not_found()
        demande = ligne.request_id
        if self._etape(ligne) not in ("answer", "answered", "closed") \
                or not demande.document_file:
            raise request.not_found()
        flux = request.env["ir.binary"]._get_stream_from(
            demande, "document_file",
            filename=demande.document_filename or "document")
        contenu = flux.read()
        if not demande.document_sha256 or hashlib.sha256(
                contenu).hexdigest() != demande.document_sha256:
            _logger.warning("bf_approval: le document de %s n'a plus son "
                            "empreinte d'envoi", demande.reference)
            raise request.not_found()
        reponse = flux.get_response(as_attachment=True)
        reponse.headers["X-Content-Type-Options"] = "nosniff"
        return _garder(reponse, csp="sandbox; frame-ancestors 'none'")
