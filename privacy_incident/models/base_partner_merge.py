"""La fusion de contacts réécrit en SQL toutes les clés étrangères vers `res_partner`, sans
passer par l'ORM ni par aucune garde. Ouverte au groupe « Création de contacts », elle
redirigerait le mandataire d'une fiche du registre née d'un avis reçu. Hors administrateur, elle est refusée dès qu'une des fiches est en cause.
"""
from markupsafe import Markup

from odoo import _, models
from odoo.exceptions import UserError

from .privacy_incident import OFFICER_GROUP


class MergePartnerAutomatic(models.TransientModel):
    _inherit = "base.partner.merge.automatic.wizard"

    def _merge(self, partner_ids, dst_partner=None, extra_checks=True):
        ids = list(partner_ids) + ([dst_partner.id] if dst_partner else [])
        if not self.env.user._is_system() and ids and self.env["privacy.incident"].sudo().with_context(active_test=False).search_count(
                [("processor_partner_id", "in", ids), ("processor_notice_locked", "=", True)]):
            raise UserError(_("One of these records is the service "
                              "provider of a notice recorded in the "
                              "register: only an administrator can merge "
                              "it."))
        # L'organisation d'une entrée : la fusion la déplacerait, en SQL, au registre
        # d'une autre fiche, sans passer par la garde de `write` ni par le suivi. Même règle
        # que l'écriture : la personne responsable seulement (jugé sur le compte), et le fil
        # de chaque entrée garde l'ancienne organisation.
        Incident = self.env["privacy.incident"].sudo().with_context(active_test=False)
        entries = Incident.search([("partner_id", "in", ids)]) if ids else Incident
        if entries and not self.env.user.has_group(OFFICER_GROUP):
            raise UserError(self.env._(
                "One of these records is the organization concerned by an "
                "entry of the confidentiality incident register: only the "
                "person in charge of the protection of personal information "
                "can merge it."))
        before = {entry.id: (entry.partner_id.id, entry.partner_id.display_name) for entry in entries}
        res = super()._merge(partner_ids, dst_partner=dst_partner, extra_checks=extra_checks)
        if entries:
            entries.invalidate_recordset(["partner_id"])
            house = entries._register_house()
            for entry in house:
                was_id, was = before[entry.id]
                if entry.partner_id.id != was_id:
                    entry._message_log(body=Markup("<p>%s</p>") % house.env._(
                        "Contact records were merged: the organization concerned "
                        "by this entry was %(before)s, it is now %(after)s.",
                        before=was, after=entry.partner_id.display_name))
        return res
