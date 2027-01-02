"""Le déclencheur : un compte rendu envoyé par Odoo invite les personnes présentes.

Depuis bf_meeting 18.0.3.85.0, l'envoi par Odoo (direct,
automatique après la revue Gen, assistant de courriel) inscrit une demande
« pulse » dans la file commune de bf_meeting, due 24 h plus tard ; son cron
appelle `_bf_solicitation_send`. Un compte rendu déclaré envoyé à la main,
glissé au kanban ou écrit par RPC n'invite personne : aucun compte rendu
n'est parti d'Odoo. Un renvoi n'invite personne deux fois (une demande par
genre et par compte rendu, et la clé d'occurrence du pulse).

Une personne déjà sollicitée pour ce compte rendu (avis client, approbation
partie) n'est pas invitée en plus.
"""

import logging

from odoo import _, api, fields, models

from .pulse_campaign import cle_organisateur, cle_serie, cle_societe, uid_de

_logger = logging.getLogger(__name__)

KIND = "pulse"


class MeetingRecord(models.Model):
    _inherit = "meeting.record"

    def _bf_solicitation_kinds(self):
        return super()._bf_solicitation_kinds() + [
            (KIND, _("Employee feedback on the meeting"))]

    def _bf_solicitation_send(self, kind, solicitation, already):
        if kind != KIND:
            return super()._bf_solicitation_send(kind, solicitation, already)
        societe = self.sudo().company_id or self.env.company
        if not self.env["bf.ex.pulse.campaign"]._bf_pulse_meeting_campaign(societe):
            return self.env["res.partner"].with_context(bf_solicitation_reason=_(
                "No meeting feedback campaign is open."))
        invitations = self._bf_pulse_meeting_invite(exclude=already)
        partenaires = self.env["res.partner"]
        for employe in invitations.employee_id:
            partenaires |= employe.work_contact_id or employe.user_id.partner_id
        return partenaires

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

    def _bf_pulse_meeting_invite(self, exclude=None):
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
            if exclude:
                employes = employes.filtered(
                    lambda e: e.work_contact_id not in exclude
                    and e.user_id.partner_id not in exclude)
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
