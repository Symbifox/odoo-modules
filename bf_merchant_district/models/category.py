from odoo import api, fields, models
from odoo.exceptions import ValidationError


class MerchantCategory(models.Model):
    """The commercial category of an occupation: restaurant, fashion, services...

    It is what the commercial mix is counted on. It sits on the occupation, not on
    the premises: the same premises is a bakery, then a bookshop.
    """

    _name = "bf.merchant.category"
    _description = "Commercial category"
    _parent_store = True
    _order = "complete_name"
    _rec_name = "complete_name"

    name = fields.Char(required=True, translate=True)
    parent_id = fields.Many2one("bf.merchant.category", string="Parent category",
                                index=True, ondelete="restrict")
    parent_path = fields.Char(index=True)
    child_ids = fields.One2many("bf.merchant.category", "parent_id", string="Subcategories")
    complete_name = fields.Char(compute="_compute_complete_name", store=True, recursive=True)
    color = fields.Integer()
    active = fields.Boolean(default=True)

    @api.depends("name", "parent_id.complete_name")
    def _compute_complete_name(self):
        for category in self:
            if category.parent_id:
                category.complete_name = "%s / %s" % (category.parent_id.complete_name,
                                                      category.name)
            else:
                category.complete_name = category.name

    @api.constrains("parent_id")
    def _check_parent(self):
        if self._has_cycle():
            raise ValidationError(self.env._("A category cannot be its own parent."))
