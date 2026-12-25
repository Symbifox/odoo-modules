from odoo import api, fields, models


class AccountMove(models.Model):
    _inherit = 'account.move'

    # Le lien facture → banque : un client peut avoir plusieurs banques,
    # et une facture liée ne crédite que la sienne. Posé seul quand une seule
    # banque active du client compterait la facture (contact facturé, société,
    # produits), par l'assistant « Générer la facture », ou à la main. Une note
    # de crédit prend celui de la facture qu'elle extourne. Sans suivi au
    # chatter : à la montée, le calcul initial posait une note sur chaque facture
    # liée.
    hour_bank_id = fields.Many2one(
        'hour.bank.client', string="Hour bank", index='btree_not_null',
        compute='_compute_hour_bank_id', store=True, readonly=False, precompute=True,
        copy=True, ondelete='set null', recursive=True,
        domain="[('partner_id.commercial_partner_id', '=', commercial_partner_id)]",
        help="The hour bank this invoice credits. Filled in automatically when "
             "a single hour bank of the client would count it; choose it when "
             "the client has several.",
    )
    hour_bank_choice_needed = fields.Boolean(
        compute='_compute_hour_bank_choice_needed',
        string="Hour bank to choose",
    )

    def _bf_hour_bank_candidates(self, banques):
        """Banques actives du client qui compteraient cette facture : contact
        facturé, société et, si la facture a des produits, au moins un produit."""
        self.ensure_one()
        commercial = self.partner_id.commercial_partner_id
        produits = self.invoice_line_ids.filtered(
            lambda l: l.display_type == 'product').product_id
        return banques.filtered(
            lambda b: (b.partner_id.commercial_partner_id or b.partner_id) == commercial
            and b._bf_partner_credits(self.partner_id)
            and b._bf_company_credits(self.company_id)
            and (not produits or any(b._bf_product_credits(p) for p in produits)))

    def _bf_hour_banks_for(self, ventes):
        # Banques actives seulement, quel que soit le contexte de l'appelant.
        return self.env['hour.bank.client'].sudo().search(
            [('active', '=', True),
             ('partner_id.commercial_partner_id', 'in', ventes.partner_id.commercial_partner_id.ids)])

    def _bf_bank_counts_a_line(self, bank):
        """La banque compterait au moins une ligne de la facture (société et
        produits ; le contact facturé n'entre pas en compte, un lien choisi à la
        main l'emporte sur lui)."""
        self.ensure_one()
        produits = self.invoice_line_ids.filtered(
            lambda l: l.display_type == 'product').product_id
        return bank._bf_company_credits(self.company_id) and (
            not produits or any(bank._bf_product_credits(p) for p in produits))

    # `reversed_entry_id.hour_bank_id` : une note de crédit suit sa facture quand le
    # lien de celle-ci change après coup (à la main, ou par les factures supplémentaires).
    @api.depends('partner_id', 'move_type', 'company_id', 'reversed_entry_id',
                 'reversed_entry_id.hour_bank_id', 'invoice_line_ids.product_id')
    def _compute_hour_bank_id(self):
        ventes = self.filtered(
            lambda m: m.move_type in ('out_invoice', 'out_refund') and m.partner_id)
        for move in self - ventes:
            move.hour_bank_id = False
        if not ventes:
            return
        Bank = self.env['hour.bank.client'].sudo()
        banques = self._bf_hour_banks_for(ventes)
        # Une facture comptée par une banque comme « facture supplémentaire »
        # (adressée à un autre client), ou sa note de crédit, reste à cette banque.
        ids_reels = [i for i in ventes.ids + ventes.reversed_entry_id.ids if isinstance(i, int)]
        par_extra = Bank.search([('active', '=', True), ('extra_invoice_ids', 'in', ids_reels)]) \
            if ids_reels else Bank
        for move in ventes:
            origine = move.reversed_entry_id.hour_bank_id
            if origine:
                move.hour_bank_id = origine
                continue
            cles = {move._origin.id, move.reversed_entry_id.id} - {False}
            extra = par_extra.filtered(lambda b: cles & set(b.extra_invoice_ids.ids))
            if len(extra) == 1:
                move.hour_bank_id = extra
                continue
            commercial = move.partner_id.commercial_partner_id
            actuelle = move.hour_bank_id
            # Un lien déjà posé sur une banque du client (à la main, ou par
            # l'assistant) reste tant que cette banque compte encore une ligne de la
            # facture. Sinon (produit changé, facture dupliquée puis modifiée), il se
            # défait : laissé, il ne créditerait personne, sans avertissement.
            if actuelle and (actuelle.partner_id.commercial_partner_id or actuelle.partner_id) == commercial \
                    and move._bf_bank_counts_a_line(actuelle):
                continue
            candidates = move._bf_hour_bank_candidates(banques)
            move.hour_bank_id = candidates if len(candidates) == 1 else False

    @api.depends('hour_bank_id', 'partner_id', 'move_type', 'company_id',
                 'invoice_line_ids.product_id')
    def _compute_hour_bank_choice_needed(self):
        ventes = self.filtered(
            lambda m: m.move_type in ('out_invoice', 'out_refund') and m.partner_id
            and not m.hour_bank_id)
        (self - ventes).hour_bank_choice_needed = False
        if not ventes:
            return
        banques = self._bf_hour_banks_for(ventes)
        for move in ventes:
            move.hour_bank_choice_needed = len(move._bf_hour_bank_candidates(banques)) > 1
