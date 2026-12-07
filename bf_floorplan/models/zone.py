# -*- coding: utf-8 -*-
from odoo import _, api, fields, models
from odoo.exceptions import ValidationError

from .genres import selection_zones, couleur_zone


class BfFloorplanZone(models.Model):
    """Une salle, un bureau, une aire : un rectangle nommé sur le plan."""

    _name = "bf.floorplan.zone"
    _description = "Zone on a floor plan"
    _inherit = ["mail.thread"]
    _order = "plan_id, sequence, id"

    plan_id = fields.Many2one("bf.floorplan", string="Plan", required=True,
                              ondelete="cascade", index=True)
    company_id = fields.Many2one(related="plan_id.company_id", store=True)
    sequence = fields.Integer(string="Sequence", default=10)
    name = fields.Char(string="Zone", required=True, tracking=True)
    code = fields.Char(string="Code", help="E.g.: \"B-204\", \"SR-1\".")
    genre = fields.Selection(selection_zones(), string="Type", required=True,
                             default="bureau", tracking=True)
    x = fields.Float(string="X (cm)", default=0.0)
    y = fields.Float(string="Y (cm)", default=0.0)
    w = fields.Float(string="Width (cm)", default=400.0)
    h = fields.Float(string="Depth (cm)", default=300.0)
    capacite = fields.Integer(string="Seats", default=0,
                              help="How many people the zone holds.")
    occupes = fields.Integer(compute="_compute_occupes", string="Occupied",
                             help="Workstations in the zone a person is "
                                  "assigned to.")
    element_ids = fields.One2many("bf.floorplan.element", "zone_id", string="Items")
    element_count = fields.Integer(compute="_compute_element_count", string="Items")
    notes = fields.Text(string="Notes")
    couleur = fields.Char(compute="_compute_couleur", string="Colour")

    @api.depends("element_ids.genre", "element_ids.employee_id")
    def _compute_occupes(self):
        for zone in self:
            zone.occupes = len(zone.element_ids.filtered(
                lambda e: e.genre == "poste" and e.employee_id))

    @api.depends("element_ids")
    def _compute_element_count(self):
        for zone in self:
            zone.element_count = len(zone.element_ids)

    @api.depends("genre")
    def _compute_couleur(self):
        for zone in self:
            zone.couleur = couleur_zone(zone.genre)

    @api.constrains("x", "y", "w", "h", "plan_id")
    def _check_geometrie(self):
        for zone in self:
            if zone.w <= 0 or zone.h <= 0:
                raise ValidationError(_("Zone \"%s\" has a positive width "
                                        "and a positive depth.") % zone.name)
            plan = zone.plan_id
            if (zone.x < 0 or zone.y < 0 or zone.x + zone.w > plan.largeur + 1e-6
                    or zone.y + zone.h > plan.profondeur + 1e-6):
                raise ValidationError(_(
                    "Zone \"%(zone)s\" sticks out of the plan (%(l)s × "
                    "%(p)s cm).")
                    % {"zone": zone.name, "l": int(plan.largeur),
                       "p": int(plan.profondeur)})

    @api.constrains("capacite")
    def _check_capacite(self):
        for zone in self:
            if zone.capacite < 0:
                raise ValidationError(_("Capacity is not negative."))

    def action_ouvrir_plan(self):
        self.ensure_one()
        return {
            "type": "ir.actions.act_window",
            "res_model": "bf.floorplan",
            "res_id": self.plan_id.id,
            "views": [[False, "form"]],
            "target": "current",
            "context": {"bf_floorplan_surligne_zone": self.id},
        }

    def _contient(self, cx, cy):
        self.ensure_one()
        return self.x <= cx <= self.x + self.w and self.y <= cy <= self.y + self.h

    def _aire(self):
        self.ensure_one()
        return self.w * self.h
