from odoo import fields, models


class ResPartner(models.Model):
    _inherit = "res.partner"

    def _bf_recording_answer(self):
        """Ce que cette personne a répondu à l'enregistrement, en un mot.

        * ``granted`` : un accord valide (non échu, non retiré) ;
        * ``pending`` : une demande attend sa réponse ;
        * ``refused`` / ``withdrawn`` : elle a dit non, ou a retiré son accord ;
        * ``missing`` : rien, ou un accord qui a pris fin (expiré, échu, retiré
          sans refus) en dernier.

        Le consentement d'enregistrement est GÉNÉRAL : n'importe
        quel avis de la finalité ``recording`` compte, comme pour
        `has_recording_consent` de `privacy_consent`. La réponse la plus récente
        décide, SEULE : un accord expiré après un vieux refus ne rend pas le
        refus, il rend « missing ».
        """
        self.ensure_one()
        consents = self.env["privacy.consent"].sudo().search([
            ("subject_partner_id", "=", self.id),
            ("purpose_id.code", "=", "recording"),
            ("active", "=", True),
            ("status", "in", ("granted", "pending", "refused", "withdrawn", "expired")),
        ], order="id desc")
        maintenant = fields.Datetime.now()
        consent = consents[:1]
        if not consent:
            return "missing"
        if consent.status == "expired":
            return "missing"
        if consent.status == "granted":
            if consent.withdrawn_at:
                return "withdrawn"
            if consent.expires_at and consent.expires_at <= maintenant:
                return "missing"
            return "granted"
        return consent.status

    def _bf_may_receive_service_email(self):
        """La relance peut-elle écrire à cette personne ?

        Le contrat d'exclusion de `privacy_consent` : la fiche de préférences
        fait foi (« ne pas contacter » d'abord, puis les courriels de service) ;
        la liste noire globale ne vaut que s'il n'y a AUCUNE fiche. Un défaut
        jamais touché n'est pas un refus exprimé.
        """
        self.ensure_one()
        if not self.email:
            return False
        preference = self.env["privacy.contact.preference"].sudo().search(
            [("partner_id", "=", self.id)], limit=1)
        if preference:
            return not preference.do_not_contact and preference.allow_service_email
        return not self.is_blacklisted
