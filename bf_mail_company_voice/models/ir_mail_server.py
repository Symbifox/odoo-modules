"""« Jane Doe (via Company) » on the e-mails the system relays for a person.

Only the display name changes, and only when the final From address is a
company's or the notification address: the address (case included), the
envelope, SPF, DKIM and DMARC are untouched. Replies keep going to the
Reply-To Odoo set (the record's thread). ``mail.mail`` decides who gets it
(recipient's preference, company's setting, a person as author) and leaves
the company that speaks in a private header.
"""
import logging

from odoo import models, tools

from .mail_mail import VIA_HEADER

_logger = logging.getLogger(__name__)


class IrMailServer(models.Model):
    _inherit = "ir.mail_server"

    def _prepare_email_message(self, message, smtp_session):
        company_id = message[VIA_HEADER]
        if company_id is not None:
            # Private marker: it never leaves the server.
            del message[VIA_HEADER]
        smtp_from, smtp_to_list, message = super()._prepare_email_message(
            message, smtp_session)
        if company_id:
            try:
                self._bf_sender_via(message, company_id)
            except Exception:
                _logger.exception("bf_mail_company_voice: sender « via » skipped")
        return smtp_from, smtp_to_list, message

    def _bf_relaying_company(self, address, voice_company):
        """The company whose address relays: the one that owns ``address``, or
        the company that speaks when ``address`` is the notification address."""
        Company = self.env["res.company"].sudo()
        owners = Company.search([("email", "!=", False)]).filtered(
            lambda c: tools.email_normalize(c.email) == address)
        if len(owners) == 1:
            return owners
        if owners:
            # Several companies share the address: the one that speaks, or none.
            return owners & voice_company
        notifications = tools.email_normalize(
            self.env.context.get("domain_notifications_email")
            or self._get_default_from_address() or "")
        if notifications and address == notifications:
            # The companies of the alias domain that sends from this address,
            # then the one that speaks.
            by_domain = Company.search([("alias_domain_id", "!=", False)]).filtered(
                lambda c: tools.email_normalize(
                    c.alias_domain_id.default_from_email) == address)
            if len(by_domain) == 1:
                return by_domain
            return (by_domain & voice_company) if by_domain else voice_company
        # The person's own address (a server of their own): not relayed.
        return Company

    def _bf_sender_via(self, message, company_id):
        company_id = str(company_id).strip()
        if not company_id.isdigit():
            return
        voice = self.env["res.company"].sudo().browse(int(company_id)).exists()
        pairs = tools.mail.email_split_tuples(message["From"] or "")
        if not voice or len(pairs) != 1:
            return
        name, raw_address = (pairs[0][0] or "").strip(), pairs[0][1]
        address = tools.email_normalize(raw_address)
        if not name or not address or "(via " in name.casefold():
            return
        company = self._bf_relaying_company(address, voice)
        if len(company) != 1 or not company.name:
            return
        message.replace_header(
            "From", tools.formataddr((f"{name} (via {company.name})", raw_address)))
