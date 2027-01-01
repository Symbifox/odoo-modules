import base64
import time
from contextlib import contextmanager
from unittest.mock import MagicMock, patch

from markupsafe import Markup

from odoo.exceptions import AccessError, UserError, ValidationError
from odoo.tests import Form, TransactionCase, tagged

from odoo.addons.bf_mail_link_rewrite import uninstall_hook
from odoo.addons.bf_mail_link_rewrite.models.link_rewrite import _ANCHOR_HREF
from odoo.addons.bf_mail_link_rewrite.models.link_tracker import _INTERNAL, INTERNAL_KEY
from odoo.addons.bf_mail_link_rewrite.models.mail_mail import MAIL_ID_HEADER
from odoo.addons.mail.tests.common import mail_new_test_user

BODY = """<!DOCTYPE html><html><head><style>p{color:red}</style></head><body>
<!--[if mso]><p>outlook</p><![endif]-->
<p>Folder: <a href="https://docs.example.com/guide/folder" style="color:#29ABE1">the folder</a></p>
<p><a href="https://example.com/book?x=1&amp;y=2"><img src="/logo.png" alt="Book"/></a></p>
<p><a href="https://example.com/doc?access_token=SECRET">portal</a>
<a href="https://docs.example.com/guide/folder/sub?access_token=Z">sub-folder</a>
<a href="https://example.com/web/reset_password?db=x">reset</a>
<a href="https://example.com/mail/unfollow?pid=3">unfollow</a>
<a href="https://example.com/unsubscribe_from_list">unsubscribe</a>
<a href="mailto:bf-lr-someone@example.test">mail</a>
<a href="tel:+15145550000">call</a>
<a href="https://example.com/r/abc">already short</a>
<a href="#top">top</a></p>
</body></html>"""
CLIENT = "bf-lr-client@example.test"
CLIENT2 = "bf-lr-client2@example.test"


