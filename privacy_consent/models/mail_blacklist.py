import logging
import re

from odoo import api, fields, models, tools
from odoo.http import request

_logger = logging.getLogger(__name__)

#: The pages where a person asks THEMSELF that the mailings stop. A
#: blacklisting counts as "by the person" only when it happens inside an HTTP
#: request for one of these paths; anything else (another module, a server action, a
#: scheduled job, an RPC call, staff in the back office) is "nobody knows": the register
#: is left as it is and a to-do asks someone to look. The session alone says nothing: a
#: survey module blacklists under `sudo()` in a public session, and a portal account can
#: put somebody else's address on its own profile.
#:
#: This is the ONLY place where the list is written. Each entry is a regular expression
#: matched against the whole path of the request (the website removes a language prefix
#: before the route is served).
PERSON_UNSUBSCRIBE_PATHS = (
    # Mass mailing (Odoo): the link at the foot of a mailing...
    r"/mailing/\d+/unsubscribe",
    # ...its one-click form, posted by the mail client (List-Unsubscribe-Post)...
    r"/mailing/\d+/unsubscribe_oneclick",
    # ...the form of the confirmation page...
    r"/mailing/confirm_unsubscribe",
    # ...and the "block list" button of the unsubscribe page.
    r"/mailing/blocklist/add",
    # Address of the same link before Odoo 16. Odoo 18 only redirects it to the first
    # entry; it is listed for a database that would still serve it.
    r"/mail/mailing/\d+/unsubscribe",
    # The preference centre of this module (`controllers/portal.py`).
    r"/my/privacy/preferences/save",
)
_PERSON_UNSUBSCRIBE_RE = re.compile(r"(?:%s)/?" % "|".join(PERSON_UNSUBSCRIBE_PATHS))


class MailBlacklist(models.Model):
    """Keep the privacy register in step with the mailing blacklist.

    An address lands on the blacklist for three reasons, and only one is a decision of
    the person: (1) the person unsubscribes, on one of the pages listed in
    `PERSON_UNSUBSCRIBE_PATHS`; (2) staff or another module puts the address there;
    (3) the system does, after repeated bounces.

    * (1) is a withdrawal, for the person the gesture can be attributed to: a signed-in
      session speaks for its own contact only, a visitor for the address only when one
      single contact holds it. That contact's preference says "marketing: no", dated,
      and its consents to commercial messages still granted are withdrawn in the
      register, with a proof that carries what is known of the request.
    * Everything else is not known to be one. The register is left as it is, and
      whoever keeps it is asked to look at each consent to commercial messages still
      granted: writing "withdrawn" there would put in the person's mouth what they
      never said.

    Taking an address off the blacklist changes nothing: receiving marketing again is a
    choice the person makes, never a side effect.
    """

    _inherit = "mail.blacklist"

    @api.model_create_multi
    def create(self, vals_list):
        records = super().create(vals_list)
        records.filtered("active")._sync_privacy_preferences(blacklisted=True)
        return records

    def write(self, vals):
        newly = self.browse()
        if vals.get("active"):
            newly = self.filtered(lambda r: not r.active)
        result = super().write(vals)
        if newly:
            newly._sync_privacy_preferences(blacklisted=True)
        return result

    def _add(self, email, message=None):
        """A person who unsubscribes from an address ALREADY on the blacklist is heard.

        Staff, or bounces, had put the address there, and the consent was
        still granted. `_add` then changes nothing, so neither `create` nor `write`
        above runs, and the person's own unsubscribe was lost.
        """
        normalized = tools.email_normalize(email)
        already = bool(normalized) and bool(self.env["mail.blacklist"].sudo().search_count(
            [("email", "=", normalized)], limit=1))
        record = super()._add(email, message=message)
        if already and self._privacy_person_request() is not None:
            record._sync_privacy_preferences(blacklisted=True)
        return record

    @api.model
    def _privacy_person_request(self):
        """The HTTP request of a person asking that the mailings stop, or None.

        Judged on the page asked for (`PERSON_UNSUBSCRIBE_PATHS`), never on the session
        alone.
        """
        if not request:
            return None
        path = request.httprequest.path or ""
        return request if _PERSON_UNSUBSCRIBE_RE.fullmatch(path) else None

    def _sync_privacy_preferences(self, blacklisted=True):
        """Carry a blacklisting over to the preferences and to the register.

        Until 18.0.6.5.0 this method never ran: `self.env.get(...)` returned an EMPTY
        recordset, read as "model absent". It also matched addresses with `=ilike`,
        where an underscore is a wildcard: `a_b@x` would have matched `acb@x`.
        """
        if not blacklisted or "privacy.contact.preference" not in self.env:
            return
        person_request = self._privacy_person_request()
        Consent = self.env["privacy.consent"]
        for record in self:
            if not record.email:
                continue
            # Archived contacts included: they still hold their consents.
            partners = Consent._privacy_partners_at(record.email)
            if person_request is None:
                partners._privacy_flag_blacklisted_marketing_consents(record)
                continue
            # WHO made the gesture. A signed-in session speaks for its own contact, and
            # for nobody else who holds the address (a portal account sets its own
            # address freely). A visitor is "the person" only when one single contact
            # holds the address; with several, nobody knows which of them asked.
            session_uid = person_request.session.uid
            if session_uid:
                session_partner = self.env["res.users"].sudo().browse(
                    session_uid).partner_id
                theirs = partners & session_partner
                (partners - theirs)._privacy_flag_blacklisted_marketing_consents(record)
            elif len(partners) == 1:
                theirs = partners
            else:
                theirs = partners.browse()
                partners._privacy_flag_blacklisted_marketing_consents(record, shared=True)
            if theirs:
                self._privacy_note_marketing_refusal(theirs)
                theirs._privacy_withdraw_marketing_consents(person_request)

    @api.model
    def _privacy_note_marketing_refusal(self, partners):
        """These contacts unsubscribed themselves: their preference says "marketing: no",
        dated. The blacklist is already set: nothing is synchronised back."""
        Preference = self.env["privacy.contact.preference"].sudo().with_context(
            skip_blacklist_sync=True)
        refusal = {
            "allow_marketing_email": False,
            "opt_out_date": fields.Date.context_today(self),
            "marketing_choice_at": fields.Datetime.now(),
        }
        for partner in partners:
            prefs = Preference.search([("partner_id", "=", partner.id)])
            if prefs:
                # A record that already says no WITH a date keeps its date; one born
                # from the old page (no, undated) gets the date of this gesture.
                prefs.filtered(
                    lambda p: p.allow_marketing_email or not p.marketing_choice_at
                ).write(refusal)
            else:
                Preference.create(dict(refusal, partner_id=partner.id))
