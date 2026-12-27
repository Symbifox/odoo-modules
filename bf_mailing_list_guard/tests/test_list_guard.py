"""Every refusal is paired with a witness that differs only by the guarded
condition and goes through. A refusal is caught WITHOUT assertRaises where the state
after it matters: assertRaises rolls back what its block wrote, so it cannot prove that
nothing was written before the refusal."""

from odoo.exceptions import UserError
from odoo.tests import TransactionCase, new_test_user, tagged
from odoo.tools import mute_logger

NO_LIST = "has no mailing list"
NO_CONDITION = "no condition on its mailing lists"
OUTSIDE = "recipients outside its mailing lists"


@tagged("post_install", "-at_install", "bf_mailing_list_guard")
class TestListGuard(TransactionCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        # The messages are asserted in their English source; fr_CA has its own test.
        # The guard speaks in its mailing's responsible user's language, as the core
        # sends in it: every mailing here belongs to an en_US user.
        cls.env["res.lang"]._activate_lang("en_US")
        cls.env["res.lang"]._activate_lang("fr_CA")
        cls.env = cls.env(context=dict(cls.env.context, lang="en_US"))
        cls.Mailing = cls.env["mailing.mailing"]
        cls.Contact = cls.env["mailing.contact"]
        cls.list_a = cls.env["mailing.list"].create({"name": "Garde A"})
        cls.list_b = cls.env["mailing.list"].create({"name": "Garde B"})
        cls.a1 = cls.Contact.create({"name": "A1", "email": "a1@garde.example.com",
                                     "list_ids": [(6, 0, cls.list_a.ids)]})
        cls.a2 = cls.Contact.create({"name": "A2", "email": "a2@garde.example.com",
                                     "list_ids": [(6, 0, cls.list_a.ids)]})
        cls.b1 = cls.Contact.create({"name": "B1", "email": "b1@garde.example.com",
                                     "list_ids": [(6, 0, cls.list_b.ids)]})
        cls.loose = cls.Contact.create({"name": "Hors liste",
                                        "email": "hors@garde.example.com"})
        cls.model_list = cls.env["ir.model"]._get("mailing.list")
        cls.model_contact = cls.env["ir.model"]._get("mailing.contact")
        cls.marketer = new_test_user(
            cls.env, login="garde_marketing", lang="en_US",
            groups="base.group_user,mass_mailing.group_mass_mailing_user")
        cls.owner = new_test_user(
            cls.env, login="garde_responsable", lang="en_US",
            groups="base.group_user,mass_mailing.group_mass_mailing_user")
        cls.owner_fr = new_test_user(
            cls.env, login="garde_responsable_fr", lang="fr_CA",
            groups="base.group_user,mass_mailing.group_mass_mailing_user")

    def _mailing(self, model=None, lists=None, **vals):
        values = {
            "subject": "Garde de liste",
            "body_html": "<p>Bonjour</p>",
            "mailing_model_id": (model or self.model_list).id,
            "contact_list_ids": [(6, 0, (self.list_a if lists is None else lists).ids)],
            "user_id": self.owner.id,
        }
        values.update(vals)
        return self.Mailing.create(values)

    def _refusal(self, method, *args, **kwargs):
        """Call and return the UserError, without the savepoint of assertRaises."""
        try:
            method(*args, **kwargs)
        except UserError as error:
            return str(error)
        self.fail(f"{method} was not refused")

    def _sent_to(self, mailing):
        """Contacts the mailing went to: a cancelled trace (opt-out) is not a send."""
        return self.env["mailing.trace"].search(
            [("mass_mailing_id", "=", mailing.id),
             ("trace_status", "!=", "cancel")]).mapped("res_id")

    # ------------------------------------------------------------------
    # Verdicts
    # ------------------------------------------------------------------

    def test_list_model_default_filter_passes(self):
        """Witness: the ordinary list mailing is queued and sent to its list only."""
        mailing = self._mailing()
        self.assertFalse(mailing._bf_list_guard_reason())
        mailing.action_put_in_queue()
        self.assertEqual(mailing.state, "in_queue")
        mailing._action_send_mail()
        self.assertEqual(sorted(self._sent_to(mailing)),
                         sorted((self.a1 | self.a2).ids))

    def test_contact_model_default_filter_is_refused(self):
        """The incident of 2026-12-10: the "Mailing Contact" model with lists ticked
        gets `is_blacklisted = False` as its whole filter."""
        mailing = self._mailing(model=self.model_contact)
        self.assertNotIn("list_ids", mailing.mailing_domain)
        message = self._refusal(mailing.action_put_in_queue)
        self.assertIn(NO_CONDITION, message)
        self.assertEqual(mailing.state, "draft")

    def test_contact_model_with_list_condition_passes(self):
        """Witness of the previous one: same model, a list condition written by hand."""
        mailing = self._mailing(model=self.model_contact)
        mailing.mailing_domain = repr([("list_ids", "in", self.list_a.ids)])
        mailing.action_put_in_queue()
        self.assertEqual(mailing.state, "in_queue")

    def test_rewriting_the_lists_wipes_the_condition(self):
        """The mechanism: on the contact model, writing the lists recomputes the
        filter to the core default and drops the hand-written condition."""
        mailing = self._mailing(model=self.model_contact)
        mailing.mailing_domain = repr([("list_ids", "in", self.list_a.ids)])
        self.assertFalse(mailing._bf_list_guard_reason())
        mailing.contact_list_ids = [(6, 0, self.list_a.ids)]
        self.assertIn(NO_CONDITION, mailing._bf_list_guard_reason())

    def test_no_list_is_refused(self):
        mailing = self._mailing(lists=self.env["mailing.list"])
        self.assertIn(NO_LIST, self._refusal(mailing.action_put_in_queue))
        self.assertEqual(mailing.state, "draft")

    def test_or_leaf_reaching_outside_is_refused(self):
        """A filter that names the list and opens anyway: the count decides."""
        mailing = self._mailing(model=self.model_contact)
        mailing.mailing_domain = repr(
            ["|", ("list_ids", "in", self.list_a.ids), ("id", "=", self.loose.id)])
        message = self._refusal(mailing.action_put_in_queue)
        self.assertIn(OUTSIDE, message)
        self.assertIn("1 of 3", message)

    def test_negated_list_leaf_is_refused(self):
        mailing = self._mailing(model=self.model_contact)
        mailing.mailing_domain = repr(
            ["!", ("list_ids", "in", self.list_a.ids),
             ("email", "ilike", "garde.example.com")])
        self.assertIn(OUTSIDE, mailing._bf_list_guard_reason())

    def test_filter_on_another_list_is_refused(self):
        """List model, filter widened by hand to a list the mailing does not carry."""
        mailing = self._mailing()
        both = (self.list_a | self.list_b).ids
        mailing.mailing_domain = repr([("list_ids", "in", both)])
        message = self._refusal(mailing.action_put_in_queue)
        self.assertIn("1 of 3", message)

    def test_narrower_filter_passes(self):
        """Witness: a filter that keeps part of the list is not "broader"."""
        mailing = self._mailing()
        mailing.mailing_domain = repr(
            [("list_ids", "in", self.list_a.ids), ("id", "=", self.a1.id)])
        mailing.action_put_in_queue()
        mailing._action_send_mail()
        self.assertEqual(self._sent_to(mailing), self.a1.ids)

    def test_subscription_leaf_counts_as_list_condition(self):
        mailing = self._mailing(model=self.model_contact)
        mailing.mailing_domain = repr(
            [("subscription_ids.list_id", "in", self.list_a.ids)])
        self.assertFalse(mailing._bf_list_guard_reason())

    def test_other_model_is_not_judged(self):
        """A mailing on contacts (res.partner) has no lists: the guard stays out."""
        mailing = self._mailing(model=self.env["ir.model"]._get("res.partner"),
                                lists=self.env["mailing.list"],
                                mailing_domain=repr(
                                    [("id", "=", self.env.user.partner_id.id)]))
        self.assertFalse(mailing._bf_list_guard_reason())
        mailing.action_put_in_queue()
        self.assertEqual(mailing.state, "in_queue")

    # ------------------------------------------------------------------
    # Doors
    # ------------------------------------------------------------------

    def test_send_refused_before_any_mail(self):
        """`_action_send_mail` reached directly (queue bypassed): nothing created."""
        mailing = self._mailing(model=self.model_contact)
        self.assertIn(NO_CONDITION, self._refusal(mailing._action_send_mail))
        self.assertFalse(self._sent_to(mailing))
        self.assertFalse(
            self.env["mail.mail"].search([("mailing_id", "=", mailing.id)]))
        self.assertNotEqual(mailing.state, "done")

    def test_rpc_send_with_recipients_outside_lists(self):
        """`action_send_mail(res_ids=…)` is public: the ids replace the filter."""
        mailing = self._mailing()
        message = self._refusal(mailing.action_send_mail, res_ids=[self.loose.id])
        self.assertIn("given for this send, 1 are not subscribed", message)
        self.assertFalse(self._sent_to(mailing))
        mailing.action_send_mail(res_ids=[self.a2.id])
        self.assertEqual(self._sent_to(mailing), self.a2.ids)

    def test_schedule_wizard_is_refused(self):
        mailing = self._mailing(model=self.model_contact)
        wizard = self.env["mailing.mailing.schedule.date"].create({
            "mass_mailing_id": mailing.id, "schedule_date": "2099-01-01 07:00:00"})
        self.assertIn(NO_CONDITION, self._refusal(wizard.action_schedule_date))
        self.assertEqual(mailing.state, "draft")
        self.assertFalse(mailing.schedule_date)

    def _failed_mail(self, mailing):
        return self.env["mail.mail"].create({
            "mailing_id": mailing.id, "state": "exception", "body_html": "<p>x</p>",
            "email_to": "a1@garde.example.com"})

    def test_retry_failed_is_refused_before_deleting_failures(self):
        """The core deletes the failed emails before it queues: refused first."""
        mailing = self._mailing(model=self.model_contact)
        failed = self._failed_mail(mailing)
        self.assertIn(NO_CONDITION, self._refusal(mailing.action_retry_failed))
        self.assertTrue(failed.exists())
        self.assertEqual(mailing.state, "draft")
        # Witness: the same retry on a bounded mailing deletes and queues.
        good = self._mailing()
        good_failed = self._failed_mail(good)
        good.action_retry_failed()
        self.assertFalse(good_failed.exists())
        self.assertEqual(good.state, "in_queue")

    def test_launch_refused_before_writing_the_schedule(self):
        mailing = self._mailing(model=self.model_contact)
        mailing.write({"schedule_type": "scheduled",
                       "schedule_date": "2099-01-01 07:00:00"})
        self.assertIn(NO_CONDITION, self._refusal(mailing.action_launch))
        self.assertEqual(mailing.schedule_type, "scheduled")
        self.assertEqual(mailing.state, "draft")

    def test_superuser_is_refused_too(self):
        mailing = self._mailing(model=self.model_contact)
        self.assertIn(NO_CONDITION, self._refusal(mailing.sudo().action_put_in_queue))
        self.assertIn(NO_CONDITION, self._refusal(mailing.sudo()._action_send_mail))

    def test_marketing_user_refused_and_witness(self):
        """An ordinary marketing user: refused on the bad one, the good one goes."""
        bad = self._mailing(model=self.model_contact).with_user(self.marketer)
        self.assertIn(NO_CONDITION, self._refusal(bad.action_launch))
        good = self._mailing().with_user(self.marketer)
        good.action_launch()
        self.assertEqual(good.state, "in_queue")

    # ------------------------------------------------------------------
    # Queue cron
    # ------------------------------------------------------------------

    def _queued(self, mailing):
        mailing.write({"state": "in_queue", "schedule_date": False})
        return mailing

    def test_cron_holds_the_refused_and_sends_the_rest(self):
        bad = self._queued(self._mailing(model=self.model_contact,
                                         user_id=self.marketer.id))
        good = self._queued(self._mailing())
        self.Mailing._process_mass_mailing_queue()
        self.assertEqual(bad.state, "draft")
        self.assertFalse(self._sent_to(bad))
        self.assertTrue(any(NO_CONDITION in (m.body or "") for m in bad.message_ids))
        activity = bad.activity_ids
        self.assertEqual(activity.user_id, self.marketer)
        self.assertIn(NO_CONDITION, activity.note)
        self.assertEqual(good.state, "done")
        self.assertEqual(sorted(self._sent_to(good)), sorted((self.a1 | self.a2).ids))

    def test_cron_unreadable_filter_is_held_without_failing(self):
        """A filter that fails in SQL holds its mailing; the cron's transaction stays
        usable and the next mailing goes."""
        bad = self._queued(self._mailing())
        bad.mailing_domain = repr([("list_ids", "in", self.list_a.ids),
                                   ("id", "=", "x")])
        good = self._queued(self._mailing())
        with mute_logger("odoo.sql_db"):
            self.Mailing._process_mass_mailing_queue()
        self.assertEqual(bad.state, "draft")
        self.assertTrue(any("could not be checked" in (m.body or "")
                            for m in bad.message_ids))
        self.assertEqual(good.state, "done")

    def test_cron_future_mailing_left_alone(self):
        """Not due yet: the cron neither judges nor holds it (put_in_queue did)."""
        later = self._mailing(model=self.model_contact)
        later.write({"state": "in_queue", "schedule_date": "2099-01-01 07:00:00"})
        self.Mailing._process_mass_mailing_queue()
        self.assertEqual(later.state, "in_queue")

    def test_refusal_reads_in_the_responsible_users_language(self):
        """The catalogue is loaded, and the refusal speaks the language of the
        mailing's responsible user, whoever presses the button."""
        mailing = self._mailing(model=self.model_contact, user_id=self.owner_fr.id)
        message = self._refusal(mailing.action_put_in_queue)
        self.assertIn("aucune condition sur ses listes", message)

    # ------------------------------------------------------------------
    # Relecture adverse du 2026-12-16
    # ------------------------------------------------------------------

    def test_empty_res_ids_fall_back_on_the_filter(self):
        """B1: the core reads `res_ids or <filter>`; an empty list must not pass
        the guard as "no recipient" and then send to the whole filter."""
        mailing = self._mailing(model=self.model_contact)
        self.assertIn(NO_CONDITION,
                      self._refusal(mailing.action_send_mail, res_ids=[]))
        self.assertIn(NO_CONDITION,
                      self._refusal(mailing._action_send_mail, res_ids=[]))
        self.assertFalse(self._sent_to(mailing))

    def test_contact_model_counts_the_unsubscribed_as_outside(self):
        """C1: on the contact model the core keeps the unsubscribed (no
        `_mailing_get_opt_out_list`): they count as outside the lists."""
        self.a1.subscription_ids.filtered(
            lambda sub: sub.list_id == self.list_a).opt_out = True
        mailing = self._mailing(model=self.model_contact)
        mailing.mailing_domain = repr([("list_ids", "in", self.list_a.ids)])
        # The core gap the guard covers: no opt-out list on this model.
        self.assertFalse(mailing._get_opt_out_list())
        message = self._refusal(mailing.action_put_in_queue)
        self.assertIn("or unsubscribed from them: 1 of 2", message)

    def test_list_model_unsubscribed_are_dropped_by_the_core(self):
        """Witness of C1: on the list model the same unsubscription does not refuse,
        and the core leaves the unsubscribed contact out."""
        self.a1.subscription_ids.filtered(
            lambda sub: sub.list_id == self.list_a).opt_out = True
        mailing = self._mailing()
        self.assertIn("a1@garde.example.com", mailing._get_opt_out_list())
        self.assertFalse(mailing._bf_list_guard_reason())
        mailing._action_send_mail()
        self.assertNotIn(self.a1.id, self._sent_to(mailing))
        self.assertIn(self.a2.id, self._sent_to(mailing))

    def test_judged_in_the_language_the_core_sends_in(self):
        """C2: a filter on a translated field selects nobody in the caller's
        language and someone in the responsible user's: judged like the send."""
        germany = self.env.ref("base.de")
        self.loose.country_id = germany
        name_fr = germany.with_context(lang="fr_CA").name
        self.assertNotEqual(name_fr, germany.with_context(lang="en_US").name)
        leaf = ("country_id.name", "=", name_fr)
        self.assertFalse(self.Contact.with_context(lang="en_US").search_count([leaf]))
        mailing = self._mailing(model=self.model_contact, user_id=self.owner_fr.id)
        mailing.mailing_domain = repr(
            ["|", ("list_ids", "in", self.list_a.ids), leaf])
        message = self._refusal(
            mailing.with_context(lang="en_US").action_put_in_queue)
        self.assertIn("1 sur 3", message)

    def test_unreadable_filter_is_named(self):
        mailing = self._mailing()
        mailing.mailing_domain = "[('list_ids', 'in'"
        self.assertIn("cannot be read", self._refusal(mailing.action_put_in_queue))

    def test_record_rule_does_not_hide_a_contact_outside(self):
        """The count is a superuser's: a rule that hides the outside contact from
        the marketer must not let the marketer queue what the cron will send."""
        self.env["ir.rule"].create({
            "name": "garde : cacher le contact hors liste",
            "model_id": self.env["ir.model"]._get("mailing.contact").id,
            "groups": [(4, self.env.ref("mass_mailing.group_mass_mailing_user").id)],
            "domain_force": repr([("id", "!=", self.loose.id)]),
        })
        mailing = self._mailing(model=self.model_contact, user_id=self.marketer.id)
        mailing.mailing_domain = repr(
            ["|", ("list_ids", "in", self.list_a.ids), ("id", "=", self.loose.id)])
        as_marketer = mailing.with_user(self.marketer)
        self.assertFalse(as_marketer.env["mailing.contact"].search_count(
            [("id", "=", self.loose.id)]))
        self.assertIn("1 of 3", self._refusal(as_marketer.action_launch))

    # ------------------------------------------------------------------
    # Relecture adverse, 2e tour : les tâches planifiées retiennent, ne lèvent pas
    # ------------------------------------------------------------------

    def test_door_holds_under_a_sending_cron(self):
        """A2: the last door, reached under a sending cron, holds the mailing to
        draft instead of raising (the run would roll back and fail forever)."""
        from odoo.addons.bf_mailing_list_guard.models.mailing_mailing import _holding
        mailing = self._mailing(model=self.model_contact)
        mailing.state = "sending"
        with _holding():
            mailing._action_send_mail()
        self.assertEqual(mailing.state, "draft")
        self.assertFalse(self._sent_to(mailing))
        self.assertTrue(any(NO_CONDITION in (m.body or "")
                            for m in mailing.message_ids))
        # Witness, same mode: a bounded mailing goes.
        good = self._mailing()
        with _holding():
            good._action_send_mail()
        self.assertEqual(sorted(self._sent_to(good)), sorted((self.a1 | self.a2).ids))

    def test_ab_winner_held_by_the_ab_cron(self):
        """A1: the winner is a copy launched by the A/B cron. Its filter is copied
        (measured: an untouched bounded variant gives a winner in queue); a filter
        widened after the test was sent makes the winner refused, and the cron holds
        it to draft instead of failing at every run."""
        campaign = self.env["utm.campaign"].create({
            "name": "Garde A/B",
            "ab_testing_winner_selection": "opened_ratio",
            "ab_testing_schedule_datetime": "2000-01-01 00:00:00",
        })
        variant = self._mailing(model=self.model_contact, campaign_id=campaign.id,
                                ab_testing_enabled=True, ab_testing_pc=50)
        variant.mailing_domain = repr([("list_ids", "in", self.list_a.ids)])
        self.assertFalse(variant._bf_list_guard_reason())
        variant.state = "done"
        variant.mailing_domain = repr([("is_blacklisted", "=", False)])
        # The mailing writes its own A/B settings back on the campaign: set them last.
        campaign.write({"ab_testing_winner_selection": "opened_ratio",
                        "ab_testing_schedule_datetime": "2000-01-01 00:00:00"})
        self.env["utm.campaign"]._cron_process_mass_mailing_ab_testing()
        winner = campaign.ab_testing_winner_mailing_id
        self.assertTrue(winner)
        self.assertNotEqual(winner, variant)
        self.assertEqual(winner.state, "draft")
        self.assertTrue(any(NO_CONDITION in (m.body or "") for m in winner.message_ids))

    def test_queue_holds_what_changes_after_its_pre_pass(self):
        """A2/A3: a mailing that passes the pre-pass and is refused at the door in
        the same run (context after `state` is written, a contact created meanwhile)
        is held; the run does not fail and the next mailing goes."""
        from unittest.mock import patch

        cls = type(self.Mailing)
        original = cls._bf_list_guard_reason
        bad = self._queued(self._mailing(model=self.model_contact))
        good = self._queued(self._mailing())
        seen = []

        def pre_pass_misses_it(mailing, res_ids=None):
            if mailing == bad and not seen:
                seen.append(mailing)
                return False
            return original(mailing, res_ids=res_ids)

        with patch.object(cls, "_bf_list_guard_reason", autospec=True,
                          side_effect=pre_pass_misses_it):
            self.Mailing._process_mass_mailing_queue()
        self.assertTrue(seen)
        self.assertEqual(bad.state, "draft")
        self.assertFalse(self._sent_to(bad))
        self.assertEqual(good.state, "done")
