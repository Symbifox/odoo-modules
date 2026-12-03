"""La citation des réponses de la boîte, confiée à ``mail_quoted_reply``.

Extrait de ``bf_email_management`` 18.0.11.77.5.
"""
from odoo import api, models


class BfEmail(models.Model):
    _inherit = "bf.email"

    @api.model
    def _bf_contexte_citation(self, quote_body):
        """``mail_quoted_reply._compute_body`` n'injecte ``quote_body`` que si
        ``is_quoted_reply`` est vrai. Un transfert doit s'y inscrire aussi, sinon
        le message transféré disparaît et le composeur s'ouvre vide."""
        return {"is_quoted_reply": True, "quote_body": quote_body}

    def _bf_citation_du_chatter(self):
        """La citation de ``mail_quoted_reply``, signature déjà rectifiée."""
        self.ensure_one()
        try:
            return self.mail_message_id._prep_quoted_reply_body() or ""
        except Exception:
            return super()._bf_citation_du_chatter()
