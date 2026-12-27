"""La fusion de contacts réécrit en SQL toutes les clés étrangères vers `res_partner`, sans
passer par l'ORM ni par aucune garde. Ouverte au groupe « Création de contacts », elle
redirigerait la désignation d'un responsable de la protection des renseignements personnels. Hors administrateur, elle est refusée dès qu'une des fiches est en cause.

Elle déplace aussi, sans trace, la personne concernée et les personnes qui ont donné un
consentement : la fusion reste permise, et chaque consentement touché le
dit à son fil.
"""
from odoo import _, models
from odoo.exceptions import UserError


class MergePartnerAutomatic(models.TransientModel):
    _inherit = "base.partner.merge.automatic.wizard"

    def _merge(self, partner_ids, dst_partner=None, extra_checks=True):
        ids = list(partner_ids) + ([dst_partner.id] if dst_partner else [])
        if not self.env.user._is_system() and ids and self.env["res.partner"].sudo().with_context(active_test=False).search_count(
                ["|", ("privacy_officer_partner_id", "in", ids),
                 "&", ("id", "in", ids),
                 "|", ("privacy_officer_email", "!=", False), ("privacy_officer_partner_id", "!=", False)]):
            raise UserError(_("One of these records holds or designates a "
                              "person in charge of the protection of "
                              "personal information: only an "
                              "administrator can merge it."))
        before = self._privacy_consents_before_merge(ids)
        result = super()._merge(partner_ids, dst_partner=dst_partner, extra_checks=extra_checks)
        self._privacy_log_merge_on_consents(before, ids)
        return result

    def _privacy_consents_before_merge(self, partner_ids):
        """What each consent these contacts appear on says BEFORE the merge:
        `{consent_id: ((subject id, subject name), {guardian id: name})}`."""
        if not partner_ids:
            return {}
        Consent = self.env["privacy.consent"].sudo().with_context(active_test=False)
        consents = Consent.search([
            "|", ("subject_partner_id", "in", partner_ids),
            ("given_by_partner_ids", "in", partner_ids)])
        return {
            consent.id: (
                (consent.subject_partner_id.id, consent.subject_partner_id.display_name),
                {p.id: p.display_name for p in consent.given_by_partner_ids},
            ) for consent in consents}

    def _privacy_log_merge_on_consents(self, before, partner_ids):
        """Write to the history of each consent whose person concerned, or a person who
        gave it, is no longer the same contact: the old one, the new one, the author."""
        if not before:
            return
        self.env.invalidate_all()
        Consent = self.env["privacy.consent"].sudo().with_context(active_test=False)
        kept = self.env["res.partner"].sudo().with_context(active_test=False).browse(
            partner_ids).exists()
        new = ", ".join('"%s" (contact no. %s)' % (p.display_name, p.id) for p in kept)
        author = self.env.user.display_name
        for consent in Consent.browse(list(before)).exists():
            (old_id, old_name), old_guardians = before[consent.id]
            if consent.subject_partner_id.id != old_id:
                consent._message_log(body=self.env._(
                    'Contacts merged by %(user)s: the person concerned by this consent '
                    'was "%(old)s" (contact no. %(old_id)s) and is now %(new)s.',
                    user=author, old=old_name, old_id=old_id, new=new))
            for guardian_id, name in old_guardians.items():
                if guardian_id not in consent.given_by_partner_ids.ids:
                    consent._message_log(body=self.env._(
                        'Contacts merged by %(user)s: "%(old)s" (contact no. %(old_id)s), '
                        'who gave this consent, is now %(new)s.',
                        user=author, old=name, old_id=guardian_id, new=new))
