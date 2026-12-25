from odoo import fields, models


class AccountMoveLine(models.Model):
    _inherit = 'account.move.line'

    def _compute_price_unit(self):
        """Le taux du client remplace le prix catalogue sur un produit d'heures.

        Seulement quand Odoo propose un prix (produit ou unité choisis) : un prix
        donné à la création (devis, assistant, import) ou tapé n'est pas recalculé."""
        super()._compute_price_unit()
        for line in self:
            move = line.move_id
            if (
                not line.product_id or line.is_imported or not move.partner_id
                or line.display_type in ('line_section', 'line_note')
                or not move.is_sale_document(include_receipts=True)
            ):
                continue
            price = move.partner_id._bf_hourly_price(
                line.product_id, line.product_uom_id, move.company_id, move.currency_id,
                move.invoice_date or move.date or fields.Date.context_today(line),
            )
            if price is not None:
                line.price_unit = price
