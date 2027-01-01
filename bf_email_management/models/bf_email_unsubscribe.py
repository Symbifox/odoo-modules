"""Le désabonnement en un clic, là où le courriel est ouvert.

Gmail a sorti « Manage subscriptions » en juillet 2025 : tous les expéditeurs
d'infolettres, classés par fréquence, avec un désabonnement en un clic. Chez
nous la matière était déjà là, dans les en-têtes : mesuré sur une base réelle le
2026-09-13, **1 234 courriels reçus portent `List-Unsubscribe`, dont 1 197
portent aussi `List-Unsubscribe-Post`**, c'est-à-dire le clic unique de la
RFC 8058.

⚠️ Et ça ne réglera PAS l'encombrement de la boîte. Les lignes marquées en
masse en sont déjà toutes sorties par les règles ; ce qui reste est du courrier
transactionnel de machine, qui ne porte aucun de ces en-têtes et ne se
désabonne pas. Ce bouton nettoie l'archive et les infolettres, pas la boîte.

⚠️ Le POST de la RFC 8058 sort de notre serveur vers une URL écrite par
l'expéditeur : c'est un puits à SSRF aveugle si on ne le garde pas. On réutilise
`safe_push_endpoint`, la garde déjà écrite pour les points de poussée, plutôt
que d'en écrire une deuxième qui finirait par dire autre chose.
"""
import logging
import re

import requests

from odoo import _, api, fields, models
from odoo.exceptions import UserError

from .push_transport import safe_push_endpoint

_logger = logging.getLogger(__name__)

# `List-Unsubscribe: <https://…>, <mailto:…>` — la RFC 2369 veut les chevrons.
_LIEN = re.compile(r"<([^>]+)>")
TIMEOUT = 10


