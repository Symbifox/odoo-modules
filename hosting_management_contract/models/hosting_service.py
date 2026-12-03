from odoo import fields, models


class HostingService(models.Model):
    _inherit = "hosting.service"

    # Facturation. Le champ vivait dans hosting_management jusqu'à 18.0.2.68.9 :
    # il en est sorti pour que le module de gestion ne dépende plus de `contract`
    # (OCA). Même nom, même colonne, aucune donnée ne bouge.
    contract_id = fields.Many2one(
        comodel_name="contract.contract",
        string="Contract",
        tracking=True,
        help="Link to the contract for billing",
    )

    def action_view_contract(self):
        """Ouvrir le contrat lié."""
        self.ensure_one()
        if self.contract_id:
            return {
                "type": "ir.actions.act_window",
                "name": self.env._("Contract"),
                "res_model": "contract.contract",
                "views": [[False, "form"]],
                "res_id": self.contract_id.id,
            }
