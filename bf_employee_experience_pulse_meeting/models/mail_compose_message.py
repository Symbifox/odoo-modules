"""Le compte rendu envoyé par l'assistant de courriel invite aussi.

`meeting.record.action_send_report` ouvre le composeur avec le gabarit du
compte rendu ; cet envoi ne passe ni par `action_send_report_direct` ni par
`report_state`. On le reconnaît au modèle et au gabarit.
"""

from odoo import models


class MailComposeMessage(models.TransientModel):
    _inherit = "mail.compose.message"

    def _action_send_mail(self, auto_commit=False):
        res = super()._action_send_mail(auto_commit=auto_commit)
        gabarit = self.env.ref("bf_meeting.meeting_report_mail_template",
                               raise_if_not_found=False)
        if not gabarit:
            return res
        for composer in self:
            if composer.model != "meeting.record" or composer.template_id != gabarit:
                continue
            rencontres = self.env["meeting.record"].browse(
                composer._evaluate_res_ids()).exists()
            rencontres._bf_pulse_meeting_invite_safe()
        return res
