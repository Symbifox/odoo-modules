"""Sourdine des canaux de flux.

Seuls les membres qui ENTRENT y sont mis : aucun rattrapage des membres en place. Sur une
base réelle, la plupart des canaux de flux étaient déjà en sourdine par choix, et
les autres laissés ouverts exprès : une montée qui les aurait fermés aurait écrasé
un choix qu'elle ne sait pas lire."""
from datetime import datetime

from odoo import models


class DiscussChannelMember(models.Model):
    _inherit = "discuss.channel.member"

    def _flux_sourdine(self):
        """« Jusqu'à ce que je la retire » : la valeur que Discuss pose lui-même
        (contrôleur des réglages, minutes == -1)."""
        membres = self.sudo().filtered("partner_id")
        if membres:
            membres.mute_until_dt = datetime.max  # noqa: DTZ901 — Odoo garde des dates naïves en UTC, comme le cœur pour « sourdine indéfinie »
            membres._notify_mute()
