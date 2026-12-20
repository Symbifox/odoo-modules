"""Mark, recipient by recipient, the e-mails whose sender takes « (via company) ».

The sender's name is rewritten in ``ir.mail_server`` once Odoo has chosen the
final address; only this side knows the recipient and the author, so
it leaves the choice in a private header that ``ir.mail_server`` reads and
removes before the e-mail leaves.
"""
import logging

from odoo import models, tools

_logger = logging.getLogger(__name__)

VIA_HEADER = "X-BF-Sender-Via"


class MailMail(models.Model):
    _inherit = "mail.mail"

    def _prepare_outgoing_list(
            self, mail_server=False, recipients_follower_status=None):
        emails = super()._prepare_outgoing_list(
            mail_server=mail_server,
            recipients_follower_status=recipients_follower_status)
        try:
            # A savepoint: a failed read (e.g. code newer than the database
            # during an update) must not leave the transaction aborted.
            with self.env.cr.savepoint(flush=False):
                self._bf_mark_sender_via(emails)
        except Exception:
            # A display nicety must never stop an e-mail.
            _logger.exception("bf_mail_company_voice: sender « via » skipped")
        return emails

    def _bf_sender_via_in_use(self):
        """One query: does any company or internal user ask for « via » at all?"""
        # SQL reads the table, not the ORM cache: write pending values first.
        self.env["res.company"].flush_model(["bf_sender_display"])
        self.env["res.users"].flush_model(["bf_sender_display", "active", "share"])
        self.env.cr.execute("""
            SELECT 1 FROM res_company WHERE bf_sender_display = 'name_via'
            UNION ALL
            SELECT 1 FROM res_users WHERE bf_sender_display = 'name_via'
                                      AND active AND NOT share
            LIMIT 1""")
        return bool(self.env.cr.fetchone())

    def _bf_sender_is_a_person(self):
        """The sender is a person's name, given by a person who is the author.

        Left alone: a bare address (Odoo would show its local part), no author,
        a bot or the public user, a company or the contact of a company, a name
        that already says « via », a name that starts with a company's name (a
        team signature)."""
        pairs = tools.mail.email_split_tuples(self.email_from or "")
        if len(pairs) != 1:
            return False
        name = (pairs[0][0] or "").strip()
        if not name or "(via " in name.casefold():
            return False
        author = self.author_id.sudo()
        if not author:
            # An incoming e-mail from an unknown sender has no contact: the
            # name of its header is the person's.
            return self.message_type == "email" and not self._bf_name_is_a_company(name)
        if author.is_company:
            return False
        Message = self.env["mail.message"]
        if author.id in Message._bf_public_partner_ids():
            return False
        root = self.env.ref("base.partner_root", raise_if_not_found=False)
        if root and author == root:
            return False
        if author in self.env["res.company"].sudo().search([]).partner_id:
            return False
        return not self._bf_name_is_a_company(name)

    def _bf_name_is_a_company(self, name):
        """A bot's name, or a name that starts with a company's (the company
        itself, a team signature « Company, Support »)."""
        folded = name.casefold()
        if folded in self.env["mail.message"]._bf_automaton_names():
            return True
        names = self.env["res.company"].sudo().search([]).mapped("name")
        return any(folded.startswith(n.casefold()) for n in names if n)

    def _bf_mark_sender_via(self, emails):
        if self.model == "discuss.channel":
            return
        if "mailing_id" in self._fields and self.mailing_id:
            # A newsletter goes out under a chosen name, for no one in particular.
            return
        if not self._bf_sender_via_in_use() or not self._bf_sender_is_a_person():
            return
        company = self.env["mail.message"]._bf_voice_company(self.model, self.res_id)
        if not company:
            return
        Partner = self.env["res.partner"].sudo().with_context(active_test=False)
        for email in emails:
            mode = company.bf_sender_display
            # ``partner_id`` is a record in Odoo 18, an id in some overrides.
            partner = email.get("partner_id")
            if partner and not isinstance(partner, models.BaseModel):
                partner = Partner.browse(partner)
            if partner and len(partner) == 1:
                users = partner.sudo().with_context(active_test=False).user_ids
                users = users.filtered(lambda u: not u.share).sorted(
                    lambda u: not u.active)
                if users and users[0].bf_sender_display != "company":
                    mode = users[0].bf_sender_display
            if mode != "name_via":
                continue
            # The headers dict is shared by every recipient of the mail: copy it.
            headers = dict(email.get("headers") or {})
            headers[VIA_HEADER] = str(company.id)
            email["headers"] = headers
