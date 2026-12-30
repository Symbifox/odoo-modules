# License LGPL-3.0 or later (https://www.gnu.org/licenses/lgpl).
"""Les agendas Nextcloud (et Google) qu'un lien de partage montre.

Une famille d'agendas parmi
d'autres dans le choix commun de bf_calendar_share.
"""

from odoo import api, fields, models


class NextcloudCalendarSyncConfig(models.Model):
    _inherit = "nextcloud.calendar.sync.config"

    bf_share_default = fields.Boolean(
        string="Shown by default in calendar links",
        help="New calendar sharing links show this calendar unless you untick it.")

    @api.model_create_multi
    def create(self, vals_list):
        configs = super().create(vals_list)
        for config in configs.filtered("bf_share_default"):
            owner = config.calendar_owner_id if "calendar_owner_id" in config._fields else False
            if owner:
                self.env["bf.calendar.share.link"]._bf_agendas_neufs(owner, "nc_config_ids", config)
        return configs


class BfCalendarShareLink(models.Model):
    _inherit = "bf.calendar.share.link"

    nc_config_ids = fields.Many2many(
        "nextcloud.calendar.sync.config", string="Nextcloud or Google calendars",
        # Ses agendas, pas ceux des collègues (second tour, m-4).
        domain="['|', ('calendar_owner_id', '=', False), ('calendar_owner_id', '=', uid)]",
        default=lambda self: self._bf_agendas_par_defaut())

    @api.model
    def _bf_agendas_par_defaut(self):
        # Ceux de la personne qui crée le lien, pas ceux de ses collègues.
        Config = self.env["nextcloud.calendar.sync.config"].sudo()
        cochees = Config.search([("bf_share_default", "=", True)])
        if "calendar_owner_id" in Config._fields:
            cochees = cochees.filtered(
                lambda c: not c.calendar_owner_id or c.calendar_owner_id == self.env.user)
        return cochees

    def _bf_sources(self):
        sources = super()._bf_sources()
        # Seulement les configs ACTIVES : une config archivée ne range plus rien.
        # Les événements d'une config archivée gardent leur ancienne config ; ce
        # sont alors les agendas d'Odoo qui les jugent.
        actives = self.env["nextcloud.calendar.sync.config"].sudo().search([]).ids
        sources.append({
            "priorite": 15,
            "range": [("x_nc_calendar_id", "in", actives)],
            "hors": ["|", ("x_nc_calendar_id", "=", False), ("x_nc_calendar_id", "not in", actives)],
            "montre": [("x_nc_calendar_id", "in", list(set(actives) & set(self.sudo().nc_config_ids.ids)))],
        })
        return sources
