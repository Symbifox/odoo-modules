from odoo import fields, models

from .selection import REWRITE_SELECTION


class ProjectProject(models.Model):
    _inherit = "project.project"

    bf_link_rewrite = fields.Selection(
        REWRITE_SELECTION, string="Links in outgoing emails", default="default", required=True,
        help="Whether links in emails sent from this project and its tasks are replaced by "
             "tracked short links (/r/...), whose destination can be changed after sending. "
             "Default follows the general setting. A choice made on a message or a "
             "recipient takes precedence.")
