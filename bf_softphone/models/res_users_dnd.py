"""Ne pas déranger au téléphone.

Le PBX demande à Odoo, à CHAQUE appel entrant d'un poste, ce qu'il doit faire :
``voicemail`` (rien ne sonne, l'appel part à la messagerie), ``silent`` (ça
sonne sans bruit dans le navigateur, sans réveil de l'app) ou ``ring``. La
réponse dépend de deux réglages de la personne, un pour les appels externes,
un pour les collègues, et ne joue QUE si son mode « ne pas déranger » est armé.

Ce module ne sait pas si le mode est armé : ``_softphone_dnd_active`` rend
faux. Le pont ``bf_softphone_dnd`` le branche sur ``bf.dnd`` de
``bf_email_management`` (interrupteur manuel, rencontres, heures calmes), pour
que le téléphone obéisse au même mode que les courriels et les rappels.

⚠️ Tout échec rend ``ring`` : un Odoo muet ne doit jamais faire perdre d'appel.
"""

from odoo import _, api, fields, models
from odoo.exceptions import AccessError, UserError

DND_ACTIONS = [
    ("voicemail", "Send to voicemail"),
    ("silent", "Ring silently"),
    ("ring", "Ring normally"),
]
ORIGINES = ("external", "internal")


class ResUsers(models.Model):
    _inherit = "res.users"

    softphone_dnd_external = fields.Selection(
        DND_ACTIONS, string="Do not disturb: outside calls",
        default="voicemail", required=True,
        help="What an outside call does while your do-not-disturb mode is on.")
    softphone_dnd_internal = fields.Selection(
        DND_ACTIONS, string="Do not disturb: colleague calls",
        default="silent", required=True,
        help="What a call from a colleague does while your do-not-disturb mode is on.")

    # ------------------------------------------------------------------
    # Points d'accroche du pont
    # ------------------------------------------------------------------
    def _softphone_dnd_available(self):
        """Le mode existe-t-il chez ce locataire ? Faux sans le pont."""
        return False

    def _softphone_dnd_active(self):
        """Le mode de cette personne est-il armé en ce moment ? Faux sans le pont."""
        return False

    # ------------------------------------------------------------------
    # Ce que le PBX applique
    # ------------------------------------------------------------------
    def _softphone_dnd_action(self, origin):
        self.ensure_one()
        if origin not in ORIGINES or not self._softphone_dnd_active():
            return "ring"
        champ = "softphone_dnd_internal" if origin == "internal" else "softphone_dnd_external"
        return self.sudo()[champ] or "ring"

    # ------------------------------------------------------------------
    # Le panneau
    # ------------------------------------------------------------------
    def _softphone_dnd_require(self):
        if not self.env.user.has_group("bf_softphone.group_softphone_user"):
            raise AccessError(_("The phone is not enabled for your account."))

    @api.model
    def softphone_dnd_state(self):
        """Réglages et état du mode pour la personne connectée, sans argument :
        une méthode publique ne doit lire que ``self.env.user``."""
        self._softphone_dnd_require()
        me = self.env.user.sudo()
        disponible = bool(me._softphone_dnd_available())
        return {
            "available": disponible,
            "active": bool(disponible and me._softphone_dnd_active()),
            "external": me.softphone_dnd_external,
            "internal": me.softphone_dnd_internal,
        }

    @api.model
    def softphone_dnd_set(self, origin, action):
        self._softphone_dnd_require()
        if origin not in ORIGINES or action not in dict(DND_ACTIONS):
            raise UserError(_("Unknown do-not-disturb setting."))
        champ = "softphone_dnd_internal" if origin == "internal" else "softphone_dnd_external"
        self.env.user.sudo().write({champ: action})
        return self.softphone_dnd_state()
