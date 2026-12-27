"""Refuse a mailing to mailing contacts that is not bounded by its lists.

On 2026-12-10, mailings 21 and 22 targeted the "Mailing Contact" model directly. For
that model the core default filter (`_get_default_mailing_domain`) is only
`is_blacklisted = False`: `mailing.contact` has no `_mailing_get_default_domain`, only
`mailing.list` does. Any recompute of `mailing_domain` (lists, type, model or saved
filter changed) therefore wipes a hand-written list condition, and the ticked lists
bound nothing. Both mailings left for 333 contacts instead of 37 and 2.

The same model has a second gap: `_mailing_get_opt_out_list` also lives on
`mailing.list` only, so a contact who unsubscribed from a list still receives a
"Mailing Contact" mailing filtered on that list. For that model an unsubscribed
contact therefore counts as outside the lists.

The verdict is taken BEFORE any write, at every door a send goes through: the buttons
(`action_launch`, `action_put_in_queue`, `action_retry_failed`, the schedule wizard),
`action_send_mail` / `_action_send_mail` (RPC, A/B winner, queue), and the queue cron,
which holds a refused mailing back to draft instead of raising: one exception there
would roll back the whole run, block every other queued mailing, and after repeated
failures Odoo deactivates the cron itself.

Under the two crons that send (the queue, and the A/B test winner), a refusal must not
raise: it would roll the whole run back and fail again at every run. There the guard
holds the mailing back to draft, with a note and an activity, at whichever door it
reaches. That mode is a `ContextVar` set by the crons' own overrides, never a context
key: an RPC caller cannot turn it on, and it only changes HOW a refusal shows.

It is judged in the context the core sends in (the mailing's responsible user, see
`_action_send_mail`): a filter on a translated field must select, for the guard, the
contacts it will select at the send.
"""

import logging
from ast import literal_eval
from contextlib import contextmanager
from contextvars import ContextVar

from odoo import _, api, fields, models
from odoo.exceptions import UserError
from odoo.osv import expression

_logger = logging.getLogger(__name__)

# The first segment of a leaf that bounds recipients by their lists.
LIST_FIELDS = ("list_ids", "subscription_ids")
# The filter is quoted in the refusal; a long one is cut, not dropped.
DOMAIN_QUOTE_MAX = 300
# True while a cron that sends runs in this thread: refusals hold instead of raising.
_HOLD_INSTEAD_OF_RAISE = ContextVar("bf_mailing_list_guard_hold", default=False)


@contextmanager
def _holding():
    token = _HOLD_INSTEAD_OF_RAISE.set(True)
    try:
        yield
    finally:
        _HOLD_INSTEAD_OF_RAISE.reset(token)


