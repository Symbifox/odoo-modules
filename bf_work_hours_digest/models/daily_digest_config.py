"""The section "My working time" in the daily digest.

🔴 Not an `include_*` switch on the template: the template is the
administrator's, and this section is turned on by the person alone. So the
decision to send (`_any_section_on`) is told about it here: a person whose
only section is their working time still receives their digest.
"""
import logging

from odoo import models

_logger = logging.getLogger(__name__)


class DailyDigestConfig(models.Model):
    _inherit = "daily.digest.config"

    def _any_section_on(self, user):
        return super()._any_section_on(user) or self.env["bf.work.digest"]._bf_on(user)

    @staticmethod
    def _splice_work_section(html, section):
        """In front of the marker, in a row of its own (a bare block is pushed out of the table)."""
        if not section or "<!-- Divider -->" not in html:
            return html
        block = f'<tr><td style="padding:0 24px 24px 24px;">{section}</td></tr>'
        return html.replace("<!-- Divider -->", block + "<!-- Divider -->", 1)

    def _generate_html(self, data, user):
        html = super()._generate_html(data, user)
        try:
            # The savepoint, not the try, is what matters: a failed query leaves the
            # transaction aborted, and the mail that follows would fail too.
            with self.env.cr.savepoint():
                section = self.env["bf.work.digest"]._bf_render(user)
        except Exception:  # noqa: BLE001 - a broken section never takes the digest with it
            _logger.exception("Working time section of the digest: not rendered for user %s", user.id)
            return html
        return self._splice_work_section(html, section)
