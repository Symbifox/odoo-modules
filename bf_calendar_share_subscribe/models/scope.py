# License LGPL-3.0 or later (https://www.gnu.org/licenses/lgpl).
"""Les agendas abonnés qu'un lien de partage montre."""

from odoo import _, api, fields, models
from odoo.exceptions import ValidationError


class BfCalendarSubscription(models.Model):
    _inherit = "bf.calendar.subscription"

    bf_share_default = fields.Boolean(
        string="Shown in calendar links", default=True,
        help="Calendar sharing links that show only ticked calendars show this one "
             "unless you untick it there.")

    @api.model_create_multi
    def create(self, vals_list):
        abonnements = super().create(vals_list)
        Link = self.env["bf.calendar.share.link"]
        for owner in abonnements.filtered("bf_share_default").owner_id:
            Link._bf_agendas_neufs(owner, "subscription_ids", abonnements.filtered(
                lambda a, o=owner: a.owner_id == o and a.bf_share_default))
        return abonnements


class BfCalendarShareLink(models.Model):
    _inherit = "bf.calendar.share.link"

    subscription_ids = fields.Many2many(
        "bf.calendar.subscription", "bf_calendar_share_link_subscription_rel", "link_id",
        "subscription_id", string="Subscribed calendars", domain="[('owner_id', '=', uid)]",
        default=lambda self: self.env["bf.calendar.subscription"].sudo().search(
            [("owner_id", "=", self.env.user.id), ("bf_share_default", "=", True)]))

    @api.constrains("subscription_ids", "owner_id")
    def _check_bf_abonnements(self):
        for link in self.sudo():
            if link.subscription_ids.filtered(lambda a, o=link.owner_id: a.owner_id != o):
                raise ValidationError(_("A link can only show your own calendars."))

    def _bf_sources(self):
        sources = super()._bf_sources()
        sources.append({
            # D'abord : un créneau importé porte aussi l'agenda Odoo par défaut de
            # son propriétaire (bf_dav_server le range à la création).
            "priorite": 10,
            "range": [("bf_subscription_id", "!=", False)],
            "hors": [("bf_subscription_id", "=", False)],
            "montre": [("bf_subscription_id", "in", self.sudo().with_context(
                active_test=False).subscription_ids.ids)],
        })
        return sources
