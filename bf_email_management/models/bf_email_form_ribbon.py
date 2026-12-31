"""Ce que le ruban de la fiche d'un courriel affiche.

La fiche rend le même ruban que l'aperçu de la boîte. Elle lit la même ligne
(`_inbox_row`) que la boîte, sans le corps (la fiche a le sien) et sans
basculer « nouveau » en « lu » (la lecture de la fiche s'en charge déjà).
"""

from odoo import _, api, models
from odoo.exceptions import UserError


class BfEmail(models.Model):
    _inherit = "bf.email"

    @api.model
    def form_ribbon_data(self, email_id):
        rec = self.browse(int(email_id)).exists()
        if not rec:
            raise UserError(_("Email not found (#%s).", email_id))
        rec.check_access("read")
        data = rec._inbox_row(with_thread=True)
        partner = rec.partner_id
        data.update({
            # La zone admin lit le courriel d'un collègue : aucun geste.
            "can_act": bool(rec.user_id) and rec.user_id == self.env.user,
            "cc": rec.email_cc or "",
            "attachments": rec.get_preview_attachments(),
            "partner_id": partner.id or False,
            "partner_name": partner.display_name or "",
            "has_helpdesk": rec.has_helpdesk,
            "has_expense": rec.has_expense,
            "has_crm": rec.has_crm,
        })
        return data
