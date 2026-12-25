from odoo import Command, fields, models


class DiscussChannelMember(models.Model):
    _inherit = "discuss.channel.member"

    bf_equipe_geree = fields.Boolean(
        "Kept by the team", readonly=True, copy=False,
        help="Added by Symbifox because this person belongs to the team; removed when "
             "they leave it. A member added by hand is never removed by Symbifox.",
    )

    def unlink(self):
        if not self.env.context.get("bf_equipe_sync"):
            # Quitter un canal d'équipe, ou en être retiré par quelqu'un, est un choix
            # qu'on garde : la synchronisation ne réinscrit pas la personne tant
            # qu'elle reste dans l'équipe.
            # Tout membre partenaire, géré ou non : une personne invitée à la main puis
            # entrée dans l'équipe, qui s'en va, ne doit pas être réinscrite.
            for membre in self.sudo().filtered(
                lambda m: m.partner_id and m.channel_id.bf_equipe_source
            ):
                membre.channel_id.bf_equipe_retrait_partner_ids = [Command.link(membre.partner_id.id)]
        return super().unlink()
