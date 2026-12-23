"""Le retour du fournisseur après consentement.

Trois gardes, et aucune n'est décorative :

1. ``auth="user"`` : le point d'entrée n'existe pas pour un anonyme.
2. Le compte est lu dans l'environnement de la personne connectée, donc la
   règle d'enregistrement du propriétaire s'applique : on ne peut pas poser
   un jeton sur la fiche de quelqu'un d'autre, même en connaissant son id.
3. L'état est signé (HMAC de l'instance). Sans lui, un `code` fabriqué
   ailleurs pourrait être présenté ici.

⚠️ La rédaction du message d'erreur compte : un consentement refusé est le
cas NORMAL (la personne a cliqué « Annuler », ou son administrateur bloque le
consentement usager, ce qui est courant en entreprise). Il ne doit pas
ressembler à une panne.
"""

import json
import logging

from odoo import _, http
from odoo.http import request

from ..models.bf_email_autoconfig import FOURNISSEURS

_logger = logging.getLogger(__name__)


class BfEmailOauthController(http.Controller):

    @http.route("/bf_email/oauth/retour", type="http", auth="user",
                methods=["GET"], csrf=False, save_session=False)
    def retour(self, **parametres):
        etat_brut = parametres.get("state") or ""
        try:
            compte_id = int(json.loads(etat_brut).get("compte") or 0)
        except (ValueError, TypeError, AttributeError):
            compte_id = 0
        if not compte_id:
            return self._page(_("Incomplete link"), _(
                "This return carries no recognizable request. Start again "
                "from the wizard."))

        Compte = request.env["bf.email.account"]
        compte = Compte.browse(compte_id).exists()
        # La lecture passe par la règle d'enregistrement : un compte qui n'est
        # pas le sien se comporte comme un compte qui n'existe pas.
        if not compte or not compte.has_access("write"):
            return self._page(_("Account not found"), _(
                "This account does not exist, or it does not belong to you."))

        if not request.env["bf.email.oauth"]._verifier_etat(etat_brut, compte):
            return self._page(_("Unrecognized request"), _(
                "The request signature does not match. For safety, "
                "nothing was saved. Run \"Link the account\" again."))

        if parametres.get("error"):
            detail = parametres.get("error_description") or parametres["error"]
            return self._page(_("Consent not granted"), _(
                "The provider did not grant access: %(d)s\n\nIf your "
                "organization blocks the authorization of third-party "
                "applications, your IT team must grant it once and for "
                "all.", d=detail))

        code = parametres.get("code")
        if not code:
            return self._page(_("Empty response"), _("The provider returned "
                                                  "nothing."))

        try:
            jetons = request.env["bf.email.oauth"].echanger_le_code(
                compte.oauth_provider, code)
        except Exception as exc:
            _logger.warning("OAuth %s : échange refusé (%s)", compte.id, exc)
            return self._page(_("Exchange refused"), str(exc))

        if not jetons.get("refresh_token"):
            # Sans jeton de rafraîchissement, la connexion mourrait à la
            # première expiration, une heure plus tard, sans rien dire.
            return self._page(_("Incomplete authorization"), _(
                "The provider did not return a refresh token. The "
                "connection would have expired within an hour. Start "
                "again and accept offline access."))

        compte.sudo().write({
            "auth_mode": "xoauth2",
            "password": False,
            "oauth_refresh_token": jetons["refresh_token"],
            "oauth_access_token": jetons["access_token"],
            "oauth_expiration": jetons["expiration"],
        })

        # ⚠️ Le contrôle qui tranche est la session IMAP, pas le jeton reçu.
        # Un jeton valide dont la portée ne couvre pas IMAP se lit comme un
        # succès ici et échoue au premier cron.
        try:
            conn = compte._ouvrir_imap(timeout=20)
            conn.logout()
        except Exception as exc:
            compte.sudo().write({"state": "error", "last_error": str(exc)})
            return self._page(_("Token received, mailbox unreachable"), _(
                "Consent was granted, but the mailbox still refuses the "
                "session: %(e)s\n\nThis is usually a missing scope on the "
                "app registration (IMAP.AccessAsUser.All at Microsoft).", e=exc))

        compte.sudo().write({"state": "connected", "last_error": False})
        compte._semer_le_filigrane()
        request.env["bf.email.identity"]._sync_from_accounts(
            users=request.env.user)
        fiche = FOURNISSEURS.get(compte.oauth_provider or "") or {}
        if fiche.get("smtp"):
            hote, port, securite = fiche["smtp"]
            request.env["ir.mail_server"]._bf_assurer_pour_compte(
                compte, hote, port, securite)

        return request.redirect(
            "/odoo/action-bf_email_management.bf_email_account_action/%s" % compte.id)

    @staticmethod
    def _page(titre, message):
        return request.render("bf_email_management.oauth_retour", {
            "titre": titre, "message": message,
        })
