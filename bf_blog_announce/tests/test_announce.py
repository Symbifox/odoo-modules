from datetime import timedelta

from odoo import fields
from odoo.exceptions import AccessError
from odoo.tests import tagged

from odoo.addons.bf_blog_announce.hooks import post_init_hook

from odoo.addons.mail.tests.common import MailCase
from odoo.tests.common import TransactionCase


@tagged("post_install", "-at_install")
class TestBlogAnnounce(MailCase, TransactionCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        env = cls.env(context=dict(cls.env.context, tracking_disable=True))
        cls.env = env
        cls.website = env["website"].search([], limit=1)
        cls.lang = env["res.lang"]._activate_lang("fr_CA")
        cls.blog = env["blog.blog"].create({"name": "Blogue annoncé", "website_id": cls.website.id})
        cls.other_blog = env["blog.blog"].create({"name": "Autre blogue", "website_id": cls.website.id})
        cls.template = env["mail.template"].create({
            "name": "Annonce (essai)",
            "model_id": env["ir.model"]._get_id("blog.post"),
            "subject": "{{ object.name }} — essai",
            "email_from": '"Essai" <nouvelles@example.com>',
            "body_html": (
                '<div><p class="titre" t-out="object.name"/>'
                '<p t-if="ctx.get(\'unfollow_url\')" class="lien">'
                '<a t-att-href="ctx[\'unfollow_url\']">Se désinscrire</a></p></div>'
            ),
            "auto_delete": False,
        })
        cls.purpose = env["privacy.purpose"].create({"name": "Infolettre (essai)", "code": "ESSAI_ANNONCE"})
        Partner = env["res.partner"]
        cls.p_consent = Partner.create({"name": "Consent One", "email": "one@example.com"})
        cls.p_consent_list = Partner.create({"name": "Consent And List", "email": "both@example.com"})
        cls.p_refused = Partner.create({"name": "Refused", "email": "refused@example.com"})
        cls.p_expired = Partner.create({"name": "Expired", "email": "expired@example.com"})
        cls.p_copy = Partner.create({"name": "Internal Copy", "email": "copy@example.com"})
        Consent = env["privacy.consent"]
        now = fields.Datetime.now()
        cls.c_one = Consent.create({"subject_partner_id": cls.p_consent.id, "purpose_id": cls.purpose.id,
                                    "status": "granted"})
        cls.c_both = Consent.create({"subject_partner_id": cls.p_consent_list.id, "purpose_id": cls.purpose.id,
                                     "status": "granted", "expires_at": now + timedelta(days=30)})
        Consent.create({"subject_partner_id": cls.p_refused.id, "purpose_id": cls.purpose.id,
                        "status": "refused"})
        Consent.create({"subject_partner_id": cls.p_expired.id, "purpose_id": cls.purpose.id,
                        "status": "granted", "expires_at": now - timedelta(days=1)})
        cls.mlist = env["mailing.list"].create({"name": "Abonnés (essai)"})
        Contact = env["mailing.contact"]
        cls.k_active = Contact.create({"name": "List Only", "email": "list@example.com",
                                       "list_ids": [(4, cls.mlist.id)]})
        cls.k_both = Contact.create({"name": "Both", "email": "BOTH@example.com",
                                     "list_ids": [(4, cls.mlist.id)]})
        cls.k_out = Contact.create({"name": "Opted Out", "email": "out@example.com",
                                    "list_ids": [(4, cls.mlist.id)]})
        env["mailing.subscription"].search([("contact_id", "=", cls.k_out.id)]).opt_out = True
        cls.ICP = env["ir.config_parameter"].sudo()
        cls.Post = env["blog.post"]

    def setUp(self):
        super().setUp()
        # Nothing ever leaves the test, whatever path a mail takes.
        self._init_mail_gateway()
        self.patch(type(self.env["ir.mail_server"]), "connect", lambda *a, **k: None)
        self.Post._bf_announce_activate({
            "blog_ids": [self.blog.id],
            "website_ids": [self.website.id],
            "template_id": self.template.id,
            "purpose_id": self.purpose.id,
            "list_ids": [self.mlist.id],
            "copy_partner_ids": [self.p_copy.id],
            "lang": "fr_CA",
        })

    # helpers ---------------------------------------------------------

    def _post(self, blog=None, **vals):
        return self.Post.create({"name": vals.pop("name", "Nouvel article"),
                                 "blog_id": (blog or self.blog).id, **vals})

    def _announce_mails(self, post):
        return self.env["mail.mail"].sudo().search([("model", "=", "blog.post"), ("res_id", "=", post.id)])

    def _mailings(self):
        return self.env["mailing.mailing"].sudo().search([("contact_list_ids", "in", self.mlist.ids)])

    def _run(self):
        self.Post._cron_bf_announce()

    # what is sent ----------------------------------------------------

    def test_publish_announces_once_to_each_audience(self):
        post = self._post()
        self._run()
        self.assertFalse(post.bf_announce_state, "a draft is not announced")
        post.is_published = True
        self._run()
        self.assertEqual(post.bf_announce_state, "sent")
        mails = self._announce_mails(post)
        self.assertEqual(sorted(mails.recipient_ids.mapped("email")),
                         ["both@example.com", "copy@example.com", "one@example.com"])
        self.assertEqual(len(mails), 3, "one mail per consent holder, plus the internal copy")
        self.assertFalse(any(mails.mapped("email_to")), "email_to would send a second copy")
        self.assertEqual(set(mails.mapped("state")), {"outgoing"}, "queued, never sent inline")
        self.assertEqual(post.bf_announce_mail_count, 3)

        mailing = post.bf_announce_mailing_id
        self.assertTrue(mailing)
        self.assertEqual(mailing.state, "in_queue")
        self.assertEqual(mailing.subject, "Nouvel article — essai")
        recipients = self.env["mailing.contact"].browse(mailing._get_recipients())
        self.assertIn(self.k_active, recipients)
        self.assertNotIn(self.k_both, recipients, "already reached through a consent")

    def test_consent_mail_sends_one_message_with_its_consent_link(self):
        self.env.cr.execute("UPDATE privacy_consent SET access_token_expires_at = %s WHERE id = %s",
                            [fields.Datetime.now() + timedelta(days=1), self.c_one.id])
        self.c_one.invalidate_recordset()
        before = self.c_one.access_token_expires_at
        post = self._post(is_published=True)
        self._run()
        mail = self._announce_mails(post).filtered(lambda m: m.recipient_ids == self.p_consent)
        self.assertEqual(len(mail), 1)
        with self.mock_mail_gateway():
            mail.send()
        sent = [m for m in self._mails if "one@example.com" in " ".join(m["email_to"])]
        self.assertEqual(len(sent), 1, "exactly one message to the consent holder")
        self.assertEqual(len(self._mails), 1)
        self.assertIn(f"/privacy/consent/{self.c_one.id}/{self.c_one.access_token}", sent[0]["body"])
        self.assertGreater(self.c_one.access_token_expires_at, before + timedelta(days=30),
                           "sending the link extends it")

    def test_internal_copy_has_no_unsubscribe_link(self):
        post = self._post(is_published=True)
        self._run()
        mail = self._announce_mails(post).filtered(lambda m: m.recipient_ids == self.p_copy)
        self.assertEqual(len(mail), 1)
        self.assertNotIn('class="lien"', mail.body_html)

    def test_mailing_reaches_active_subscribers_with_their_own_unsubscribe_link(self):
        post = self._post(is_published=True)
        self._run()
        mailing = post.bf_announce_mailing_id
        with self.mock_mail_gateway():
            mailing.action_send_mail()
            self.env["mail.mail"].sudo().search([("mailing_id", "=", mailing.id),
                                                 ("state", "=", "outgoing")]).send()
        traces = self.env["mailing.trace"].search([("mass_mailing_id", "=", mailing.id)])
        sent = traces.filtered(lambda t: t.trace_status != "cancel")
        self.assertEqual(sent.mapped("email"), ["list@example.com"],
                         "one live trace for the active subscriber, none for the consent holder")
        out = traces - sent
        self.assertEqual(out.mapped("email"), ["out@example.com"])
        self.assertEqual(out.failure_type, "mail_optout", "the opted out is cancelled, never sent")
        # Delivery itself is proven on the bench, without the mocked gateway: on this
        # tree the mock leaves every mail in "exception" (consent mails as well).
        to = [" ".join(m["email_to"]) for m in self._mails]
        self.assertEqual(len(self._mails), 1, to)
        self.assertIn("list@example.com", to[0])
        body = self._mails[0]["body"]
        self.assertIn(f"/mailing/{mailing.id}/confirm_unsubscribe", body,
                      "the generic link must be replaced by the subscriber's own")
        self.assertNotIn("/unsubscribe_from_list", body)

    def test_french_rendering(self):
        post = self._post(name="Titre", is_published=True)
        post.update_field_translations("name", {"fr_CA": "Titre français", "en_US": "English title"})
        self._run()
        mail = self._announce_mails(post)[:1]
        self.assertIn("Titre français", mail.body_html)
        self.assertIn("Titre français", post.bf_announce_mailing_id.body_html)

    # what is never sent twice ----------------------------------------

    def test_republish_and_edit_send_nothing(self):
        post = self._post(is_published=True)
        self._run()
        mails, mailings = self._announce_mails(post), self._mailings()
        post.is_published = False
        post.is_published = True
        post.content = "<p>Corrigé</p>"
        post.name = "Titre corrigé"
        self._run()
        self.Post._cron_bf_announce()
        self.assertEqual(self._announce_mails(post), mails)
        self.assertEqual(self._mailings(), mailings)
        self.assertEqual(post.bf_announce_state, "sent")

    def test_claim_is_atomic(self):
        post = self._post(is_published=True)
        cfg = self.Post._bf_announce_config()
        self.assertTrue(post._bf_announce_one(cfg))
        self.assertFalse(post._bf_announce_one(cfg), "a claimed post is not announced again")
        self.assertEqual(len(self._announce_mails(post)), 3)

    def test_copy_of_an_announced_post_is_a_new_post(self):
        post = self._post(is_published=True)
        self._run()
        dup = post.copy()
        self.assertFalse(dup.bf_announce_state)
        self.assertFalse(dup.bf_announce_mailing_id)

    # when ------------------------------------------------------------

    def test_scheduled_post_waits_for_its_date(self):
        later = fields.Datetime.now() + timedelta(days=2)
        post = self._post(published_date=later, is_published=True)
        self.assertEqual(post.post_date, later)
        triggers = self.env["ir.cron.trigger"].search([
            ("cron_id", "=", self.env.ref("bf_blog_announce.ir_cron_bf_blog_announce").id),
            ("call_at", "=", later)])
        self.assertTrue(triggers, "the cron is woken up when the post goes live")
        self._run()
        self.assertFalse(post.bf_announce_state, "not visible yet")
        self.assertFalse(self._announce_mails(post))
        self.env.cr.execute("UPDATE blog_post SET published_date = %s, post_date = %s WHERE id = %s",
                            [later - timedelta(days=3), later - timedelta(days=3), post.id])
        post.invalidate_recordset()
        self._run()
        self.assertEqual(post.bf_announce_state, "sent")

    def test_publish_wakes_the_cron_now(self):
        cron = self.env.ref("bf_blog_announce.ir_cron_bf_blog_announce")
        # Benches switch every cron off; Odoo drops immediate triggers of an inactive cron.
        cron.active = True
        before = self.env["ir.cron.trigger"].search_count([("cron_id", "=", cron.id)])
        self._post(is_published=True)
        self.assertGreater(self.env["ir.cron.trigger"].search_count([("cron_id", "=", cron.id)]), before)

    # where -----------------------------------------------------------

    def test_other_blog_is_never_announced(self):
        post = self._post(blog=self.other_blog, is_published=True)
        self._run()
        self.assertFalse(post.bf_announce_state)
        self.assertFalse(self._announce_mails(post))

    def test_other_website_is_never_announced(self):
        other_site = self.env["website"].create({"name": "Autre site"})
        self.ICP.set_param("bf_blog_announce.website_ids", str(other_site.id))
        post = self._post(is_published=True)
        self._run()
        self.assertFalse(post.bf_announce_state)
        self.assertFalse(self._announce_mails(post))

    def test_unconfigured_module_sends_nothing(self):
        self.ICP.set_param("bf_blog_announce.blog_ids", False)
        post = self._post(is_published=True)
        self._run()
        self.assertFalse(post.bf_announce_state)
        self.assertFalse(self._announce_mails(post))

    # who -------------------------------------------------------------

    def test_blacklisted_consent_holder_is_skipped(self):
        self.env["mail.blacklist"].sudo()._add("one@example.com")
        post = self._post(is_published=True)
        self._run()
        self.assertNotIn(self.p_consent, self._announce_mails(post).recipient_ids)

    def test_no_list_subscriber_left_means_no_mailing(self):
        self.k_active.subscription_ids.opt_out = True
        post = self._post(is_published=True)
        self._run()
        self.assertEqual(post.bf_announce_state, "sent")
        self.assertFalse(post.bf_announce_mailing_id)

    def test_nobody_at_all(self):
        self.ICP.set_param("bf_blog_announce.purpose_id", False)
        self.ICP.set_param("bf_blog_announce.copy_partner_ids", False)
        self.ICP.set_param("bf_blog_announce.list_ids", False)
        post = self._post(is_published=True)
        self._run()
        self.assertEqual(post.bf_announce_state, "nobody")

    # failure and activation ------------------------------------------

    def test_broken_template_marks_error_and_sends_nothing(self):
        self.ICP.set_param("bf_blog_announce.template_id", "999999999")
        post = self._post(is_published=True)
        self._run()
        self.assertEqual(post.bf_announce_state, "error")
        self.assertTrue(post.bf_announce_error)
        self.assertFalse(self._announce_mails(post))
        self.assertFalse(self._mailings())

    def test_error_in_one_post_does_not_block_the_next(self):
        bad = self._post(name="Mauvais", is_published=True)
        good = self._post(name="Bon", is_published=True)
        original = type(self.Post)._bf_announce_send

        def flaky(post, cfg):
            if post.id == bad.id:
                raise ValueError("boom")
            return original(post, cfg)

        self.patch(type(self.Post), "_bf_announce_send", flaky)
        self._run()
        self.assertEqual(bad.bf_announce_state, "error")
        self.assertEqual(good.bf_announce_state, "sent")
        self.assertFalse(self._announce_mails(bad))

    def test_activation_marks_what_is_online_and_archives_the_old_rule(self):
        self.ICP.set_param("bf_blog_announce.blog_ids", False)
        online = self._post(name="Déjà en ligne", is_published=True)
        draft = self._post(name="Brouillon jamais publié")
        self.env.cr.execute("UPDATE blog_post SET bf_announce_state = NULL WHERE id IN %s",
                            [(online.id, draft.id)])
        online.invalidate_recordset()
        draft.invalidate_recordset()
        # The module does not depend on base_automation: the old rule is only
        # there to archive where that module is installed.
        rule = None
        if "base.automation" in self.env:
            # Creating a rule grafts its hooks on the model CLASSES, past the
            # rollback; Odoo's runner then reports "unexpected attributes".
            # Put back exactly what the rule grafts on the model classes. Not
            # `_unregister_hook()`: it also deletes Odoo's lazy `_onchange_methods`
            # cache from EVERY class, and the next test class of another module
            # then fails on "Found unexpected attributes ... _onchange_methods".
            noms = ("create", "write", "_compute_field_value", "unlink", "_onchange_methods", "message_post")
            photo = {M: {n: vars(M)[n] for n in noms if n in vars(M)} for M in self.registry.values()}

            def restaurer():
                for M in self.registry.values():
                    for n in noms:
                        if n in photo.get(M, {}):
                            if vars(M).get(n) is not photo[M][n]:
                                setattr(M, n, photo[M][n])
                        elif n in vars(M):
                            delattr(M, n)
            self.addCleanup(restaurer)
            rule = self.env["base.automation"].create({
                "name": "Ancienne annonce (essai)",
                "model_id": self.env["ir.model"]._get_id("blog.post"),
                "trigger": "on_write",
            })
        result = self.Post._bf_announce_activate(
            {"blog_ids": [self.blog.id]}, legacy_automation_ids=rule.ids if rule else [])
        if rule:
            self.assertFalse(rule.active)
            self.assertEqual(result["archived_automation_ids"], [rule.id])
        self.assertEqual(online.bf_announce_state, "legacy")
        self.assertFalse(draft.bf_announce_state)
        self._run()
        self.assertFalse(self._announce_mails(online), "what was online before is never sent")
        draft.is_published = True
        self._run()
        self.assertEqual(draft.bf_announce_state, "sent")

    # relecture adverse ------------------------------------------

    def _null(self, *posts):
        self.env.cr.execute("UPDATE blog_post SET bf_announce_state = NULL WHERE id IN %s",
                            [tuple(p.id for p in posts)])
        for p in posts:
            p.invalidate_recordset()

    def test_archived_or_once_published_posts_are_marked_at_install(self):
        self.ICP.set_param("bf_blog_announce.blog_ids", False)
        once = self._post(name="Publié une fois", is_published=True)
        once.is_published = False
        archived = self._post(name="Archivé")
        archived.active = False
        never = self._post(name="Jamais publié")
        self._null(once, archived, never)
        post_init_hook(self.env)
        self.assertEqual(once.bf_announce_state, "legacy", "Odoo posted its 'published' message once")
        self.assertEqual(archived.with_context(active_test=False).bf_announce_state, "legacy")
        self.assertFalse(never.bf_announce_state)
        self.ICP.set_param("bf_blog_announce.blog_ids", str(self.blog.id))
        archived.active = True
        archived.is_published = True
        once.is_published = True
        self._run()
        self.assertFalse(self._announce_mails(once) | self._announce_mails(archived),
                         "an old post brought back online is never sent")

    def test_old_post_going_live_is_stale(self):
        old = fields.Datetime.now() - timedelta(days=40)
        moved = self._post(blog=self.other_blog, name="Ancien", published_date=old, is_published=True)
        moved.blog_id = self.blog
        backdated = self._post(name="Antidaté", published_date=old, is_published=True)
        self._run()
        self.assertEqual(moved.bf_announce_state, "stale")
        self.assertEqual(backdated.bf_announce_state, "stale")
        self.assertFalse(self._announce_mails(moved) | self._announce_mails(backdated))
        self.assertFalse(self._mailings())

    def test_withdrawn_consent_is_not_brought_back_by_the_list(self):
        self.c_one.status = "withdrawn"
        self.env["mailing.contact"].create({"name": "Withdrew", "email": "one@example.com",
                                            "list_ids": [(4, self.mlist.id)]})
        post = self._post(is_published=True)
        self._run()
        self.assertNotIn(self.p_consent, self._announce_mails(post).recipient_ids)
        recipients = self.env["mailing.contact"].browse(post.bf_announce_mailing_id._get_recipients())
        self.assertNotIn("one@example.com", recipients.mapped("email_normalized"))
        self.assertIn(self.k_active, recipients, "the others still get it")

    def test_reactivation_does_not_bury_a_scheduled_post(self):
        later = fields.Datetime.now() + timedelta(hours=6)
        post = self._post(published_date=later, is_published=True)
        self.Post._bf_announce_activate({"list_ids": [self.mlist.id]})
        self.assertFalse(post.bf_announce_state, "still to be announced at its date")

    def test_announcement_fields_are_not_writable_by_users(self):
        post = self._post(is_published=True)
        self._run()
        self.assertEqual(post.bf_announce_state, "sent", "announced before the editor tries")
        editor = self.env["res.users"].create({
            "name": "Éditeur", "login": "editeur-essai@example.com",
            "groups_id": [(6, 0, [self.env.ref("website.group_website_designer").id,
                                  self.env.ref("base.group_user").id])]})
        with self.assertRaises(AccessError):
            post.with_user(editor).write({"bf_announce_state": False})
        self.assertEqual(post.bf_announce_state, "sent")
        post.with_user(editor).write({"subtitle": "Retouche"})  # the rest stays editable
