"""Les départs du foyer passent les fiches santé de l'enfant au second parent
(``_bf_on_parents_leaving``) : refusés à l'API externe (voir ``gen_api.py``)."""
from odoo import models

from .gen_api import refuser_a_l_api_externe


class HouseholdMember(models.Model):
    _inherit = "bf.household.member"

    def action_remove(self):
        refuser_a_l_api_externe(self.env)
        return super().action_remove()


class HouseholdLeave(models.TransientModel):
    _inherit = "bf.household.leave"

    def action_leave(self):
        refuser_a_l_api_externe(self.env)
        return super().action_leave()


class HouseholdMemberRemoval(models.TransientModel):
    _inherit = "bf.household.member.removal"

    def action_schedule(self):
        refuser_a_l_api_externe(self.env)
        return super().action_schedule()
