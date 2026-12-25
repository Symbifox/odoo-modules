from odoo import fields, models


class SaleOrderLine(models.Model):
    _inherit = 'sale.order.line'

    def _bf_client_hourly_price(self):
        """Taux du client pour cette ligne, ou None.

        Pas dans un panier de la boutique : la page du produit y affiche déjà le
        prix de la liste, et le panier doit dire la même chose."""
        self.ensure_one()
        order = self.order_id
        if not order.partner_id or ('website_id' in order._fields and order.website_id):
            return None
        company = order.company_id or self.env.company
        return order.partner_id._bf_hourly_price(
            self.product_id, self.product_uom, company,
            order.currency_id or company.currency_id,
            order.date_order or fields.Date.context_today(self),
        )

    def _get_display_price_ignore_combo(self):
        """Le taux convenu l'emporte sur la liste de prix. Le prix tapé à la main et
        la ligne déjà facturée restent gardés par `_compute_price_unit`. Une option
        de devis passe par ici aussi : Odoo la chiffre par une ligne temporaire."""
        price = self._bf_client_hourly_price()
        return super()._get_display_price_ignore_combo() if price is None else price

    def _compute_discount(self):
        # Un taux convenu ne porte pas en plus le rabais d'une règle de liste de prix.
        convenues = self.filtered(
            lambda l: l.product_id and not l.display_type and not l.combo_item_id
            and l._bf_client_hourly_price() is not None)
        super(SaleOrderLine, self - convenues)._compute_discount()
        # Sans règle à rabais, une ligne garde le rabais déjà tapé ou calculé ailleurs.
        for line in convenues:
            line.discount = 0.0 if line.pricelist_item_id._show_discount() else line.discount
