"""Les deux types de poussée des discussions, annoncés à l'app.

``bf.email.unifiedpush._webpush_types`` dit à Mobile quels types lui arrivent
chiffrés ; un type absent de la liste serait rejeté par l'app s'il arrivait en
clair, et accepté en clair s'il n'y est pas. Même geste que ``bf_softphone``
pour ``call``.
"""

from odoo import api, models


class BfEmailUnifiedPush(models.AbstractModel):
    _inherit = "bf.email.unifiedpush"

    @api.model
    def _webpush_types(self):
        return super()._webpush_types() + ["discuss", "discuss_clear"]
