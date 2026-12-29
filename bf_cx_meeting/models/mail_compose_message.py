"""The report sent through the email wizard asks for feedback too.

`meeting.record.action_send_report` opens the composer with the report
template; that send goes through neither `action_send_report_direct` nor
any other hook of bf_meeting. It is recognised by its model and template.
The recipients are the composer's partners and the followers of the
meeting, who are notified of the posted message.
"""

from odoo import models


class MailComposeMessage(models.TransientModel):
    _inherit = "mail.compose.message"

    def _action_send_mail(self, auto_commit=False):
        res = super()._action_send_mail(auto_commit=auto_commit)
        template = self.env.ref("bf_meeting.meeting_report_mail_template",
                                raise_if_not_found=False)
        if not template:
            return res
        for composer in self:
            if composer.model != "meeting.record" or composer.template_id != template:
                continue
            meetings = self.env["meeting.record"].browse(
                composer._evaluate_res_ids()).exists()
            for meeting in meetings:
                meeting._bf_cx_request_feedback_safe(
                    composer.partner_ids | meeting.message_partner_ids)
        return res
