"""Messagerie vocale de l'usager : son annonce, ses messages.

Toutes les méthodes publiques agissent sur ``self.env.user`` SEUL : aucune ne
prend d'identifiant d'usager. Le panneau du téléphone les appelle par RPC.
"""

import base64
import binascii
import hashlib

from odoo import api, fields, models
from odoo.exceptions import AccessError, UserError

from .voicemail import normalize_greeting_wav

LIST_LIMIT_MAX = 50


class ResUsers(models.Model):
    _inherit = "res.users"

    # ⚠️ groups=manager : un usager n'y touche que par les méthodes plus bas,
    # bornées à lui-même. Sans ce groupe, /web/content/res.users/<id>/...
    # servait l'annonce de n'importe qui à n'importe quel usager interne.
    softphone_greeting = fields.Binary(
        string="Voicemail greeting", attachment=True, copy=False,
        groups="bf_softphone.group_softphone_manager",
        help="Greeting played to callers who reach the voicemail of this "
             "extension. Mono WAV at 8 kHz, 16 bits; the phone panel records "
             "or converts it in this format.")
    # Empreinte du contenu : elle entre dans l'adresse que le PBX met en cache,
    # donc une nouvelle annonce est une nouvelle adresse (aucun cache à purger).
    softphone_greeting_sha = fields.Char(
        copy=False, groups="bf_softphone.group_softphone_manager")

    def _softphone_require(self):
        if not self.env.user.has_group("bf_softphone.group_softphone_user"):
            raise AccessError(self.env._("Phone access not allowed."))
        # Pas d'étranglement ici : ces lectures ne portent que sur l'usager
        # lui-même, et le compteur de la recherche de contacts (dont le refus
        # parle de « recherches ») s'épuiserait à chaque onglet ouvert.

    @api.model
    def softphone_voicemail_state(self):
        """Compteur de la bulle, et ce que le panneau doit savoir de l'annonce."""
        self._softphone_require()
        me = self.env.user.sudo()
        return {
            "unheard": self.env["bf.softphone.voicemail"]._unheard_count(me),
            "has_greeting": bool(me.softphone_greeting_sha),
            "greeting_version": (me.softphone_greeting_sha or "")[:12],
            "has_mailbox": bool(me.sip_extension),
        }

    @api.model
    def softphone_voicemail_list(self, limit=20):
        """Les messages de l'usager, du plus récent au plus ancien."""
        self._softphone_require()
        limit = max(1, min(int(limit or 20), LIST_LIMIT_MAX))
        rows = self.env["bf.softphone.voicemail"].sudo().search(
            [("user_id", "=", self.env.user.id)], limit=limit)
        return [{
            "id": r.id,
            "name": r.partner_id.name or r.caller_name or "",
            "number": r.caller_number or "",
            "partner_id": r.partner_id.id or False,
            "date": fields.Datetime.to_string(r.date),
            "duration": r.duration,
            "heard": r.heard,
            "transcript": r.transcript or "",
            "transcript_state": r.transcript_state or "none",
        } for r in rows]

    @api.model
    def softphone_voicemail_mark_heard(self, voicemail_id):
        self._softphone_require()
        return self._softphone_own_voicemail(voicemail_id).action_mark_heard()

    @api.model
    def softphone_voicemail_discard(self, voicemail_id):
        self._softphone_require()
        return self._softphone_own_voicemail(voicemail_id).action_discard()

    def _softphone_own_voicemail(self, voicemail_id):
        try:
            vid = int(voicemail_id)
        except (TypeError, ValueError):
            raise UserError(self.env._("Unknown voicemail.")) from None
        record = self.env["bf.softphone.voicemail"].sudo().search(
            [("id", "=", vid), ("user_id", "=", self.env.user.id)], limit=1)
        if not record:
            raise UserError(self.env._("Unknown voicemail."))
        # Retour dans l'environnement de l'usager : les gestes revérifient le
        # propriétaire (_check_owner) au lieu de s'en remettre à ce filtre.
        return record.with_user(self.env.user).sudo(False)

    @api.model
    def softphone_set_greeting(self, data_b64):
        """Pose l'annonce de l'usager (WAV en base64, 8 kHz mono 16 bits)."""
        self._softphone_require()
        try:
            raw = base64.b64decode(data_b64 or "", validate=True)
        except (binascii.Error, ValueError):
            raise UserError(self.env._("The greeting must be a WAV file.")) from None
        seconds, raw = normalize_greeting_wav(self.env, raw)
        me = self.env.user.sudo()
        me.write({
            "softphone_greeting": base64.b64encode(raw),
            "softphone_greeting_sha": hashlib.sha256(raw).hexdigest(),
        })
        return {"ok": True, "seconds": round(seconds, 1),
                "greeting_version": me.softphone_greeting_sha[:12]}

    @api.model
    def softphone_clear_greeting(self):
        """Retire l'annonce : le PBX revient à son annonce par défaut."""
        self._softphone_require()
        self.env.user.sudo().write(
            {"softphone_greeting": False, "softphone_greeting_sha": False})
        return {"ok": True}