class MailingMailing(models.Model):
    _inherit = "mailing.mailing"

    # ------------------------------------------------------------------
    # Verdict
    # ------------------------------------------------------------------

    @api.model
    def _bf_list_guard_has_list_condition(self, domain):
        """True when a leaf of the domain reads the contact's lists. Negated or
        OR-ed leaves still count here: the recipient count decides those."""
        for leaf in domain:
            if (isinstance(leaf, (list, tuple)) and len(leaf) == 3
                    and isinstance(leaf[0], str)
                    and leaf[0].split(".", 1)[0] in LIST_FIELDS):
                return True
        return False

    def _bf_list_guard_quote(self):
        domain = self.mailing_domain or ""
        if len(domain) > DOMAIN_QUOTE_MAX:
            domain = domain[:DOMAIN_QUOTE_MAX] + "…"
        return domain

    def _bf_list_guard_send_context(self):
        """This mailing in the context the core sends it in (`_action_send_mail`,
        `_process_mass_mailing_queue`). The queue's pre-pass judges before the core
        writes `state`, which may change `write_uid`: the door in holding mode judges
        again after."""
        self.ensure_one()
        context_user = self.user_id or self.write_uid or self.env.user
        return self.with_context(
            **self.env["res.users"].with_user(context_user).context_get())

    def _bf_list_guard_reason(self, res_ids=None):
        """Why this mailing must not be sent, or False.

        `res_ids`, when the caller gives some, are the recipients: the core then
        ignores the filter, so only their membership is judged. An empty list is no
        list: the core falls back on the filter (`res_ids or ...`), and so do we."""
        self.ensure_one()
        if self.mailing_model_real != "mailing.contact":
            return False
        mailing = self._bf_list_guard_send_context()
        return mailing._bf_list_guard_judge(list(res_ids) if res_ids else None)

    def _bf_list_guard_judge(self, res_ids):
        lists = self.contact_list_ids
        if not lists:
            return _(
                'The mailing "%(mailing)s" was not sent: it targets mailing contacts '
                "but has no mailing list.",
                mailing=self.display_name,
            )
        list_names = ", ".join(lists.mapped("name"))
        if res_ids is None:
            try:
                literal_eval(self.mailing_domain or "")
            except Exception:  # noqa: BLE001 - the core reads it as "no recipient"
                return _(
                    'The mailing "%(mailing)s" was not sent: its recipient filter '
                    "cannot be read. Filter: %(domain)s",
                    mailing=self.display_name, domain=self._bf_list_guard_quote(),
                )
            domain = self._get_recipients_domain()
            if not self._bf_list_guard_has_list_condition(domain):
                return _(
                    'The mailing "%(mailing)s" was not sent: its recipient filter has '
                    "no condition on its mailing lists (%(lists)s). Filter: %(domain)s",
                    mailing=self.display_name, lists=list_names,
                    domain=self._bf_list_guard_quote(),
                )
        else:
            domain = [("id", "in", res_ids)]
        # On the list model the core drops the unsubscribed itself
        # (`_mailing_get_opt_out_list`); on the contact model nothing does.
        by_contact = self.mailing_model_name == "mailing.contact"
        subscribed = [("list_id", "in", lists.ids)]
        if by_contact:
            subscribed.append(("opt_out", "=", False))
        members_domain = [("subscription_ids", "any", subscribed)]
        # Superuser count: a record rule must not hide a contact outside the lists
        # from a user whose mailing the cron, as superuser, will send.
        contacts = self.env["mailing.contact"].sudo()
        outside = contacts.search_count(
            expression.AND([domain, ["!"] + members_domain]))
        if not outside:
            return False
        values = {
            "mailing": self.display_name,
            "outside": outside,
            "total": contacts.search_count(domain),
            "lists": list_names,
            "members": contacts.search_count(members_domain),
            "domain": self._bf_list_guard_quote(),
        }
        if res_ids is not None:
            return _(
                'The mailing "%(mailing)s" was not sent: of the %(total)s recipients '
                "given for this send, %(outside)s are not subscribed to its mailing "
                "lists (%(lists)s).",
                **values,
            )
        if by_contact:
            return _(
                'The mailing "%(mailing)s" was not sent: recipients outside its '
                "mailing lists or unsubscribed from them: %(outside)s of %(total)s "
                "(lists: %(lists)s, %(members)s subscribed contacts). "
                "Filter: %(domain)s",
                **values,
            )
        return _(
            'The mailing "%(mailing)s" was not sent: recipients outside its '
            "mailing lists: %(outside)s of %(total)s (lists: %(lists)s, "
            "%(members)s contacts). Filter: %(domain)s",
            **values,
        )

    def _bf_list_guard_check(self, res_ids=None):
        """Raise on the first refused mailing; under a sending cron, hold every
        refused one instead and return the mailings that may go on."""
        allowed = self.browse()
        for mailing in self:
            reason = mailing._bf_list_guard_reason(res_ids=res_ids)
            if not reason:
                allowed |= mailing
            elif _HOLD_INSTEAD_OF_RAISE.get():
                mailing._bf_list_guard_hold(reason)
            else:
                _logger.warning("bf_mailing_list_guard: mailing %s refused: %s",
                                mailing.id, reason)
                raise UserError(reason)
        return allowed

    # ------------------------------------------------------------------
    # Doors: each one judges before the core writes anything
    # ------------------------------------------------------------------

    def action_launch(self):
        allowed = self._bf_list_guard_check()
        return super(MailingMailing, allowed).action_launch() if allowed else True

    def action_put_in_queue(self):
        allowed = self._bf_list_guard_check()
        return super(MailingMailing, allowed).action_put_in_queue() if allowed else None

    def action_retry_failed(self):
        # Before the core deletes the failed emails and their traces.
        allowed = self._bf_list_guard_check()
        return super(MailingMailing, allowed).action_retry_failed() if allowed else None

    def action_send_mail(self, res_ids=None):
        allowed = self._bf_list_guard_check(res_ids=res_ids)
        if not allowed:
            return True
        return super(MailingMailing, allowed).action_send_mail(res_ids=res_ids)

    def _action_send_mail(self, res_ids=None):
        allowed = self._bf_list_guard_check(res_ids=res_ids)
        if not allowed:
            return True
        return super(MailingMailing, allowed)._action_send_mail(res_ids=res_ids)

    @api.model
    def _process_mass_mailing_queue(self):
        """Hold the refused mailings back to draft, then let the core run the queue.
        Same selection as the core, so a held mailing is never picked up."""
        due = self.search([
            ("state", "in", ("in_queue", "sending")),
            "|", ("schedule_date", "<", fields.Datetime.now()),
            ("schedule_date", "=", False),
        ])
        for mailing in due:
            try:
                # A filter that fails in SQL: keep the cron's transaction usable.
                with self.env.cr.savepoint():
                    reason = mailing._bf_list_guard_reason()
            except Exception as exc:  # noqa: BLE001 - any failure holds the mailing
                reason = _(
                    'The mailing "%(mailing)s" was not sent: its recipients could not '
                    "be checked against its mailing lists (%(error)s).",
                    mailing=mailing.display_name, error=exc,
                )
            if reason:
                mailing._bf_list_guard_hold(reason)
        # The pre-pass names the reason early; the doors, in holding mode, catch what
        # changes after it (judging context once `state` is written, a mailing that
        # falls due meanwhile, a contact created meanwhile).
        with _holding():
            return super()._process_mass_mailing_queue()

    def _bf_list_guard_hold(self, reason):
        self.ensure_one()
        _logger.warning("bf_mailing_list_guard: mailing %s held back to draft: %s",
                        self.id, reason)
        self.write({"state": "draft"})
        self.message_post(body=reason, subtype_xmlid="mail.mt_note")
        user = self.user_id
        if user and user.active:
            mailing = self.with_context(lang=user.lang or self.env.lang)
            mailing.activity_schedule(
                "mail.mail_activity_data_todo",
                user_id=user.id,
                summary=mailing.env._("Mailing held back by the list guard"),
                note=reason,
            )


class MailingMailingScheduleDate(models.TransientModel):
    _inherit = "mailing.mailing.schedule.date"

    def action_schedule_date(self):
        # Before the core writes the schedule on the mailing.
        self.mass_mailing_id._bf_list_guard_check()
        return super().action_schedule_date()


class UtmCampaign(models.Model):
    _inherit = "utm.campaign"

    @api.model
    def _cron_process_mass_mailing_ab_testing(self):
        """The winner is a copy launched by the cron (`action_select_as_winner`): a
        refused winner is held to draft, the other campaigns go on."""
        with _holding():
            return super()._cron_process_mass_mailing_ab_testing()
