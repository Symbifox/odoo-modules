from odoo import fields, models


class BfInsuranceCoverageType(models.Model):
    _inherit = "bf.insurance.coverage.type"

    covers_vehicles = fields.Boolean(
        string="Covers the company's vehicles",
        help="A policy carrying this coverage insures the vehicles it lists, or the "
        "whole fleet. Owned automobile liability does; non-owned automobile does not.",
    )
