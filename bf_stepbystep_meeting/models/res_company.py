# -*- coding: utf-8 -*-
"""L'interrupteur du temps de parole dans Progression, par société.

Coché par défaut : le tableau de bord ne se lit qu'à l'interne. Le PDF et le courriel
du compte rendu ont leur propre interrupteur, dans bf_meeting.
"""

from odoo import fields, models


class ResCompany(models.Model):
    _inherit = "res.company"

    progression_speaking_time = fields.Boolean(
        string="Progress: speaking time of the meetings",
        default=True,
        help="In the detail of a mandate, the share of speaking time of the team, of "
             "the client and of the unidentified voices, meeting after meeting.")


class ResConfigSettings(models.TransientModel):
    _inherit = "res.config.settings"

    progression_speaking_time = fields.Boolean(
        related="company_id.progression_speaking_time", readonly=False)
