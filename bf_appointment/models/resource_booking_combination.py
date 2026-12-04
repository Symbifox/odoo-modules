"""K-of-N support for resource.booking.combination.

Adds a `min_required` field. When > 0 and < len(resource_ids), the combination
is considered available at any slot where AT LEAST that many resources are free
(instead of the core's ALL-of-N behavior).
"""

import logging
import operator
from functools import reduce
from itertools import combinations as _icombs

from odoo import _, api, fields, models

from odoo.addons.resource.models.utils import Intervals

_logger = logging.getLogger(__name__)


class ResourceBookingCombination(models.Model):
    _inherit = "resource.booking.combination"

    min_required = fields.Integer(
        string="Minimum Required Resources",
        default=0,
        help="0 (the default) means every resource of the combination is required. "
             "A value K lower than the number of resources makes the combination "
             "available wherever any K of its resources are free at the same time.",
    )

    @api.constrains("min_required", "resource_ids")
    def _check_min_required(self):
        for rec in self:
            n = len(rec.resource_ids)
            if rec.min_required < 0:
                raise models.ValidationError(_("min_required cannot be negative."))
            if rec.min_required > n:
                raise models.ValidationError(
                    _("min_required (%(k)s) cannot exceed number of resources (%(n)s).",
                      k=rec.min_required, n=n)
                )

    def _bf_k_of_n(self):
        """True when only some of the resources are needed (0 < K < N)."""
        self.ensure_one()
        return 0 < self.min_required < len(self.resource_ids)

    def _get_intervals(self, start_dt, end_dt):
        """Free time of the combinations, honoring `min_required`.

        A combination that needs all of its resources keeps the core's answer.
        One that needs only K of them is free wherever the free times of some K
        resources overlap: the union, over every group of K resources, of what
        those K share. The result is the union over the combinations of `self`.
        """
        combinaisons = self.with_context(exclude_public_holidays=True)
        partielles = combinaisons.filtered(lambda c: c._bf_k_of_n())
        fenetre = Intervals([(start_dt, end_dt, self)])

        def temps_libre(combinaison, ressource):
            horaire = combinaison.forced_calendar_id or ressource.calendar_id
            if not horaire:
                return Intervals([])
            heures = horaire._work_intervals_batch(start_dt, end_dt, ressource)
            return fenetre & heures[ressource.id]

        def libre_k_parmi_n(combinaison):
            libres = {
                ressource.id: temps_libre(combinaison, ressource)
                for ressource in combinaison.resource_ids
            }
            groupes = _icombs(libres.values(), combinaison.min_required)
            return reduce(
                operator.or_,
                (reduce(operator.and_, groupe) for groupe in groupes),
                Intervals([]),
            )

        completes = super(
            ResourceBookingCombination, combinaisons - partielles
        )._get_intervals(start_dt, end_dt)
        return reduce(operator.or_, map(libre_k_parmi_n, partielles), completes)
