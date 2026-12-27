from markupsafe import escape

from odoo import _, http
from odoo.exceptions import AccessError
from odoo.http import request

from odoo.addons.bf_securetransfer.controllers.main import _client_ip, _user_agent

# Clé de session de bf_impersonate, lue sans en dépendre.
SESSION_INCARNATION = "bf_impersonate"


class SecureTransferEmailController(http.Controller):

    @http.route("/securetransfer/courriel/<int:email_id>", type="http",
                auth="user", methods=["GET"], sitemap=False)
    def st_open_from_mailbox(self, email_id, **kw):
        """Fiche courriel → vrai lien du transfert, après revérification.

        Le rendu n'a fait que proposer le lien : tout se redécide ici, sous les
        droits de la requête. Toute réponse négative est le même 404, pour ne
        pas dire si une fiche ou un transfert existe.
        """
        # Sous incarnation, la requête est jouée à blanc : l'entrée du journal
        # serait annulée et la redirection, qui porte le jeton, partirait quand
        # même. En écriture, le journal nommerait la personne incarnée.
        if request.session.get(SESSION_INCARNATION):
            return request.not_found()
        fiche = request.env["bf.email"].browse(email_id).exists()
        if not fiche:
            return request.not_found()
        try:
            fiche.check_access("read")
        except AccessError:
            return request.not_found()
        transfer = fiche._bf_st_transfert_ouvrable()
        if not transfer:
            return request.not_found()
        # Un GET qui journalise : une navigation venue d'un autre site
        # fabriquerait une « ouverture » que personne n'a faite. Le clic depuis
        # la boîte est `same-origin`, depuis le téléphone ou une adresse tapée
        # `none` ; un navigateur sans l'en-tête passe, faute de mieux. Le retour
        # d'une connexion par SSO arrive lui aussi d'un autre site : il reçoit
        # une page à un bouton, dont le clic, lui, sera `same-origin`.
        site = request.httprequest.headers.get("Sec-Fetch-Site")
        if site and site not in ("same-origin", "none"):
            return self._st_page_confirmer(fiche)
        user = request.env.user
        # Seul un destinataire passe `_bf_st_transfert_ouvrable`.
        note = _("Ouvert par le destinataire (pas un gestionnaire) depuis sa "
                 "boîte courriel, fiche courriel n° %s.", fiche.id)
        transfer._log("link_revealed", ip=_client_ip(), ua=_user_agent(),
                      actor=user.login, note=note)
        # `local=False` : le lien vit sur le domaine de la marque, qui n'est
        # pas toujours celui du backend.
        return request.redirect(transfer._share_url(), code=303, local=False)

    def _st_page_confirmer(self, fiche):
        """Page à un bouton, sans rien journaliser ni révéler."""
        titre = escape(_("Ouvrir le transfert"))
        texte = escape(_("Pour ouvrir ce transfert sécurisé, confirmez en "
                         "cliquant ci-dessous."))
        html = (
            '<!DOCTYPE html><html><head><meta charset="utf-8">'
            '<meta name="viewport" content="width=device-width, initial-scale=1">'
            "<title>%s</title></head>"
            '<body style="font-family:sans-serif;max-width:32rem;margin:4rem auto;padding:0 1rem">'
            "<p>%s</p>"
            '<p><a href="/securetransfer/courriel/%d" rel="noreferrer">%s</a></p>'
            "</body></html>"
        ) % (titre, texte, fiche.id, titre)
        return request.make_response(html, headers=[
            ("Content-Type", "text/html; charset=utf-8"),
            ("Cache-Control", "no-store"),
            ("X-Frame-Options", "DENY"),
            ("Content-Security-Policy", "default-src 'none'; frame-ancestors 'none'"),
        ])