class BfEmailUnsubscribe(models.Model):
    _inherit = "bf.email"

    unsubscribe_url = fields.Char(
        string="Unsubscribe link",
        compute="_compute_unsubscribe",
        store=True,
        help="The first https link of the `List-Unsubscribe`, if there is one.",
    )
    unsubscribe_mailto = fields.Char(
        string="Unsubscribe address",
        compute="_compute_unsubscribe",
        store=True,
    )
    unsubscribe_one_click = fields.Boolean(
        string="One-click unsubscribe",
        compute="_compute_unsubscribe",
        store=True,
        help="The sender announces `List-Unsubscribe-Post` (RFC 8058): a "
             "POST is enough, without opening a page or confirming.",
    )

    @api.depends("raw_headers")
    def _compute_unsubscribe(self):
        for rec in self:
            entete = rec._header_value("List-Unsubscribe")
            post = rec._header_value("List-Unsubscribe-Post")
            url = mailto = False
            for lien in _LIEN.findall(entete or ""):
                lien = lien.strip()
                if lien.lower().startswith("mailto:") and not mailto:
                    mailto = lien
                elif lien.lower().startswith("https://") and not url:
                    url = lien
            rec.unsubscribe_url = url or False
            rec.unsubscribe_mailto = mailto or False
            rec.unsubscribe_one_click = bool(
                url and "one-click" in (post or "").lower())

    def _header_value(self, name):
        """La valeur d'un en-tête dans `raw_headers`, lignes repliées comprises.

        ⚠️ Un en-tête peut se poursuivre sur la ligne suivante, qui commence
        alors par une espace ou une tabulation, et `List-Unsubscribe` en
        contient souvent deux. Lire ligne par ligne sans recoller rendrait un
        lien coupé en deux, donc inutilisable.
        """
        self.ensure_one()
        blob = self.raw_headers or ""
        if not blob:
            return ""
        voulu = name.strip().lower().rstrip(":")
        trouve = []
        courant = None
        for ligne in blob.splitlines():
            if ligne[:1] in (" ", "\t"):
                if courant is not None:
                    courant.append(ligne.strip())
                continue
            if courant is not None:
                trouve.append(" ".join(courant))
                courant = None
            if ":" in ligne and ligne.split(":", 1)[0].strip().lower() == voulu:
                courant = [ligne.split(":", 1)[1].strip()]
        if courant is not None:
            trouve.append(" ".join(courant))
        return " ".join(trouve)

    def action_unsubscribe(self):
        """Se désabonne de cet expéditeur, par le chemin le plus court.

        Trois chemins, dans l'ordre : le POST de la RFC 8058 quand
        l'expéditeur l'annonce, un courriel vide à l'adresse de désabonnement,
        ou l'ouverture de la page. Les deux premiers ne demandent rien au
        lecteur ; le troisième lui rend la main.

        Seule la personne qui tient la ligne
        se désabonne. L'administrateur courriel lit toutes les lignes ; le
        désabonnement d'une ligne confiée part de l'adresse du titulaire, et
        sans ce contrôle il aurait fait partir un courriel, ou un POST, au nom
        de n'importe qui.
        """
        self.ensure_one()
        self.check_access("write")
        if self.unsubscribe_one_click and self.unsubscribe_url:
            return self._unsubscribe_one_click()
        if self.unsubscribe_mailto:
            return self._unsubscribe_by_mail()
        if self.unsubscribe_url:
            return {"type": "ir.actions.act_url",
                    "url": self.unsubscribe_url, "target": "new"}
        raise UserError(_(
            "This email carries no unsubscribe link. A rule on the sender "
            "will take it out of the inbox, which is often the only thing "
            "possible with machine-generated mail."))

    def _unsubscribe_one_click(self):
        if not safe_push_endpoint(self.unsubscribe_url):
            raise UserError(_(
                "The unsubscribe link does not point to a public address. "
                "Nothing was sent: a server that posts to an internal "
                "address is an open door, not a service."))
        try:
            reponse = requests.post(
                self.unsubscribe_url,
                data={"List-Unsubscribe": "One-Click"},
                headers={"Content-Type": "application/x-www-form-urlencoded"},
                timeout=TIMEOUT,
            )
        except requests.RequestException as err:
            raise UserError(_(
                "The sender's server did not respond: %s", err)) from err
        if reponse.status_code >= 400:
            raise UserError(_(
                "The sender refused the unsubscribe (code %s). The link "
                "can still be opened by hand.", reponse.status_code))
        _logger.info("bf.email #%s : désabonnement en un clic accepté (%s)",
                     self.id, reponse.status_code)
        return self._unsubscribe_done(_(
            "Unsubscribe sent. The sender may take a few days to apply it."))

    def _unsubscribe_by_mail(self):
        adresse = (self.unsubscribe_mailto or "")[len("mailto:"):]
        adresse = adresse.split("?", 1)[0].strip()
        if not adresse:
            raise UserError(_("The unsubscribe address is unreadable."))
        # Une ligne confiée (« Confier à ») garde le compte du titulaire, que
        # le collègue ne lit pas. Le courriel était adressé au titulaire :
        # c'est SON adresse qui se retire de la liste. Lu en
        # superutilisateur, le login seul.
        expediteur = (
            self.account_id.sudo().login
            or self.env.user.email
            or self.env.user.partner_id.email
        )
        self.env["mail.mail"].sudo().create({
            "subject": "unsubscribe",
            "body_html": "<p>unsubscribe</p>",
            "email_from": expediteur,
            "email_to": adresse,
            "auto_delete": True,
        }).send()
        return self._unsubscribe_done(_(
            "Unsubscribe request sent to %s.", adresse))

    def _unsubscribe_done(self, message):
        """Sort la ligne de la boîte : on ne se désabonne pas pour la relire."""
        self.action_archive()
        return {
            "type": "ir.actions.client",
            "tag": "display_notification",
            "params": {
                "title": _("Unsubscribing"),
                "message": message,
                "type": "success",
                "sticky": False,
            },
        }
