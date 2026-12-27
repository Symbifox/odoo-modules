import logging

from odoo import SUPERUSER_ID, api, fields, models
from odoo.exceptions import UserError

_logger = logging.getLogger(__name__)


class PrivacyContactPreference(models.Model):
    _name = "privacy.contact.preference"
    _description = "Contact preferences"
    _inherit = ["mail.thread"]
    _rec_name = "partner_id"

    partner_id = fields.Many2one(
        comodel_name="res.partner",
        string="Contact",
        required=True,
        ondelete="cascade",
        index=True,
    )

    # Communication preferences
    allow_service_email = fields.Boolean(
        string="Allow service emails",
        default=True,
        tracking=True,
        help="Allow essential service-related communications",
    )
    allow_marketing_email = fields.Boolean(
        string="Allow marketing emails",
        default=False,
        tracking=True,
        help="Allow promotional and marketing communications",
    )
    allow_phone = fields.Boolean(
        string="Allow phone calls",
        default=True,
        tracking=True,
        help="Allow contact by phone",
    )
    allow_sms = fields.Boolean(
        string="Allow SMS",
        default=False,
        tracking=True,
        help="Allow SMS text messages",
    )

    # Master override
    do_not_contact = fields.Boolean(
        string="Do Not Contact",
        default=False,
        tracking=True,
        help="Master switch to disable all contact (overrides the "
             "individual settings)",
    )

    # Preferences
    preferred_language = fields.Selection(
        selection=[
            ("fr_CA", "French (Canada)"),
            ("en_CA", "English (Canada)"),
            ("en_US", "English (United States)"),
        ],
        string="Preferred language",
        tracking=True,
    )
    preferred_contact_time = fields.Selection(
        selection=[
            ("morning", "Morning (8 a.m. to noon)"),
            ("afternoon", "Afternoon (noon to 5 p.m.)"),
            ("evening", "Evening (5 p.m. to 8 p.m.)"),
            ("anytime", "Anytime"),
        ],
        string="Preferred contact time",
        default="anytime",
    )

    # Opt-out tracking
    opt_out_reason = fields.Selection(
        selection=[
            ("too_frequent", "Too frequent"),
            ("not_relevant", "Not relevant"),
            ("privacy", "Privacy concerns"),
            ("other", "Other"),
        ],
        string="Unsubscribe reason",
        help="Reason why the contact unsubscribed from communications",
    )
    opt_out_date = fields.Date(
        string="Unsubscribe date",
    )
    # A preference record used to be created, with "marketing: no",
    # the moment the person OPENED the preference centre. Synchronising that default
    # with the mailing blacklist would unsubscribe people who never asked. The blacklist
    # now follows only a choice somebody actually made, dated here.
    marketing_choice_at = fields.Datetime(
        string="Marketing choice made on",
        readonly=True,
        copy=False,
        help="When the contact, or staff on their behalf, last chose whether to receive "
             "marketing emails. Empty: no choice was ever made, and the mailing blacklist "
             "is left alone.",
    )

    notes = fields.Text(string="Notes")

    company_id = fields.Many2one(
        comodel_name="res.company",
        string="Company",
        default=lambda self: self.env.company,
    )

    _sql_constraints = [
        (
            "partner_company_uniq",
            "unique(partner_id, company_id)",
            "Each contact can only have one preference record per company!",
        ),
    ]

    @api.onchange("do_not_contact")
    def _onchange_do_not_contact(self):
        if self.do_not_contact:
            self.opt_out_date = fields.Date.today()

    def action_opt_out_all(self):
        """Opt out from all communications."""
        self.write({
            "do_not_contact": True,
            "allow_marketing_email": False,
            "allow_phone": False,
            "allow_sms": False,
            "opt_out_date": fields.Date.today(),
        })
        return True

    def action_reset_preferences(self):
        """Reset to default preferences: the record goes back to "no choice was made".

        The reset wrote "marketing: no" through `write`, which dated it as
        a choice and put the address on the mailing blacklist. A reset by staff is not
        the person's word: it neither dates a choice nor touches the blacklist, which
        stays as it was. The change itself is in the history of the record (tracked
        fields).
        """
        super().write({
            "do_not_contact": False,
            "allow_service_email": True,
            "allow_marketing_email": False,
            "allow_phone": True,
            "allow_sms": False,
            "opt_out_reason": False,
            "opt_out_date": False,
            "marketing_choice_at": False,
        })
        return True

    # -------------------------------------------------------------------------
    # Marketing Blacklist Sync
    # -------------------------------------------------------------------------

    @api.model_create_multi
    def create(self, vals_list):
        """Create preferences; the blacklist follows only a choice that was made.

        A record created with "do not contact" or with "marketing: yes" carries a
        choice. A bare record, or one created with the default "marketing: no", does
        not: nobody said no.
        """
        now = fields.Datetime.now()
        for vals in vals_list:
            if 'marketing_choice_at' not in vals and (
                    vals.get('do_not_contact') or vals.get('allow_marketing_email')):
                vals['marketing_choice_at'] = now
        records = super().create(vals_list)
        if not self.env.context.get('skip_blacklist_sync'):
            records._sync_marketing_blacklist()
        return records

    def write(self, vals):
        """Update preferences; a marketing choice that is MADE is dated, then synced.

        Three ways a write carries a choice:

        * the value changes (staff ticks the box, the person unticks it);
        * the caller dates it (`marketing_choice_at` in `vals`): the preference centre
          does, when the person changes what the page SHOWED on a record that had no
          choice yet, even if the stored value stays the same;
        * the write says "no" again on a record whose dated choice already was "no"
: the address goes back on the blacklist if somebody took it off
          since, and nothing else happens.

        Saving anything else leaves the blacklist alone. `skip_blacklist_sync` only
        avoids a loop with `mail.blacklist`: it guards nothing.
        """
        if 'partner_id' in vals and not self.env.su and self.filtered(
                lambda p: p.partner_id.id != vals['partner_id']):
            # A portal account may write ITS preferences, and moved the
            # record onto somebody else's contact.
            raise UserError(self.env._(
                'The contact of a preference record cannot be changed. Create the '
                'preferences of the other contact instead.'))
        changed = self.filtered(lambda p: any(
            name in vals and bool(vals[name]) != p[name]
            for name in ('allow_marketing_email', 'do_not_contact')))
        dated = 'marketing_choice_at' in vals
        says_no = bool(vals.get('do_not_contact')) or (
            'allow_marketing_email' in vals and not vals['allow_marketing_email'])
        restated = self.browse()
        if says_no and not dated:
            restated = (self - changed).filtered(
                lambda p: p.marketing_choice_at and p._marketing_refused())
        result = super().write(vals)
        if changed and not dated:
            super(PrivacyContactPreference, changed).write(
                {'marketing_choice_at': fields.Datetime.now()})
        if not self.env.context.get('skip_blacklist_sync'):
            chosen = (self if dated and vals['marketing_choice_at'] else changed)
            chosen._sync_marketing_blacklist()
            (restated - chosen)._sync_marketing_blacklist(restated=True)
        return result

    def _marketing_refused(self):
        """Does this record say no to marketing emails?"""
        self.ensure_one()
        return bool(self.do_not_contact or not self.allow_marketing_email)

    def _sync_marketing_blacklist(self, restated=False):
        """Make the mailing blacklist follow the marketing choice of these contacts.

        Opting out (or "do not contact") puts the address on `mail.blacklist`, which
        every mass mailing reads; opting back in takes it off, unless a withdrawal or
        a refusal stands in the register (`_remove_from_blacklist`). A preference where
        no choice was ever made (`marketing_choice_at` empty) is skipped.

        `restated`: the same "no" said again. The address is put back if it is not on
        the blacklist; when it already is, nothing is replayed.

        Until 18.0.6.5.0 this method never ran: `self.env.get('mail.blacklist')` returned
        an EMPTY recordset, which `if not Blacklist` read as "model absent".
        It also tried to write `opt_out` on mailing contacts, a field that moved to the
        subscriptions; the mailing lists are left to their own bridge.
        """
        if 'mail.blacklist' not in self.env:
            return
        for pref in self:
            if not pref.marketing_choice_at:
                continue
            email = pref.partner_id.email_normalized
            if not email:
                continue
            if pref._marketing_refused():
                pref._add_to_blacklist(email, restated=restated)
            else:
                pref._remove_from_blacklist(email)

    def _add_to_blacklist(self, email, restated=False):
        """Add a normalised address to the global mailing blacklist.

        Through `mail.blacklist._add`: when the address is ALREADY there and the person
        is the one saying no (the preference centre), the register still hears it
. A "no" merely said again does not replay that.
        """
        Blacklist = self.env['mail.blacklist'].sudo()
        if restated and Blacklist.search_count([('email', '=', email)], limit=1):
            return
        Blacklist._add(email)

    def _remove_from_blacklist(self, email):
        """Take a normalised address off the global mailing blacklist, if nothing in the
        register says no.

        Ticking "marketing" again lifted the blacklist, whoever ticked
        (staff, or another contact sharing the address), while the register still held
        the person's withdrawal. A box is not a consent. When a withdrawal or a refusal
        of commercial messages is the latest word of ANY contact holding this address,
        the choice stays dated, the blacklist stays, and staff is asked to send a
        consent request.
        """
        existing = self.env['mail.blacklist'].sudo().search([('email', '=', email)], limit=1)
        if not existing:
            return
        refusals = self._privacy_standing_marketing_refusals(email)
        if refusals:
            self._privacy_flag_marketing_asked_again(refusals)
            return
        existing.write({'active': False})

    @api.model
    def _privacy_standing_marketing_refusals(self, email):
        """Consents to commercial messages whose withdrawal or refusal is the latest
        word of a contact holding this address (archived contacts and purposes read)."""
        Consent = self.env['privacy.consent'].sudo()
        purposes = self.env['privacy.purpose'].sudo().with_context(
            active_test=False).search([('commercial_messages', '=', True)])
        return Consent._privacy_standing_refusals(
            Consent._privacy_partners_at(email), purposes)

    def _privacy_flag_marketing_asked_again(self, refusals):
        """One to-do, on the consent that carries the latest "no": the person asked for
        commercial messages again, and that takes a consent."""
        self.ensure_one()
        own = refusals.filtered(lambda c: c.subject_partner_id == self.partner_id)
        consent = (own or refusals).sorted(
            lambda c: (c._privacy_decision_date(), c.id))[-1:]
        todo = self.env.ref('mail.mail_activity_data_todo', raise_if_not_found=False)
        user = consent._expiry_warning_user()
        summary = self.env._('Commercial messages asked again: send a consent request')
        if not todo or not user or self.env['mail.activity'].sudo().search_count([
                ('res_model', '=', 'privacy.consent'), ('res_id', '=', consent.id),
                ('activity_type_id', '=', todo.id), ('summary', '=', summary)], limit=1):
            return
        record = consent.with_user(SUPERUSER_ID) if self.env.user.share else consent
        record.activity_schedule(
            'mail.mail_activity_data_todo', summary=summary, user_id=user.id,
            note=self.env._(
                'The person asked for commercial messages again while a withdrawal is '
                'in the register: send them a consent request; the mailing blacklist '
                'was not lifted. (Asked on the contact preferences of %(person)s.)',
                person=self.partner_id.display_name))
