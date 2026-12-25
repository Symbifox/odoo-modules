"""« Lu ailleurs » : effacer la notification du téléphone.

Même logique que ``rappel_clear`` (rappels d'agenda) : lire une conversation au bureau,
ou sur un autre téléphone, retire la notification de tous les appareils de la
personne. Le crochet est ``_set_last_seen_message``, par où passent le client
web et Mobile ; il ne pousse que si le « vu » AVANCE réellement.
"""

import logging

from odoo import models

from .discuss_channel import TYPES

_logger = logging.getLogger(__name__)


class DiscussChannelMember(models.Model):
    _inherit = "discuss.channel.member"

    def _set_last_seen_message(self, message, notify=True):
        # Lu en `sudo` : le crochet ne doit jamais faire échouer un « vu »
        # posé par un appelant qui n'a pas le droit de relire le membre.
        avant = self.sudo().seen_message_id.id or 0
        res = super()._set_last_seen_message(message, notify=notify)
        try:
            # Son propre message n'a jamais sonné chez l'auteur : rien à effacer
            # (``message_post`` avance le « vu » de l'auteur à chaque envoi).
            if message.author_id != self.sudo().partner_id:
                plan = self.sudo()._bf_mobile_clear_plan(avant)
                if plan:
                    self.env["bf.discuss.mobile.push"]._enfiler(plan)
        except Exception:  # noqa: BLE001
            _logger.warning("Discussions mobiles : effacement en échec.", exc_info=True)
        return res

    def _bf_mobile_clear_plan(self, avant):
        self.ensure_one()
        canal = self.channel_id
        if canal.channel_type not in TYPES or canal.parent_channel_id or not canal.active:
            return []
        if (self.seen_message_id.id or 0) <= avant:
            return []
        usager = self.partner_id.user_ids.filtered(lambda u: not u.share and u.active)[:1]
        if not usager:
            return []
        if canal.channel_type == "channel":
            if not canal._bf_mobile_ouvert_a(usager):
                return []
            # Un canal que le bureau garde ouvert est marqué lu à CHAQUE message
            # reçu : n'effacer que ce qui a pu sonner. En sourdine, rien ; en
            # « mentions », seulement si une mention est dans ce qui vient d'être lu.
            # (Tête-à-tête et groupe : toujours, comme depuis 1.0, pour retirer
            # aussi un avis reçu avant une mise en sourdine.) La sourdine de tout
            # Discuss ne compte pas : ce qui a sonné avant elle doit s'effacer.
            niveau = canal._bf_mobile_niveau(self, usager, sourdine_generale=False)
            if niveau == "none":
                return []
            if niveau == "mentions" and not self.env["mail.message"].sudo().search_count([
                    ("model", "=", "discuss.channel"),
                    ("res_id", "=", canal.id),
                    ("id", ">", avant),
                    ("id", "<=", self.seen_message_id.id),
                    ("partner_ids", "in", self.partner_id.ids),
            ], limit=1):
                return []
        return [(usager.id, {
            "type": "discuss_clear",
            "channel_id": self.channel_id.id,
            "channel_type": self.channel_id.channel_type,
            "message_id": self.seen_message_id.id,
        })]
