# License LGPL-3.0 or later (https://www.gnu.org/licenses/lgpl).
"""Les agendas d'Odoo qu'un lien de partage montre."""

from odoo import _, api, fields, models
from odoo.exceptions import ValidationError
from odoo.osv import expression


class BfDavCalendar(models.Model):
    _inherit = "bf.dav.calendar"

    bf_share_default = fields.Boolean(
        string="Shown in calendar links", default=True,
        help="Calendar sharing links that show only ticked calendars show this one "
             "unless you untick it there. Untick for calendars that do not make you "
             "busy, such as birthdays.")

    @api.model_create_multi
    def create(self, vals_list):
        agendas = super().create(vals_list)
        Link = self.env["bf.calendar.share.link"]
        for owner in agendas.filtered("bf_share_default").owner_id:
            Link._bf_agendas_neufs(owner, "dav_calendar_ids",
                                   agendas.filtered(lambda a, o=owner: a.owner_id == o and a.bf_share_default))
        return agendas


class BfCalendarShareLink(models.Model):
    _inherit = "bf.calendar.share.link"

    dav_calendar_ids = fields.Many2many(
        "bf.dav.calendar", "bf_calendar_share_link_dav_calendar_rel", "link_id", "calendar_id",
        string="Odoo calendars", domain="[('owner_id', '=', uid)]",
        default=lambda self: self._bf_agendas_odoo_par_defaut())

    @api.model
    def _bf_agendas_odoo_par_defaut(self, owner=None):
        owner = owner or self.env.user
        return self.env["bf.dav.calendar"].sudo().search(
            [("owner_id", "=", owner.id), ("bf_share_default", "=", True)])

    @api.constrains("dav_calendar_ids", "owner_id")
    def _check_bf_agendas_odoo(self):
        # Le domaine de la vue ne garde rien par RPC : un agenda d'autrui coché
        # sur son lien ne montre rien de plus (le choix ne juge que SES
        # rencontres), mais il n'a rien à y faire.
        for link in self.sudo():
            if link.dav_calendar_ids.filtered(lambda a, o=link.owner_id: a.owner_id != o):
                raise ValidationError(_("A link can only show your own calendars."))

    def _bf_sources(self):
        sources = super()._bf_sources()
        agendas = self.sudo().with_context(active_test=False).dav_calendar_ids
        montre = [("bf_dav_calendar_id", "in", agendas.ids)]
        # Sans agenda, un événement vit dans l'agenda par défaut de son
        # organisateur (bf_dav_server, _bf_dav_home_for). Celui dont il est devenu
        # l'organisateur, resté dans l'agenda d'un collègue, aussi : bf_dav_server
        # le range là.
        if agendas.filtered(lambda a: a.is_default and a.owner_id == self.owner_id):
            # Par identifiants, archivés compris : un chemin « owner_id != » passait par
            # une sous-requête qui écarte les agendas archivés, et la rencontre reprise
            # d'un collègue parti disparaissait.
            siens = self.env["bf.dav.calendar"].sudo().with_context(active_test=False).search(
                [("owner_id", "=", self.owner_id.id)])
            montre = expression.OR([montre, [("bf_dav_calendar_id", "=", False)],
                                    [("bf_dav_calendar_id", "not in", siens.ids)]])
        sources.append({
            "priorite": 20,
            # Tout événement a un agenda Odoo (le sien, ou celui par défaut) : la
            # famille range tout ce qu'un abonnement ou un Nextcloud actif n'a pas rangé.
            "range": expression.TRUE_DOMAIN,
            "hors": expression.FALSE_DOMAIN,
            "montre": montre,
        })
        return sources
