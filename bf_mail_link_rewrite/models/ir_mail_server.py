import logging

from odoo import models

from .mail_mail import MAIL_ID_HEADER, SEND_CONTEXT_KEY

_logger = logging.getLogger(__name__)


class IrMailServer(models.Model):
    _inherit = "ir.mail_server"

    def build_email(self, email_from, email_to, subject, body, email_cc=None, email_bcc=None,
                    reply_to=False, attachments=None, message_id=None, references=None,
                    object_id=False, subtype="plain", headers=None, body_alternative=None,
                    subtype_alternative="plain"):
        # The internal header never leaves: removed whatever happens next, on a copy
        # (the dict may be shared with the other sub-emails of the same mail).
        mail_id = None
        if headers and any(key.lower() == MAIL_ID_HEADER.lower() for key in headers):
            headers = dict(headers)
            for key in [key for key in headers if key.lower() == MAIL_ID_HEADER.lower()]:
                mail_id = headers.pop(key)
        if self.env.context.get(SEND_CONTEXT_KEY) and mail_id and body:
            try:
                # A savepoint: a failure here must never block the email nor poison
                # the sending transaction. The email then leaves with its links as is.
                with self.env.cr.savepoint():
                    body, body_alternative = self.env["bf.mail.link.rewrite"]._rewrite_outgoing(
                        mail_id, email_to, body, body_alternative)
            except Exception:  # never block an email for a link
                _logger.exception("bf_mail_link_rewrite: links left as is for mail.mail %s", mail_id)
        return super().build_email(
            email_from, email_to, subject, body, email_cc=email_cc, email_bcc=email_bcc,
            reply_to=reply_to, attachments=attachments, message_id=message_id,
            references=references, object_id=object_id, subtype=subtype, headers=headers,
            body_alternative=body_alternative, subtype_alternative=subtype_alternative)
