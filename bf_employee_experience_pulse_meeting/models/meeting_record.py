"""Le déclencheur : un compte rendu qui part invite les personnes présentes.

Trois chemins envoient un compte rendu. L'envoi direct et le marquage manuel
passent `report_state` à « sent » : on les prend à l'écriture. L'assistant de
courriel ne touche pas `report_state` : on le prend à l'envoi du composeur
(`mail_compose_message.py`). Un renvoi n'invite personne deux fois, la clé
d'occurrence du pulse s'en charge.

Jamais bloquant : une invitation qui échoue ne doit pas empêcher un compte
rendu de partir.
"""

import logging

from odoo import api, fields, models

from .pulse_campaign import cle_organisateur, cle_serie, cle_societe, uid_de

_logger = logging.getLogger(__name__)


class MeetingRecord(models.Model):
    _inherit = "meeting.record"

    def write(self, vals):
        avant = {}
        if vals.get("report_state") == "sent":
            avant = {rec.id: rec.report_state for rec in self}
        res = super().write(vals)
        if avant:
            self.filtered(
                lambda r: avant.get(r.id) != "sent" and r.report_state == "sent"
            )._bf_pulse_meeting_invite_safe()
        return res

    def _bf_pulse_meeting_invite_safe(self):
        if not self:
            return
        try:
            with self.env.cr.savepoint():
                self._bf_pulse_meeting_invite()
        except Exception:  # un avis ne bloque jamais l'envoi
            _logger.exception(
                "Avis sur les rencontres : invitation impossible pour %s.",
                self.ids)

    def _bf_pulse_meeting_organizer(self):
        self.ensure_one()
        return self.sudo().organizer_id or self.sudo().create_uid

    def _bf_pulse_meeting_employees(self, company):
        """Les employés présents de la société, organisateur exclu.

        Un employé se reconnaît par son contact de travail ou par son
        utilisateur : un employé sans compte Odoo reçoit aussi le lien. Une
        présence vaut « présent » par défaut ; c'est la liste que le compte
        rendu tient pour vraie.
        """
        self.ensure_one()
        partenaires = self.sudo().attendance_ids.filtered(
            lambda a: a.status == "present").partner_id
        if not partenaires:
            return self.env["hr.employee"]
        employes = self.env["hr.employee"].sudo().search([
            ("company_id", "=", company.id),
            "|", ("work_contact_id", "in", partenaires.ids),
            ("user_id.partner_id", "in", partenaires.ids),
        ])
        organisateur = self._bf_pulse_meeting_organizer()
        if organisateur:
            employes = employes.filtered(
                lambda e: e.user_id != organisateur
                and e.work_contact_id != organisateur.partner_id)
        return employes

    def _bf_pulse_meeting_segments(self, company):
        self.ensure_one()
        organisateur = self._bf_pulse_meeting_organizer()
        cles = []
        if self.series_name and self.series_name.strip():
            cles.append(cle_serie(organisateur, self.series_name))
        cles += [cle_organisateur(organisateur), cle_societe(company)]
        return cles

    def _bf_pulse_meeting_invite(self):
        Campaign = self.env["bf.ex.pulse.campaign"]
        gabarit = self.env.ref(
            "bf_employee_experience_pulse_meeting.mail_template_pulse_meeting",
            raise_if_not_found=False)
        invitations = self.env["bf.ex.pulse.invitation"].sudo()
        for rec in self:
            societe = rec.sudo().company_id or self.env.company
            campagne = Campaign._bf_pulse_meeting_campaign(societe)
            if not campagne or not rec._bf_pulse_meeting_organizer():
                continue
            employes = rec._bf_pulse_meeting_employees(societe)
            if not employes:
                continue
            jour = fields.Datetime.context_timestamp(rec, rec.date).date() \
                if rec.date else None
            # Une fois par organisateur et par période : sinon la personne
            # présente à toutes ses rencontres pèserait dans son score autant
            # de fois, et il lui attribuerait le résultat.
            invitations |= campagne._bf_pulse_invite(
                employes, rec._bf_pulse_meeting_segments(societe),
                "meeting.record,%s" % rec.id, event_date=jour, template=gabarit,
                once_per_key=cle_organisateur(rec._bf_pulse_meeting_organizer()))
        return invitations

    @api.model
    def _bf_pulse_from_occurrence(self, occurrence_key):
        """La rencontre d'une clé d'occurrence, pour le gabarit d'invitation.

        Posée ici plutôt que sur l'invitation : hériter du registre des
        invitations dans un pont lui ferait perdre, au regard de l'essai qui le
        vérifie, la trace de son garde sans journal.
        """
        modele, _sep, ident = (occurrence_key or "").partition(",")
        if modele != "meeting.record" or not ident.isdigit():
            return self.browse()
        return self.sudo().browse(int(ident)).exists()

    # Coût et séries --------------------------------------------------------

    def _bf_pulse_person_hours(self):
        """Durée (chronomètre, sinon prévue) fois les personnes présentes."""
        self.ensure_one()
        secondes = 0
        Agenda = self.env["meeting.agenda"].sudo()
        if "timer_elapsed_seconds" in Agenda._fields:
            secondes = sum(Agenda.search([
                ("meeting_record_id", "=", self.id)]).mapped("timer_elapsed_seconds"))
        if not secondes:
            secondes = (self.duration_minutes or 0) * 60
        presents = len(self.attendance_ids.filtered(lambda a: a.status == "present"))
        return secondes / 3600.0 * presents

    @api.model
    def _bf_pulse_meetings_of_series(self, cle, company, period_start, period_end):
        """Les rencontres envoyées d'une série, sur une période."""
        user = self.env["res.users"].sudo().browse(uid_de(cle) or 0).exists()
        if not user:
            return self.browse()
        candidates = self.sudo().search([
            ("company_id", "in", [company.id, False]),
            ("series_name", "!=", False),
            "|", ("organizer_id", "=", user.id),
            "&", ("organizer_id", "=", False), ("create_uid", "=", user.id),
        ])
        return candidates.filtered(
            lambda r: r.date
            and period_start <= fields.Datetime.context_timestamp(r, r.date).date() <= period_end
            and cle_serie(user, r.series_name) == cle)
