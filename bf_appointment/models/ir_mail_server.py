import logging

from odoo import models

_logger = logging.getLogger(__name__)


class IrMailServer(models.Model):
    _inherit = "ir.mail_server"

    def build_email(self, *args, **kwargs):
        """Tag text/calendar parts with `method=REQUEST`.

        Stock Odoo's ICS attachment lands as `Content-Type: text/calendar`
        with no method param. Gmail/Outlook need `method=REQUEST` to treat
        the part as a real invitation (Yes/No/Maybe + auto-add to calendar)
        rather than a plain attachment. The VCALENDAR body itself is
        rewritten in calendar.event._get_ics_file; this post-processes the
        MIME header to match.

        Same for `method=CANCEL`: the cancellation notices
        now carry a `METHOD:CANCEL` file, and RFC 6047 §2.4 wants the MIME
        parameter to say the same thing as the file.
        """
        msg = super().build_email(*args, **kwargs)
        try:
            for part in msg.walk():
                if part.get_content_type() != "text/calendar":
                    continue
                payload = part.get_payload(decode=True) or b""
                for method in ("REQUEST", "CANCEL"):
                    if b"METHOD:" + method.encode() in payload:
                        part.set_param("method", method)
                        break
        except Exception as e:  # noqa: BLE001 - a header never blocks the send
            _logger.warning("Failed to set method on calendar part: %s", e)
        return msg
