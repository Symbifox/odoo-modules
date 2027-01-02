"""« Demander l'approbation des participants » sur un compte rendu."""
from odoo import _, models
from odoo.exceptions import UserError

RAPPORT = "bf_meeting.action_report_meeting_record"


class MeetingRecord(models.Model):
    _name = "meeting.record"
    _inherit = ["meeting.record", "bf.approval.mixin"]

    def _approval_participants(self):
        """Les personnes présentes; sans aucune présence notée, les
        participants nommés; jamais qui demande. Une absence déclarée
        n'approuve pas ce qu'elle n'a pas entendu, et des présences toutes
        absentes ne retombent pas sur les participants nommés (ce seraient les
        mêmes absents)."""
        self.ensure_one()
        if self.attendance_ids:
            personnes = self.attendance_ids.filtered(
                lambda a: a.status not in ("absent", "excused")).partner_id
        else:
            personnes = self.participant_ids
        return personnes - self.env.user.partner_id

    def action_request_approval(self):
        """La demande en brouillon, les participants et le compte rendu en
        PDF (dans la langue d'envoi du compte rendu) déjà posés."""
        self.ensure_one()
        # Pas de contrôle de lecture à part : lire les présences le fait (règle
        # et droits d'accès), avant tout rendu du PDF.
        personnes = self._approval_participants()
        if not personnes:
            raise UserError(_(
                "No participant to ask: add who attended the meeting "
                "first."))
        langue = self._bf_langue_envoi()
        pdf, _type = self.env["ir.actions.report"].with_context(
            lang=langue)._render_qweb_pdf(RAPPORT, self.ids)
        # Le nom du PDF du compte rendu, dans sa langue d'envoi.
        nom = "%s.pdf" % self._bf_nom_fichier_pdf()
        return self._approval_preparer(
            [(p, True) for p in personnes], pdf, nom)

    def _bf_solicited_partners(self, exclude=None):
        """Une demande d'approbation partie compte parmi les sollicitations de
        ce compte rendu : la file de bf_meeting ne demande
        pas en plus un avis à la même personne. Un brouillon ou une demande
        annulée n'a sollicité personne."""
        deja = super()._bf_solicited_partners(exclude=exclude)
        demandes = self.env["bf.approval.request"].sudo().search([
            ("res_model", "=", self._name), ("res_id", "=", self.id),
            ("state", "not in", ("draft", "cancelled")),
        ])
        return deja | demandes.line_ids.partner_id
