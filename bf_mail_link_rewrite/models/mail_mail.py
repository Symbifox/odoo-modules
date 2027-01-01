from odoo import models

SEND_CONTEXT_KEY = "bf_mail_link_rewrite_send"
# Internal header: carries the id of the mail.mail from _prepare_outgoing_list to
# ir.mail_server.build_email, which removes it before building the message. It
# never reaches SMTP. The Message-Id cannot do this job: it is not unique in
# mail_message (a reply imported twice, a message copied...).
MAIL_ID_HEADER = "X-BF-Link-Rewrite-Mail-Id"


class MailMail(models.Model):
    _inherit = "mail.mail"

    def _send(self, *args, **kwargs):
        # The links are rewritten in ir.mail_server.build_email, the very last step
        # before SMTP: modules that personalise the body (helpdesk mute link, hosting
        # status tokens, secure transfer keys, meeting landing...) look for the
        # ORIGINAL links in _personalize_outgoing_body and _prepare_outgoing_list.
        # This flag limits the rewrite to emails sent from a mail.mail.
        return super(MailMail, self.with_context(**{SEND_CONTEXT_KEY: True}))._send(*args, **kwargs)

    def _prepare_outgoing_list(self, *args, **kwargs):
        emails = super()._prepare_outgoing_list(*args, **kwargs)
        if self.env.context.get(SEND_CONTEXT_KEY):
            for email in emails:
                # The headers dict is shared by every sub-email of the mail: copy it.
                # Set, never kept: a value written in mail.mail.headers is replaced.
                headers = dict(email.get("headers") or {})
                headers[MAIL_ID_HEADER] = str(self.id)
                email["headers"] = headers
        return emails
