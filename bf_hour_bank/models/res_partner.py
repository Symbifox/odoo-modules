from odoo import fields, models


class ResPartner(models.Model):
    _inherit = 'res.partner'

    # La seule place où le taux d'un client s'écrit. Il se lit toujours
    # sur l'entité commerciale : un contact de la société n'en porte pas de copie.
    bf_hourly_rate = fields.Float(
        string="Hourly rate", digits='Product Price', tracking=True, copy=False,
        aggregator=None,
        groups='account.group_account_invoice,project.group_project_manager',
        help="Rate agreed with this client, before taxes, in the company's "
             "currency. Offered on every new line sold by the hour; existing "
             "lines never change. Empty: the product's price applies.",
    )

    def _bf_hourly_price(self, product, uom, company, currency, date):
        """Prix unitaire d'une ligne neuve de ce client, ou None si le taux du
        client ne s'applique pas à ce produit.

        Un produit d'heures est un service vendu à l'heure, ou le produit facturé
        d'une banque du client (souvent à l'unité). Appelé par les lignes de
        facture, et de devis dans `bf_hour_bank_sale` : le taux se lit en sudo,
        la personne qui facture n'a pas à pouvoir lire les banques."""
        client = self.sudo().commercial_partner_id
        rate = client.bf_hourly_rate
        if not rate or not product or product.type != 'service' or not product.sale_ok:
            return None
        hour = self.env.ref('uom.product_uom_hour', raise_if_not_found=False)
        if (not hour or product.uom_id != hour) and not self.env['hour.bank.client'].sudo().search_count([
            ('active', '=', True),
            ('partner_id.commercial_partner_id', '=', client.id),
            ('invoice_product_id', '=', product.id),
        ], limit=1):
            return None
        if uom and uom != product.uom_id:
            # Une ligne en jours porte le taux d'une journée.
            rate = product.uom_id._compute_price(rate, uom)
        if currency and company and currency != company.currency_id:
            rate = company.currency_id._convert(rate, currency, company, date, round=False)
        return rate
