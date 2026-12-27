import re

from markupsafe import Markup

from odoo import models
from odoo.http import request
from odoo.tools import email_normalize

from odoo.addons.bf_securetransfer.models.secure_transfer import SHARE_TOKEN_MASK

# Le lien masqué, avec ou sans hôte : `href` absolu ou texte en clair.
LIEN_MASQUE_RE = re.compile(
    r"(?:https?://[^\s\"'<>/]+)?/s/%s(?![\w-])" % re.escape(SHARE_TOKEN_MASK))

ROUTE = "/securetransfer/courriel/%d"


class BfEmail(models.Model):
    _inherit = "bf.email"

    def _bf_st_transfert_ouvrable(self):
        """Le transfert que l'usager courant peut ouvrir depuis cette fiche, ou
        un recordset vide.

        Une seule décision pour le rendu et pour la route : écrite deux fois,
        elle finirait par diverger. Tout se lit en superutilisateur, mais
        jamais AU NOM du superutilisateur : c'est `env.user` qui doit avoir
        reçu le lien.
        """
        self.ensure_one()
        Transfer = self.env["secure.transfer"].sudo().browse()
        user = self.env.user
        if user.share or self.sudo().user_id != user:
            return Transfer
        # L'ancre est le message, pas `res_model`/`res_id` de la fiche : le
        # propriétaire réécrit ces deux-là, et `mail_message_id` ne se rattache
        # qu'à un message qu'il peut lire (`_bf_garde_message_source`).
        message = self.sudo().mail_message_id
        if not message or message.model != "secure.transfer" or not message.res_id:
            return Transfer
        transfer = Transfer.browse(message.res_id).exists()
        # Suspendu, expiré, épuisé : la page publique dirait « indisponible »,
        # et le journal n'a pas à inscrire une révélation qui n'ouvre rien.
        if not transfer or not transfer._is_available()[0]:
            return Transfer
        login = email_normalize(user.login or "")
        if not login:
            return Transfer
        # Jamais `create_uid` : un transfert créé en sudo au nom d'un tiers
        # (demande de documents) porte l'uid de qui l'a lancé, pas de qui a
        # reçu le lien. Jamais l'expéditeur non plus : il ne garde
        # aucune copie complète du lien du destinataire, et sa fiche de
        # l'accusé ne doit pas lui en rouvrir une.
        if login in {email_normalize(e) for e in transfer._recipient_list()}:
            return transfer
        return Transfer

    def _reading_body(self, load_images=False):
        body, blocked, info = super()._reading_body(load_images=load_images)
        if body and SHARE_TOKEN_MASK in body and self._bf_st_transfert_ouvrable():
            url = self._bf_st_base_url() + ROUTE % self.id
            rewritten = LIEN_MASQUE_RE.sub(lambda _m: url, str(body))
            body = Markup(rewritten) if isinstance(body, Markup) else rewritten
        return body, blocked, info

    def _bf_st_base_url(self):
        """L'hôte où le lecteur est connecté, sinon l'adresse de l'instance.

        Le témoin de session est lié à l'hôte : un lien vers un autre nom du
        même serveur (avec ou sans `www`) ramènerait à l'écran de connexion.
        """
        try:
            if request and request.httprequest:
                return request.httprequest.host_url.rstrip("/")
        except RuntimeError:
            pass
        return self.get_base_url()