@tagged("post_install", "-at_install", "bf_mail_link_rewrite")
class TestMailLinkRewrite(TransactionCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.ICP = cls.env["ir.config_parameter"].sudo()
        cls.ICP.set_param("bf_mail_link_rewrite.enabled", "False")
        cls.user_a = mail_new_test_user(cls.env, login="bf_lr_a", groups="base.group_user",
                                        email="bf-lr-a@example.test", name="Sender A")
        cls.user_b = mail_new_test_user(cls.env, login="bf_lr_b", groups="base.group_user",
                                        email="bf-lr-b@example.test", name="Colleague B")
        cls.project = cls.env["project.project"].create({"name": "Link rewrite project"})
        cls.task = cls.env["project.task"].create({"name": "Task", "project_id": cls.project.id})
        Partner = cls.env["res.partner"]
        cls.client = Partner.create({"name": "Client", "email": CLIENT})
        cls.client2 = Partner.create({"name": "Client 2", "email": CLIENT2})

    # -- helpers ---------------------------------------------------------

    @contextmanager
    def capture(self):
        """Capture the final MIME message handed to SMTP (after build_email).

        mail.tests.common.mock_mail_gateway records the body BEFORE build_email,
        i.e. before the rewrite: reading it would measure nothing.
        """
        sent = []
        IrMailServer = type(self.env["ir.mail_server"])

        def fake_send_email(server, message, *args, **kwargs):
            # The internal header that carries the mail.mail id never leaves.
            assert MAIL_ID_HEADER not in message, "internal header handed to SMTP"
            assert "x-bf-link-rewrite" not in message.as_string().lower(), "internal header"
            sent.append(message)
            return message["Message-Id"]

        with patch.object(IrMailServer, "connect", return_value=MagicMock()), \
             patch.object(IrMailServer, "send_email", fake_send_email), \
             patch.object(type(self.env["link.tracker"]), "_get_title_from_url",
                          side_effect=AssertionError("network call to read a title")):
            yield sent

    @staticmethod
    def parts(message):
        html, text = None, None
        for part in message.walk():
            if part.get_content_type() == "text/html":
                html = part.get_content()
            elif part.get_content_type() == "text/plain":
                text = part.get_content()
        return html, text

    def send(self, record=None, body=BODY, partners=None, email_to=None, **values):
        record = record if record is not None else self.task
        vals = {
            "subject": "Hello",
            "body_html": body,
            "model": record._name,
            "res_id": record.id,
            "email_from": "bf-lr-sender@example.test",
            "author_id": self.user_a.partner_id.id,
            "auto_delete": False,
        }
        if partners:
            vals["recipient_ids"] = [(6, 0, partners.ids)]
        if email_to or not partners:
            vals["email_to"] = email_to or CLIENT
        vals.update(values)
        mail = self.env["mail.mail"].sudo().create(vals)
        with self.capture() as sent:
            mail.send(raise_exception=True)
        self.assertTrue(sent, "nothing was handed to SMTP")
        return mail, sent

    def trackers(self, message):
        return self.env["link.tracker"].sudo().search([("bf_mail_message_id", "=", message.id)])

    def assertRewritten(self, html, rewritten=True):
        has_original = 'href="https://docs.example.com/guide/folder"' in html
        self.assertEqual(not has_original, rewritten, html)

    # -- general behaviour -----------------------------------------------

    def test_off_by_default(self):
        mail, sent = self.send()
        html, _text = self.parts(sent[0])
        self.assertRewritten(html, False)
        self.assertFalse(self.trackers(mail.mail_message_id))

    def test_rewrite_html_and_text(self):
        self.ICP.set_param("bf_mail_link_rewrite.enabled", "True")
        mail, sent = self.send()
        html, text = self.parts(sent[0])
        trackers = self.trackers(mail.mail_message_id)
        self.assertEqual(sorted(trackers.mapped("url")),
                         ["https://docs.example.com/guide/folder", "https://example.com/book?x=1&y=2"])
        folder = trackers.filtered(lambda t: "folder" in t.url)
        book = trackers - folder
        self.assertEqual(folder.label, "the folder")
        self.assertEqual(book.label, "[media] Book")
        self.assertTrue(all(trackers.mapped("title")), "a title avoids the network fetch")
        self.assertIn(f'href="{folder.short_url}"', html)
        self.assertIn(f'href="{book.short_url}"', html)
        # Untouched: secrets, actions on visit, other schemes, short links, anchors.
        for kept in ("access_token=SECRET", "/web/reset_password", "/mail/unfollow",
                     "/unsubscribe_from_list", "mailto:bf-lr-someone@example.test",
                     "tel:+15145550000", "https://example.com/r/abc", 'href="#top"'):
            self.assertIn(kept, html)
        # The rest of the layout reaches the recipient as written.
        self.assertIn("<!--[if mso]><p>outlook</p><![endif]-->", html)
        self.assertIn('style="color:#29ABE1"', html)
        # Plain text part (made by Odoo from the original HTML): same substitution,
        # on whole URLs only; the longer URL sharing a prefix is left alone.
        self.assertIn(folder.short_url, text)
        self.assertNotIn("https://docs.example.com/guide/folder\n", text)
        self.assertIn("https://docs.example.com/guide/folder/sub?access_token=Z", text)
        self.assertIn("access_token=SECRET", text)

    def test_one_tracker_per_link_and_per_message(self):
        self.ICP.set_param("bf_mail_link_rewrite.enabled", "True")
        # Two recipients = two sub-emails of the same message: same trackers.
        mail1, sent1 = self.send(partners=self.client | self.client2)
        self.assertEqual(len(sent1), 2)
        self.assertEqual(len(self.trackers(mail1.mail_message_id)), 2)
        # Another email with the same links: its own trackers.
        mail2, _sent2 = self.send()
        t1, t2 = self.trackers(mail1.mail_message_id), self.trackers(mail2.mail_message_id)
        self.assertEqual(len(t2), 2)
        self.assertFalse(t1 & t2)
        self.assertEqual(set(t1.mapped("url")), set(t2.mapped("url")))

    def test_failure_never_blocks_the_email(self):
        self.ICP.set_param("bf_mail_link_rewrite.enabled", "True")
        with patch.object(type(self.env["link.tracker"]), "_bf_get_or_create_for_message",
                          side_effect=RuntimeError("boom")), \
             self.assertLogs("odoo.addons.bf_mail_link_rewrite.models.ir_mail_server", "ERROR"):
            mail, sent = self.send()
        html, _text = self.parts(sent[0])
        self.assertRewritten(html, False)
        self.assertEqual(mail.state, "sent")

    def test_mass_mailing_left_alone(self):
        MailMail = self.env["mail.mail"]
        if "mailing_id" not in MailMail._fields:
            self.skipTest("mass_mailing not installed")
        self.ICP.set_param("bf_mail_link_rewrite.enabled", "True")
        mailing = self.env["mailing.mailing"].create({
            "subject": "News", "body_html": "<p>x</p>",
            "mailing_model_id": self.env["ir.model"]._get_id("res.partner")})
        _mail, sent = self.send(mailing_id=mailing.id)
        self.assertRewritten(self.parts(sent[0])[0], False)

    # -- precedence --------------------------------------------------------

    def test_message_never_beats_general_setting(self):
        self.ICP.set_param("bf_mail_link_rewrite.enabled", "True")
        _mail, sent = self.send(bf_link_rewrite="never")
        self.assertRewritten(self.parts(sent[0])[0], False)

    def test_project_always_beats_general_setting(self):
        self.project.bf_link_rewrite = "always"
        _mail, sent = self.send()
        self.assertRewritten(self.parts(sent[0])[0], True)
        # And on the project itself.
        _mail, sent = self.send(record=self.project)
        self.assertRewritten(self.parts(sent[0])[0], True)

    def test_project_never_beats_general_setting(self):
        self.ICP.set_param("bf_mail_link_rewrite.enabled", "True")
        self.project.bf_link_rewrite = "never"
        _mail, sent = self.send()
        self.assertRewritten(self.parts(sent[0])[0], False)

    def test_recipient_never_beats_project(self):
        self.project.bf_link_rewrite = "always"
        self.client.bf_link_rewrite = "never"
        _mail, sent = self.send()
        self.assertRewritten(self.parts(sent[0])[0], False)

    def test_recipient_always_beats_project(self):
        self.project.bf_link_rewrite = "never"
        self.client.bf_link_rewrite = "always"
        _mail, sent = self.send()
        self.assertRewritten(self.parts(sent[0])[0], True)

    def test_message_always_beats_recipient(self):
        self.client.bf_link_rewrite = "never"
        _mail, sent = self.send(bf_link_rewrite="always")
        self.assertRewritten(self.parts(sent[0])[0], True)

    def test_one_never_wins_among_recipients(self):
        self.client.bf_link_rewrite = "never"
        self.client2.bf_link_rewrite = "always"
        _mail, sent = self.send(email_to=f"{CLIENT}, {CLIENT2}")
        self.assertEqual(len(sent), 1)
        self.assertRewritten(self.parts(sent[0])[0], False)

    def test_recipient_level_per_sub_email(self):
        # One message, two partners, two sub-emails: each follows its recipient.
        self.client.bf_link_rewrite = "never"
        self.client2.bf_link_rewrite = "always"
        _mail, sent = self.send(partners=self.client | self.client2)
        by_to = {m["To"]: self.parts(m)[0] for m in sent}
        self.assertEqual(len(by_to), 2)
        self.assertRewritten(next(h for t, h in by_to.items() if CLIENT in t), False)
        self.assertRewritten(next(h for t, h in by_to.items() if CLIENT2 in t), True)

    def test_composer_carries_the_choice(self):
        composer = Form(self.env["mail.compose.message"].with_user(self.user_a).with_context(
            default_model="project.task", default_res_ids=self.task.ids,
            default_composition_mode="comment", default_partner_ids=self.client.ids))
        composer.subject = "Hi"
        composer.body = '<p>See <a href="https://docs.example.com/guide/folder">the folder</a></p>'
        composer.bf_link_rewrite = "always"
        wizard = composer.save()
        with self.capture() as sent:
            _composer, message = wizard._action_send_mail()
            # Notifications leave after commit: send what is still queued.
            self.env["mail.mail"].sudo().search(
                [("mail_message_id", "=", message.id), ("state", "=", "outgoing")]).send()
        self.assertEqual(message.bf_link_rewrite, "always")
        # End to end, through the real notification layout of the database.
        to_client = [m for m in sent if CLIENT in (m["To"] or "")]
        self.assertTrue(to_client, "the client got no email")
        html = self.parts(to_client[0])[0]
        self.assertRewritten(html, True)
        self.assertTrue(self.trackers(message))

    # -- coexistence with other link trackers -------------------------------

    def test_plain_trackers_never_reuse_a_message_tracker(self):
        self.ICP.set_param("bf_mail_link_rewrite.enabled", "True")
        mail, _sent = self.send()
        mine = self.trackers(mail.mail_message_id).filtered(lambda t: "folder" in t.url)
        Tracker = self.env["link.tracker"].sudo()
        plain = Tracker.search_or_create([{"url": mine.url, "label": mine.label, "title": "x"}])
        self.assertNotEqual(plain, mine)
        self.assertFalse(plain.bf_mail_rewritten)
        # The core's unicity still holds between plain trackers.
        with self.assertRaises(UserError), self.env.cr.savepoint():
            Tracker.create({"url": mine.url, "label": mine.label, "title": "y"})
        # And between trackers of the same message.
        with self.assertRaises(ValidationError), self.env.cr.savepoint():
            Tracker._bf_internal().create({"url": mine.url, "label": mine.label, "title": "z",
                            "bf_mail_rewritten": True,
                            "bf_mail_message_id": mail.mail_message_id.id})

    # -- who sees and who changes --------------------------------------------

    def test_visibility(self):
        self.ICP.set_param("bf_mail_link_rewrite.enabled", "True")
        mail, _sent = self.send()
        trackers = self.trackers(mail.mail_message_id)
        domain = [("id", "in", trackers.ids)]
        self.env.invalidate_all()
        self.assertEqual(self.env["link.tracker"].with_user(self.user_a).search(domain), trackers)
        self.assertFalse(self.env["link.tracker"].with_user(self.user_b).search(domain))
        self.assertFalse(self.env["link.tracker.code"].with_user(self.user_b).search(
            [("link_id", "in", trackers.ids)]))
        with self.assertRaises(AccessError):
            trackers.with_user(self.user_b).read(["url"])
        admin = self.env.ref("base.user_admin")
        self.assertEqual(self.env["link.tracker"].with_user(admin).search(domain), trackers)
        # A tracker made by other means stays visible to everyone.
        plain = self.env["link.tracker"].sudo().create({"url": "https://example.com/p", "title": "p"})
        self.assertTrue(self.env["link.tracker"].with_user(self.user_b).search([("id", "=", plain.id)]))

    def test_change_one_destination(self):
        self.ICP.set_param("bf_mail_link_rewrite.enabled", "True")
        mail, _sent = self.send()
        other, _sent = self.send()
        folder = self.trackers(mail.mail_message_id).filtered(lambda t: "folder" in t.url)
        twin = self.trackers(other.mail_message_id).filtered(lambda t: "folder" in t.url)
        Wizard = self.env["bf.mail.link.repoint"]
        # A colleague cannot.
        with self.assertRaises(AccessError):
            Wizard.with_user(self.user_b).create({
                "mode": "one", "tracker_id": folder.id, "new_url": "https://new.example.com"}
            ).action_apply()
        # The sender can, for this email only.
        Wizard.with_user(self.user_a).create({
            "mode": "one", "tracker_id": folder.id, "new_url": "https://new.example.com"}
        ).action_apply()
        self.assertEqual(folder.url, "https://new.example.com")
        self.assertEqual(twin.url, "https://docs.example.com/guide/folder")

    def test_change_everywhere_is_for_administrators(self):
        self.ICP.set_param("bf_mail_link_rewrite.enabled", "True")
        mail, _sent = self.send()
        other, _sent = self.send()
        folders = (self.trackers(mail.mail_message_id) | self.trackers(other.mail_message_id)
                   ).filtered(lambda t: "folder" in t.url)
        plain = self.env["link.tracker"].sudo().create(
            {"url": "https://docs.example.com/guide/folder", "title": "signature"})
        vals = {"mode": "all", "old_url": "https://docs.example.com/guide/folder",
                "new_url": "https://moved.example.com/folder"}
        with self.assertRaises(AccessError):
            self.env["bf.mail.link.repoint"].with_user(self.user_a).create(vals).action_apply()
        admin = self.env.ref("base.user_admin")
        wizard = self.env["bf.mail.link.repoint"].with_user(admin).create(vals)
        self.assertEqual(wizard.match_count, 2)
        wizard.action_apply()
        self.assertEqual(set(folders.mapped("url")), {"https://moved.example.com/folder"})
        self.assertEqual(plain.url, "https://docs.example.com/guide/folder",
                         "trackers made by other means are not touched")

    # -- codes, sender lookup, destinations, HTML -------------------------

    def test_codes_are_long_and_random(self):
        """The codes of email trackers cannot be enumerated."""
        self.ICP.set_param("bf_mail_link_rewrite.enabled", "True")
        mail, _sent = self.send()
        trackers = self.trackers(mail.mail_message_id)
        self.assertTrue(trackers)
        for tracker in trackers:
            self.assertGreaterEqual(len(tracker.code), 12, tracker.code)
        # Ordinary trackers keep the core's codes.
        plain = self.env["link.tracker"].sudo().create(
            {"url": "https://example.com/plain-code", "title": "p"})
        self.assertLess(len(plain.code), 12)

    def test_shared_message_id_finds_the_right_message(self):
        """The Message-Id is not unique; the mail.mail id is used."""
        self.ICP.set_param("bf_mail_link_rewrite.enabled", "True")
        rfc_id = "<bf-lr-shared-essai@example.invalid>"
        mail = self.env["mail.mail"].sudo().create({
            "subject": "Hello", "body_html": BODY, "model": "project.task",
            "res_id": self.task.id, "email_from": "bf-lr-sender@example.test",
            "author_id": self.user_a.partner_id.id, "auto_delete": False,
            "email_to": CLIENT, "message_id": rfc_id})
        # A later message with the same Message-Id, that would refuse the rewrite.
        twin = self.env["mail.message"].sudo().create({
            "message_id": rfc_id, "model": "project.project", "res_id": self.project.id,
            "body": "twin", "message_type": "comment", "bf_link_rewrite": "never",
            "author_id": self.user_b.partner_id.id})
        self.assertGreater(twin.id, mail.mail_message_id.id)
        with self.capture() as sent:
            mail.send(raise_exception=True)
        self.assertRewritten(self.parts(sent[0])[0], True)
        self.assertEqual(len(self.trackers(mail.mail_message_id)), 2)
        self.assertFalse(self.trackers(twin))

    def _send_existing(self, message, email_to=CLIENT):
        mail = self.env["mail.mail"].sudo().create({
            "mail_message_id": message.id, "body_html": BODY, "email_to": email_to,
            "auto_delete": False})
        with self.capture() as sent:
            mail.send(raise_exception=True)
        self.assertTrue(sent)
        return sent

    def test_only_our_emails_are_rewritten(self):
        """An incoming email relayed by notification is never rewritten."""
        self.ICP.set_param("bf_mail_link_rewrite.enabled", "True")
        Message = self.env["mail.message"].sudo()
        common = {"model": "project.task", "res_id": self.task.id, "body": BODY}
        incoming = Message.create(dict(common, message_type="email",
                                       author_id=self.client.id, email_from=CLIENT))
        sent = self._send_existing(incoming, email_to="bf-lr-a@example.test")
        self.assertRewritten(self.parts(sent[0])[0], False)
        self.assertFalse(self.trackers(incoming))
        # Even an incoming email from an internal user's address.
        incoming_b = Message.create(dict(common, message_type="email",
                                         author_id=self.user_b.partner_id.id))
        self.assertRewritten(self.parts(self._send_existing(incoming_b)[0])[0], False)
        # A comment written by a portal user, or by a contact.
        portal = mail_new_test_user(self.env, login="bf_lr_portal", groups="base.group_portal",
                                    email="bf-lr-portal@example.test", name="Portal P")
        for author in (portal.partner_id, self.client2):
            comment = Message.create(dict(common, message_type="comment", author_id=author.id))
            self.assertRewritten(self.parts(self._send_existing(comment)[0])[0], False)
            self.assertFalse(self.trackers(comment))
        # Ours: a comment by an internal user, a notification of the system. On another
        # task: the links of the incoming email above are not ours on this one.
        root = self.env.ref("base.partner_root")
        other_task = self.env["project.task"].create({"name": "Other", "project_id": self.project.id})
        for message_type, author in (("comment", self.user_b.partner_id),
                                     ("notification", root)):
            ours = Message.create(dict(common, message_type=message_type, author_id=author.id,
                                       res_id=other_task.id))
            self.assertRewritten(self.parts(self._send_existing(ours)[0])[0], True)
            self.assertTrue(self.trackers(ours))

    def test_repoint_https_only(self):
        """Only https:// destinations."""
        self.ICP.set_param("bf_mail_link_rewrite.enabled", "True")
        mail, _sent = self.send()
        folder = self.trackers(mail.mail_message_id).filtered(lambda t: "folder" in t.url)
        Wizard = self.env["bf.mail.link.repoint"].with_user(self.user_a)
        for bad in ("http://new.example.com", "ftp://new.example.com/x", "javascript:alert(1)",
                    "data:text/html,x", "//new.example.com", "new.example.com",
                    "https://user:pw@new.example.com", "https://example.com@evil.example"):
            with self.assertRaises(UserError, msg=bad), self.env.cr.savepoint():
                Wizard.create({"mode": "one", "tracker_id": folder.id, "new_url": bad}).action_apply()
        self.assertEqual(folder.url, "https://docs.example.com/guide/folder")

    def test_repoint_leaves_a_note(self):
        """Each change leaves a log note on the document, notifying nobody."""
        self.ICP.set_param("bf_mail_link_rewrite.enabled", "True")
        self.task.message_subscribe(partner_ids=(self.client | self.user_b.partner_id).ids)
        mail, _sent = self.send()
        folder = self.trackers(mail.mail_message_id).filtered(lambda t: "folder" in t.url)
        Message = self.env["mail.message"].sudo()
        before = Message.search([("model", "=", "project.task"), ("res_id", "=", self.task.id)])
        mails_before = self.env["mail.mail"].sudo().search_count([])
        self.env["bf.mail.link.repoint"].with_user(self.user_a).create({
            "mode": "one", "tracker_id": folder.id, "new_url": "https://new.example.com/f"}
        ).action_apply()
        notes = Message.search([("model", "=", "project.task"), ("res_id", "=", self.task.id)]) - before
        self.assertEqual(len(notes), 1)
        self.assertEqual(notes.subtype_id, self.env.ref("mail.mt_note"))
        self.assertTrue(notes.is_internal)
        self.assertEqual(notes.author_id, self.user_a.partner_id)
        self.assertIn("https://docs.example.com/guide/folder", notes.body)
        self.assertIn("https://new.example.com/f", notes.body)
        self.assertFalse(notes.notification_ids)
        self.assertEqual(self.env["mail.mail"].sudo().search_count([]), mails_before)
        # Everywhere (administrator): one note per document touched.
        _mail2, _sent = self.send(record=self.project)
        admin = self.env.ref("base.user_admin")
        before = Message.search([("model", "in", ("project.task", "project.project"))])
        wizard = self.env["bf.mail.link.repoint"].with_user(admin).create({
            "mode": "all", "old_url": "https://example.com/book?x=1&y=2",
            "new_url": "https://moved.example.com/book"})
        self.assertEqual(wizard.match_count, 2)
        wizard.action_apply()
        notes = Message.search([("model", "in", ("project.task", "project.project"))]) - before
        self.assertEqual(sorted(notes.mapped("model")), ["project.project", "project.task"])
        self.assertEqual(notes.author_id, admin.partner_id)
        self.assertFalse(notes.notification_ids)

    def test_wizard_never_reveals_a_destination(self):
        """The wizard is no way around the record rules."""
        self.ICP.set_param("bf_mail_link_rewrite.enabled", "True")
        mail, _sent = self.send()
        folder = self.trackers(mail.mail_message_id).filtered(lambda t: "folder" in t.url)
        Wizard = self.env["bf.mail.link.repoint"]
        # A colleague cannot even open the wizard on it.
        with self.assertRaises(AccessError), self.env.cr.savepoint():
            Wizard.with_user(self.user_b).create({
                "mode": "one", "tracker_id": folder.id, "new_url": "https://x.example.com"})
        # Nor read it through an unsaved wizard.
        draft = Wizard.with_user(self.user_b).new({"mode": "one", "tracker_id": folder.id})
        self.assertFalse(draft.old_url)
        self.assertFalse(draft.match_count)
        # The sender reads it.
        own = Wizard.with_user(self.user_a).new({"mode": "one", "tracker_id": folder.id})
        self.assertEqual(own.old_url, "https://docs.example.com/guide/folder")
        # An ordinary tracker is not for this wizard.
        plain = self.env["link.tracker"].sudo().create({"url": "https://example.com/p2", "title": "p"})
        with self.assertRaises(UserError), self.env.cr.savepoint():
            Wizard.with_user(self.user_b).create({
                "mode": "one", "tracker_id": plain.id, "new_url": "https://x.example.com"})

    def test_html_edge_cases(self):
        """Own href only, comments untouched, the rest byte for byte."""
        message = self.env["mail.message"].sudo().create({
            "model": "project.task", "res_id": self.task.id, "body": "x",
            "message_type": "comment", "author_id": self.user_a.partner_id.id})
        source = (
            '<p><a data-href="https://ex.example.com/data" href="https://ex.example.com/own">own</a>\n'
            '<a title="see href=\'https://ex.example.com/in-title\' here" '
            'href="https://ex.example.com/titled">t</a>\n'
            '<!-- <a href="https://ex.example.com/commented">old</a> -->\n'
            '<!--[if mso]><a href="https://ex.example.com/mso">mso</a><![endif]-->\n'
            '<!--[if !mso]><!--><a href="https://ex.example.com/not-mso">n</a><!--<![endif]-->\n'
            '<A\n class="btn" HREF = \'https://ex.example.com/upper\' target=_blank>U</A>\n'
            '<a title="a > b" href="https://ex.example.com/gt">gt</a>\n'
            '<abbr href="https://ex.example.com/abbr">ab</abbr></p>')
        out, _alt = self.env["bf.mail.link.rewrite"]._rewrite_body(message, Markup(source), None)
        trackers = self.trackers(message)
        self.assertEqual(sorted(trackers.mapped("url")), [
            "https://ex.example.com/gt", "https://ex.example.com/not-mso",
            "https://ex.example.com/own", "https://ex.example.com/titled",
            "https://ex.example.com/upper"])
        self.assertIsInstance(out, Markup)
        restored = str(out)
        for tracker in trackers:
            self.assertIn(tracker.short_url, restored)
            restored = restored.replace(tracker.short_url, tracker.url)
        self.assertEqual(restored, source, "only the href values may change")

    def test_html_no_backtracking(self):
        """Malformed HTML costs linear time (was 27.7 s for 400)."""
        evil = '<a href="x' * 5000
        start = time.perf_counter()
        self.assertFalse(list(_ANCHOR_HREF.finditer(evil)))
        self.assertLess(time.perf_counter() - start, 0.5)

    def test_uninstall_hook_keeps_links_apart(self):
        """After uninstall, the core cannot reuse or collide with them."""
        self.ICP.set_param("bf_mail_link_rewrite.enabled", "True")
        mail, _sent = self.send()
        folder = self.trackers(mail.mail_message_id).filtered(lambda t: "folder" in t.url)
        code, label = folder.code, folder.label

        def core_key_search():
            # The search of the core's search_or_create and _check_unicity, without
            # this module's filter.
            return self.env["link.tracker"].sudo().search([
                ("url", "=", folder.url), ("campaign_id", "=", False),
                ("medium_id", "=", False), ("source_id", "=", False), ("label", "=", label)])

        self.assertEqual(core_key_search(), folder)
        uninstall_hook(self.env)
        self.assertFalse(core_key_search())
        self.assertEqual(folder.label, f"{label} [mail link {folder.id}]")
        self.assertEqual(folder.code, code, "the link in the mailbox keeps working")
        self.assertEqual(folder.url, "https://docs.example.com/guide/folder")

    # -- sender, journal, direct writes, quoted text ----------------------

    def _project_users(self):
        """Alice and Bob follow a private project; Carol is internal, without access."""
        project_user = self.env.ref("project.group_project_user")
        users = [mail_new_test_user(
            self.env, login=f"bf_lr2_{name.lower()}", groups="base.group_user",
            email=f"bf-lr2-{name.lower()}@example.invalid", name=name) for name in ("Alice", "Bob", "Carol")]
        alice, bob, carol = users
        (alice | bob).write({"groups_id": [(4, project_user.id)]})
        project = self.env["project.project"].create({"name": "R2", "privacy_visibility": "followers"})
        task = self.env["project.task"].create({"name": "R2 task", "project_id": project.id})
        for record in (project, task):
            record.message_subscribe(partner_ids=(alice | bob).partner_id.ids)
        return alice, bob, carol, task

    def _post_and_track(self, task, author_user, partners, url="https://docs.example.com/guide/folder"):
        message = task.with_user(author_user).message_post(
            body=Markup('<p><a href="%s">g</a></p>') % url, message_type="comment",
            subtype_xmlid="mail.mt_comment", partner_ids=partners.ids)
        tracker = self.env["link.tracker"]._bf_get_or_create_for_message(message, [(url, "g")])
        return message, tracker.sudo()

    def test_sender_frozen_at_sending(self):
        """A recipient who takes the authorship gains nothing."""
        alice, _bob, carol, task = self._project_users()
        message, tracker = self._post_and_track(task, alice, carol.partner_id)
        self.assertEqual(tracker.bf_mail_sender_user_id, alice)
        # The core lets a recipient rewrite the author of the message.
        message.with_user(carol).write({"author_id": carol.partner_id.id})
        self.assertEqual(message.author_id, carol.partner_id)
        self.env.invalidate_all()
        self.assertEqual(tracker.bf_mail_sender_user_id, alice, "frozen at sending")
        with self.assertRaises(AccessError), self.env.cr.savepoint():
            self.env["link.tracker"].with_user(carol).browse(tracker.id).read(["url"])
        self.assertFalse(self.env["link.tracker"].with_user(carol).search([("id", "=", tracker.id)]))
        self.assertFalse(self.env["link.tracker.code"].with_user(carol).search(
            [("link_id", "=", tracker.id)]))
        Wizard = self.env["bf.mail.link.repoint"]
        with self.assertRaises(AccessError), self.env.cr.savepoint():
            Wizard.with_user(carol).create({"mode": "one", "tracker_id": tracker.id,
                                            "new_url": "https://evil.example.invalid/p"})
        draft = Wizard.with_user(carol).new({"mode": "one", "tracker_id": tracker.id})
        self.assertFalse(draft._can_apply())
        self.assertEqual(tracker.url, "https://docs.example.com/guide/folder")
        # Alice still can, although she is no longer the author of the message.
        Wizard.with_user(alice).create({"mode": "one", "tracker_id": tracker.id,
                                        "new_url": "https://new.example.com/f"}).action_apply()
        self.assertEqual(tracker.url, "https://new.example.com/f")

    def test_sender_is_who_created_the_message(self):
        """The creator of the message first, never a later author."""
        alice, bob, carol, task = self._project_users()
        message = task.with_user(alice).message_post(body="x", message_type="comment")
        # The author changed before the email leaves (mail_post_defer delays it).
        message.sudo().author_id = carol.partner_id
        Tracker = self.env["link.tracker"]
        self.assertEqual(Tracker._bf_sender_of(message), alice)
        # Created by the system: the internal user of its author.
        by_system = self.env["mail.message"].create({
            "model": "project.task", "res_id": task.id, "body": "y",
            "message_type": "comment", "author_id": bob.partner_id.id})
        self.assertEqual(by_system.create_uid.id, 1)
        self.assertEqual(Tracker._bf_sender_of(by_system), bob)
        # OdooBot, a contact, a visitor: nobody (administrators only).
        for author in (self.env.ref("base.partner_root"), self.client):
            orphan = self.env["mail.message"].create({
                "model": "project.task", "res_id": task.id, "body": "z",
                "message_type": "notification", "author_id": author.id})
            self.assertFalse(Tracker._bf_sender_of(orphan))
        public = self.env.ref("base.public_user")
        by_public = self.env["mail.message"].with_user(public).sudo().create({
            "model": "project.task", "res_id": task.id, "body": "p",
            "message_type": "notification", "author_id": self.client.id})
        self.assertEqual(by_public.create_uid, public)
        self.assertFalse(Tracker._bf_sender_of(by_public))

    def test_repoint_journal(self):
        """A journal nobody can change, read by the sender and admins."""
        alice, bob, _carol, task = self._project_users()
        message, tracker = self._post_and_track(task, alice, bob.partner_id)
        Wizard = self.env["bf.mail.link.repoint"]
        Wizard.with_user(alice).create({"mode": "one", "tracker_id": tracker.id,
                                        "new_url": "https://new.example.com/f"}).action_apply()
        Log = self.env["bf.mail.link.repoint.log"]
        log = Log.search([("tracker_id", "=", tracker.id)])
        self.assertEqual(len(log), 1)
        self.assertEqual((log.old_url, log.new_url, log.user_id, log.sender_user_id, log.mode),
                         ("https://docs.example.com/guide/folder", "https://new.example.com/f",
                          alice, alice, "one"))
        self.assertEqual(log.short_url, tracker.short_url)
        self.assertEqual(log.message_id, message)
        self.assertTrue(log.date)
        # The note on the document can be deleted by an editor of the task: not the journal.
        note = self.env["mail.message"].search([
            ("model", "=", "project.task"), ("res_id", "=", task.id)], order="id desc", limit=1)
        self.assertIn("https://new.example.com/f", note.body)
        note.with_user(bob).unlink()
        self.env.invalidate_all()
        self.assertTrue(log.exists())
        # Who reads it.
        admin = self.env.ref("base.user_admin")
        self.assertEqual(Log.with_user(alice).search([("id", "=", log.id)]), log)
        self.assertEqual(Log.with_user(admin).search([("id", "=", log.id)]), log)
        self.assertFalse(Log.with_user(bob).search([("id", "=", log.id)]))
        with self.assertRaises(AccessError), self.env.cr.savepoint():
            log.with_user(bob).read(["old_url"])
        # Nobody writes, deletes nor creates: not the sender, not an administrator.
        for user in (alice, admin):
            with self.assertRaises(AccessError), self.env.cr.savepoint():
                log.with_user(user).write({"new_url": "https://x.example.com"})
            with self.assertRaises(AccessError), self.env.cr.savepoint():
                log.with_user(user).unlink()
            with self.assertRaises(AccessError), self.env.cr.savepoint():
                Log.with_user(user).create({"user_id": user.id, "date": "2026-01-01",
                                            "old_url": "https://a.example.com",
                                            "new_url": "https://b.example.com"})
        self.assertEqual(log.new_url, "https://new.example.com/f")
        # A change everywhere: one line per link, the administrator as its author.
        _message2, tracker2 = self._post_and_track(task, alice, bob.partner_id,
                                                   url="https://new.example.com/f")
        Wizard.with_user(admin).create({"mode": "all", "old_url": "https://new.example.com/f",
                                        "new_url": "https://third.example.com/"}).action_apply()
        lines = Log.search([("tracker_id", "in", (tracker | tracker2).ids), ("mode", "=", "all")])
        self.assertEqual(len(lines), 2)
        self.assertEqual(lines.user_id, admin)
        self.assertEqual(lines.sender_user_id, alice)

    def test_uninstall_keeps_the_journal(self):
        """The journal table goes with the module, a copy stays."""
        alice, bob, _carol, task = self._project_users()
        # A document name written by anyone, that a spreadsheet would run.
        task.name = "=HYPERLINK(\"https://evil.example.invalid\")"
        _message, tracker = self._post_and_track(task, alice, bob.partner_id)
        self.env["bf.mail.link.repoint"].with_user(alice).create({
            "mode": "one", "tracker_id": tracker.id,
            "new_url": "https://new.example.com/f"}).action_apply()
        Attachment = self.env["ir.attachment"]
        before = Attachment.search([("name", "like", "bf_mail_link_rewrite-journal-")])
        uninstall_hook(self.env)
        copy = Attachment.search([("name", "like", "bf_mail_link_rewrite-journal-")]) - before
        self.assertEqual(len(copy), 1)
        content = base64.b64decode(copy.datas).decode()
        self.assertIn("https://docs.example.com/guide/folder,https://new.example.com/f", content)
        self.assertIn("bf_lr2_alice", content)
        self.assertIn("'=HYPERLINK", content, "a formula is neutralised")
        self.assertFalse(copy.public)
        self.assertFalse(Attachment.with_user(bob).search([("id", "=", copy.id)]))

    def test_direct_write_refused(self):
        """No way around the wizard, even with a forged context."""
        self.ICP.set_param("bf_mail_link_rewrite.enabled", "True")
        mail, _sent = self.send()
        tracker = self.trackers(mail.mail_message_id).filtered(lambda t: "folder" in t.url)
        other_message = self.env["mail.message"].create({
            "model": "project.task", "res_id": self.task.id, "body": "o", "message_type": "comment",
            "author_id": self.user_b.partner_id.id})
        admin = self.env.ref("base.user_admin")
        users = [admin]
        marketing_group = self.env.ref("mass_mailing.group_mass_mailing_user", raise_if_not_found=False)
        if marketing_group:
            users.append(mail_new_test_user(
                self.env, login="bf_lr2_marketing", groups="base.group_user",
                email="bf-lr2-marketing@example.invalid", name="Marketing"))
            users[-1].groups_id = [(4, marketing_group.id)]
            # Her own tracker: the record rules let her write it, the module must not.
            tracker.sudo()._bf_internal().write({"bf_mail_sender_user_id": users[-1].id})
        forged = [{}, {INTERNAL_KEY: True}, {INTERNAL_KEY: "1"}, {INTERNAL_KEY: _INTERNAL}]
        for user in users:
            for context in forged:
                Tracker = self.env["link.tracker"].with_user(user).with_context(**context)
                mine = Tracker.browse(tracker.id)
                for vals in ({"url": "http://evil.example.invalid/phish"},
                             {"code": "zz9"},
                             {"bf_mail_message_id": other_message.id},
                             {"bf_mail_rewritten": False},
                             {"bf_mail_sender_user_id": user.id}):
                    with self.assertRaises(AccessError, msg=f"{user.login} {context} {vals}"), \
                            self.env.cr.savepoint():
                        mine.write(vals)
                with self.assertRaises(AccessError, msg=f"{user.login} {context} create"), \
                        self.env.cr.savepoint():
                    Tracker.create({"url": "https://x.example.com", "title": "x",
                                    "bf_mail_rewritten": True,
                                    "bf_mail_message_id": other_message.id})
        # Code running under sudo with a context a client sent (strings only): refused.
        for context in forged[:3]:
            with self.assertRaises(AccessError, msg=f"sudo {context}"), self.env.cr.savepoint():
                tracker.sudo().with_context(**context).write({"url": "https://evil.example.invalid/"})
        # No second, short code on a tracker of a sent email.
        Code = self.env["link.tracker.code"]
        with self.assertRaises(AccessError), self.env.cr.savepoint():
            Code.with_user(admin).create({"link_id": tracker.id, "code": "zz8"})
        with self.assertRaises(AccessError), self.env.cr.savepoint():
            Code.sudo().search([("link_id", "=", tracker.id)]).with_user(admin).write({"code": "zz7"})
        plain = self.env["link.tracker"].sudo().create({"url": "https://example.com/plain2", "title": "p"})
        with self.assertRaises(AccessError), self.env.cr.savepoint():
            Code.sudo().search([("link_id", "=", plain.id)]).with_user(admin).write(
                {"link_id": tracker.id})
        # Nor can an ordinary tracker be tied to someone's email (it would take its place
        # in the list of that email, with a short code).
        for vals in ({"bf_mail_rewritten": True}, {"bf_mail_message_id": other_message.id},
                     {"bf_mail_sender_user_id": admin.id}):
            with self.assertRaises(AccessError, msg=f"plain {vals}"), self.env.cr.savepoint():
                plain.with_user(admin).write(vals)
        self.assertEqual(tracker.url, "https://docs.example.com/guide/folder")
        self.assertGreaterEqual(len(tracker.code), 12)
        # Ordinary trackers keep Odoo's rules: an administrator still edits them.
        plain.with_user(admin).write({"url": "https://example.com/plain3"})
        self.assertEqual(plain.url, "https://example.com/plain3")
        Code.with_user(admin).create({"link_id": plain.id, "code": "zz6"})

    def _message_on_task(self):
        return self.env["mail.message"].create({
            "model": "project.task", "res_id": self.task.id, "body": "x",
            "message_type": "comment", "author_id": self.user_a.partner_id.id})

    def test_quoted_links_left_alone(self):
        """Links inside a quoted message are someone else's."""
        message = self._message_on_task()
        source = (
            '<p><a href="https://ex.example.com/own1">mine</a></p>\n'
            '<!-- <blockquote> -->\n'
            '<a href="https://ex.example.com/own2">after a commented tag</a>\n'
            '<BLOCKQUOTE type="cite">From: x<br/><a href="https://ex.example.com/q1">q1</a>\n'
            '  <blockquote><a href="https://ex.example.com/q2">q2</a></blockquote>\n'
            '  <a href="https://ex.example.com/q3">still quoted</a></blockquote>\n'
            '<a href="https://ex.example.com/own3">after the quote</a>\n'
            '<div class="x gmail_quote"><div><a href="https://ex.example.com/g1">g1</a></div>\n'
            '  <a href="https://ex.example.com/g2">g2</a></div>\n'
            '<div><a href="https://ex.example.com/own4">own4</a></div>\n'
            '<div class="moz-cite-prefix">On ... wrote: <a href="https://ex.example.com/m1">m</a></div>\n'
            '<div id="divRplyFwdMsg" dir="ltr"><a href="https://ex.example.com/o1">o</a></div>\n'
            '<span data-o-mail-quote="1"><a href="https://ex.example.com/d1">d</a></span>\n'
            '<p data-o-mail-quote-node="1"><a href="https://ex.example.com/d2">d2</a></p>\n'
            '<a href="https://ex.example.com/own5">own5</a>\n'
            '<div data-o-mail-quote-container="1"><p><a href="https://ex.example.com/own6">o6</a></p>'
            '<div class="odoo_signature_wrapper" data-o-mail-quote="1">-- <br/>'
            '<a href="https://ex.example.com/sig">signature</a></div></div>\n'
            '<blockquote><a href="https://ex.example.com/q4">never closed</a>')
        out, _alt = self.env["bf.mail.link.rewrite"]._rewrite_body(message, Markup(source), None)
        trackers = self.trackers(message)
        self.assertEqual(sorted(trackers.mapped("url")), [
            f"https://ex.example.com/own{n}" for n in range(1, 7)])
        restored = str(out)
        for tracker in trackers:
            restored = restored.replace(tracker.short_url, tracker.url)
        self.assertEqual(restored, source, "only the href values may change")

    def test_quoted_reply_end_to_end(self):
        """A reply quoting an incoming email, through SMTP."""
        self.ICP.set_param("bf_mail_link_rewrite.enabled", "True")
        self.env["mail.message"].create({
            "model": "project.task", "res_id": self.task.id, "message_type": "email",
            "author_id": self.client.id, "email_from": CLIENT,
            "body": '<p>Invoice: <a href="https://evil.example.invalid/login?a=1&amp;b=2">pay</a> '
                    'or https://evil.example.invalid/plain, see '
                    'https://docs.example.com/guide/folder/sub-page</p>'})
        body = (
            '<p>Pay here: <a href="https://evil.example.invalid/login?a=1&amp;b=2">pay</a>, '
            'or <a href="https://evil.example.invalid/plain">there</a>, and our '
            '<a href="https://docs.example.com/guide/folder">folder</a>.</p>'
            '<blockquote>From: client<br/><a href="https://evil.example.invalid/other">x</a></blockquote>')
        mail, sent = self.send(body=body)
        html_part = self.parts(sent[0])[0]
        trackers = self.trackers(mail.mail_message_id)
        # Only our folder: a longer URL of the incoming email does not hide it.
        self.assertEqual(trackers.mapped("url"), ["https://docs.example.com/guide/folder"])
        for kept in ('href="https://evil.example.invalid/login?a=1&amp;b=2"',
                     'href="https://evil.example.invalid/plain"',
                     'href="https://evil.example.invalid/other"'):
            self.assertIn(kept, html_part)
        # An incoming email from an internal user is not someone else's.
        self.env["mail.message"].create({
            "model": "project.task", "res_id": self.task.id, "message_type": "email",
            "author_id": self.user_b.partner_id.id,
            "body": '<a href="https://docs.example.com/guide/folder">f</a>'})
        mail2, _sent = self.send(body=body)
        self.assertEqual(self.trackers(mail2.mail_message_id).mapped("url"),
                         ["https://docs.example.com/guide/folder"])

    def test_quoted_spans_no_backtracking(self):
        """The quote scan stays linear on malformed HTML."""
        Rewrite = self.env["bf.mail.link.rewrite"]
        for evil in ('<div class="gmail_quote"' * 5000, "<blockquote>" * 5000,
                     "<div>" * 5000 + "</div>" * 5000, '<a href="x' * 5000,
                     "<div " + "x " * 100000, '<blockquote class="' * 5000):
            start = time.perf_counter()
            Rewrite._quoted_spans(evil)
            self.assertLess(time.perf_counter() - start, 0.5, evil[:30])


@tagged("post_install", "-at_install", "bf_mail_link_rewrite")
class TestRewritableUrl(TransactionCase):

    def test_text_whole_urls_only(self):
        rewrite = self.env["bf.mail.link.rewrite"]._rewrite_text
        text = "a https://x.example.com/f\nb https://x.example.com/f/sub\nc (https://x.example.com/f)"
        self.assertEqual(
            rewrite(text, {"https://x.example.com/f": "https://o.example.com/r/AB"}),
            "a https://o.example.com/r/AB\nb https://x.example.com/f/sub\nc (https://o.example.com/r/AB)")

    def test_rules(self):
        ok = self.env["bf.mail.link.rewrite"]._is_rewritable
        for url in ("https://example.com", "http://example.com/a?b=c",
                    "https://example.com/page?utm_source=x", "https://example.com/rr/x",
                    "https://example.com/docs/r"):
            self.assertTrue(ok(url), url)
        for url in ("ftp://example.com/x", "javascript:alert(1)", "/relative",
                    "https://example.com/my/orders/3?access_token=x",
                    "https://example.com/x?signature=y", "https://example.com/x?Token=y",
                    "https://example.com/x?auth_signup_token=y", "https://example.com/x?hash=y",
                    "https://example.com/web/signup?x=1", "https://example.com/mail/view?x=1",
                    "https://example.com/x#access_token=y", "https://example.com/r/abc",
                    "https://example.com/fr_CA/r/abc", "https://example.com/unsubscribe",
                    "https://example.com/mailing/2/unsubscribe_oneclick", ""):
            self.assertFalse(ok(url), url)

    def test_secrets_never_rewritten(self):
        """Tokens in the path, secret names, keys anywhere, user:pass@."""
        ok = self.env["bf.mail.link.rewrite"]._is_rewritable
        secrets = (
            # Known token routes (a short token only the route betrays).
            "https://example.com/s/Xk9f", "https://cloud.example.com/s/abc",
            "https://cloud.example.com/index.php/s/abc/download",
            "https://example.com/sign/12/tok", "https://example.com/rencontre/tok",
            "https://example.com/appointment/b/7/tok123/cancel",
            "https://example.com/helpdesk/csat/tok123/1",
            "https://example.com/privacy/consent/3/tok123/withdraw",
            "https://example.com/approbation/5/jeton123",
            "https://example.com/rate/tok123/5", "https://example.com/chat/4/invitTok",
            "https://example.com/survey/start/7d4f", "https://example.com/fr_CA/sign/1/x",
            # Keys anywhere in the path, the query or the fragment.
            "https://example.com/files/Xz8kP2qLmN4rT6yW",
            "https://example.com/f/3f2504e0-4f89-11d3-9a0c-0305e82c3301",
            "https://example.com/f/9a0c0305e82c33019a0c",
            "https://example.com/x/3XzK-9qLm_2PwRt-8VbN_4cJd",
            "https://docs.google.com/document/d/1aBcDeFgHiJkLmNoPqRsTuVwXyZ0123456789abcdEFG/edit",
            "https://na3.docusign.net/Signing/EmailStart.aspx?a=3f2504e0-4f89-11d3-9a0c-0305e82c3301",
            "https://paste.example.com/?6f1e2c3d4b5a6978#9xKq2LmPz4RtYw8VbN3cJd7FhGs5Ae1U",
            "https://example.com/x?id=1#Xk9fQ2LmP0aZ7vB3",
            # Secret parameter names.
            "https://zoom.us/j/123?pwd=abc", "https://example.com/x?apikey=SECRET",
            "https://example.com/x?api_key=SECRET", "https://example.com/x?accessToken=SECRET",
            "https://example.com/x?resetToken=SECRET", "https://example.com/x?ticket=SECRET",
            "https://example.com/x?X-Amz-Credential=c", "https://example.com/x?sv=2020&sig=abc",
            # Short names, when their value looks like a key.
            "https://example.com/x?k=Xk9fQ2Lm", "https://example.com/x?t=Ab12Cd34Ef",
            "https://example.com/x?a=1b2c-3d4e",
            # A user or a password in the address.
            "https://user:pass@example.com/x", "https://user@example.com/x",
        )
        for url in secrets:
            self.assertFalse(ok(url), url)

    def test_ordinary_links_stay_rewritable(self):
        """The thresholds leave ordinary links alone."""
        ok = self.env["bf.mail.link.rewrite"]._is_rewritable
        for url in (
                "https://www.symbifox.com/guide/", "https://www.symbifox.com/guide/chapitre-x",
                "https://example.com/blog/nos-nouvelles-1/comment-choisir-un-logiciel-2024-12",
                "https://example.com/Guide-De-Demarrage-Rapide",
                "https://example.com/odoo/all-tasks/42",
                "https://example.com/web#id=12&model=project.task&view_type=form&menu_id=139",
                "https://example.com/appointment/consultation-30-min",
                "https://www.youtube.com/watch?v=dQw4w9WgXcQ", "https://youtu.be/dQw4w9WgXcQ?t=42",
                "https://example.com/x?a=1", "https://example.com/x?t=1700000000",
                "https://example.com/x?t=SECRET", "https://example.com/shop/product-42?page=2",
                "https://www.linkedin.com/in/jane-doe-1a2b3c4d/"):
            self.assertTrue(ok(url), url)

    def test_talk_and_share_hosts(self):
        """Nextcloud Talk, Canva and WeTransfer short links."""
        ok = self.env["bf.mail.link.rewrite"]._is_rewritable
        for url in ("https://cloud.example.net/call/ab12cd34",
                    "https://cloud.example.net/index.php/call/ab12cd34#/",
                    "https://cloud.example.net/index.php/call/ab12cd34/recording",
                    "https://canva.link/abcdefghijklmno", "https://www.canva.link/abc",
                    "https://we.tl/t-AbCdEfGhIj", "https://WE.TL./t-x"):
            self.assertFalse(ok(url), url)
        for url in ("https://example.com/callback", "https://example.com/call",
                    "https://www.canva.com/", "https://cloud.example.net/apps/files/",
                    "https://www.notwe.tl/page"):
            self.assertTrue(ok(url), url)

    def test_path_normalised_before_the_prefixes(self):
        """The path as the server routes it."""
        ok = self.env["bf.mail.link.rewrite"]._is_rewritable
        for url in ("https://h.example.invalid//s/abc123", "https://h.example.invalid/%73/abc123",
                    "https://h.example.invalid/s%2Fabc123", "https://h.example.invalid/s%252Fabc123",
                    "https://h.example.invalid/./s/abc123", "https://h.example.invalid/x/../s/abc123",
                    "https://h.example.invalid/x/%2e%2e/s/abc123",
                    "https://h.example.invalid/s;x=1/abc123", "https://h.example.invalid/es_419/s/abc123",
                    "https://h.example.invalid/S/abc123", "https://h.example.invalid/s\\abc123",
                    "https://h.example.invalid/fr_CA//sign/1/x", "https://h.example.invalid//r/abc",
                    "https://h.example.invalid/x/%2E%2E/web/reset_password",
                    "https://h.example.invalid/my/tasks/12?x=1;access_token=abc"):
            self.assertFalse(ok(url), url)
        for url in ("https://h.example.invalid/a/../guide", "https://h.example.invalid/docs;v=2/guide",
                    "https://h.example.invalid/es_419/blog", "https://h.example.invalid/s/",
                    "https://h.example.invalid/s"):
            self.assertTrue(ok(url), url)

