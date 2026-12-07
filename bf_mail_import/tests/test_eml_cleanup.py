"""The import wizard no longer leaves its .eml behind.

An .eml uploaded in the wizard is an ir.attachment with res_id 0. Before
18.0.1.5.2 nothing deleted it. What these tests prove:

* an import deletes the uploaded files, and so does a reset;
* opening the wizard deletes the caller's OWN files left by an abandoned
  wizard, once older than a day, and nothing else: not a fresh upload (another
  tab), not a colleague's, not an attachment that belongs to a record;
* an attachment linked to the wizard by RPC (any record's, or a colleague's
  upload) is never deleted; a file that failed to import is left to the purge.
"""

import base64

from odoo.tests import new_test_user, tagged
from odoo.tests.common import TransactionCase

EML = (
    b"From: sender@example.invalid\r\n"
    b"To: receiver@example.invalid\r\n"
    b"Subject: essai cleanup\r\n"
    b"Date: Tue, 24 Nov 2026 10:00:00 -0500\r\n"
    b"Message-ID: <essai-cleanup@example.invalid>\r\n"
    b"\r\n"
    b"Body of the test message.\r\n"
)


@tagged("post_install", "-at_install")
class TestEmlCleanup(TransactionCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.author = new_test_user(
            cls.env, login="essai.eml.author@example.invalid",
            groups="base.group_user,base.group_partner_manager",
            email="essai.eml.author@example.invalid")
        cls.colleague = new_test_user(
            cls.env, login="essai.eml.colleague@example.invalid",
            groups="base.group_user,base.group_partner_manager",
            email="essai.eml.colleague@example.invalid")
        cls.partner = cls.env["res.partner"].create({"name": "essai target"})
        cls.Wizard = cls.env["bf.mail.import.wizard"]

    def _upload(self, user, name="essai.eml"):
        """What the many2many_binary widget does: an attachment, res_id 0."""
        return self.env["ir.attachment"].with_user(user).create({
            "name": name,
            "datas": base64.b64encode(EML),
            "res_model": "bf.mail.import.wizard",
            "res_id": 0,
        })

    def _age(self, attachments, days):
        self.env.flush_all()
        self.env.cr.execute(
            "UPDATE ir_attachment SET create_date = now() - make_interval(days => %s) "
            "WHERE id IN %s", (days, tuple(attachments.ids)))
        self.env.invalidate_all()

    def _wizard(self, user, files):
        return self.Wizard.with_user(user).with_context(
            active_model="res.partner", active_id=self.partner.id,
        ).create({"eml_files": [(6, 0, files.ids)]})

    def test_an_import_deletes_its_files(self):
        upload = self._upload(self.author)
        wizard = self._wizard(self.author, upload)
        wizard.action_import()
        self.assertEqual(wizard.state, "done")
        self.assertIn("essai.eml", wizard.import_result)
        self.assertFalse(upload.exists(), "the imported .eml is still stored")

    def test_a_reset_deletes_its_files(self):
        upload = self._upload(self.author)
        wizard = self._wizard(self.author, upload)
        wizard.action_reset()
        self.assertFalse(upload.exists(), "the .eml survives a reset")

    def test_opening_the_wizard_deletes_only_my_old_leftovers(self):
        mine_old = self._upload(self.author, "mine-old.eml")
        mine_fresh = self._upload(self.author, "mine-fresh.eml")
        theirs_old = self._upload(self.colleague, "theirs-old.eml")
        on_record = self.env["ir.attachment"].with_user(self.author).create({
            "name": "on-record.eml", "datas": base64.b64encode(EML),
            "res_model": "res.partner", "res_id": self.partner.id,
        })
        self._age(mine_old | theirs_old | on_record, 2)

        self.Wizard.with_user(self.author).with_context(
            active_model="res.partner", active_id=self.partner.id,
        ).default_get(["target_reference"])

        self.assertFalse(mine_old.exists(), "my day-old leftover is kept")
        self.assertTrue(mine_fresh.exists(), "a fresh upload (another tab) is deleted")
        self.assertTrue(theirs_old.exists(), "a colleague's file is deleted")
        self.assertTrue(on_record.exists(), "a record's attachment is deleted")

    def test_an_attachment_linked_by_rpc_is_never_deleted(self):
        """eml_files checks no access on what it links: only uploads go."""
        upload = self._upload(self.author)
        theirs = self.env["ir.attachment"].with_user(self.colleague).create({
            "name": "invoice.eml", "datas": base64.b64encode(EML),
            "res_model": "res.partner", "res_id": self.partner.id,
        })
        mine_on_record = self.env["ir.attachment"].with_user(self.author).create({
            "name": "kept.eml", "datas": base64.b64encode(EML),
            "res_model": "res.partner", "res_id": self.partner.id,
        })
        wizard = self._wizard(self.author, upload | theirs | mine_on_record)
        wizard.action_reset()
        self.assertFalse(upload.exists(), "the upload survives a reset")
        self.assertTrue(theirs.exists(), "a colleague's attachment is deleted")
        self.assertTrue(mine_on_record.exists(), "a record's attachment is deleted")

        upload = self._upload(self.author, "again.eml")
        wizard = self._wizard(self.author, upload | theirs)
        wizard.action_import()
        self.assertFalse(upload.exists(), "the imported upload is still stored")
        self.assertTrue(theirs.exists(), "an import deletes a colleague's attachment")

    def test_a_file_that_failed_is_left_to_the_purge(self):
        good = self._upload(self.author, "good.eml")
        bad = self._upload(self.author, "bad.txt")
        wizard = self._wizard(self.author, good | bad)
        wizard.action_import()
        self.assertIn("bad.txt", wizard.import_result)
        self.assertFalse(good.exists(), "the imported .eml is still stored")
        self.assertTrue(bad.exists(), "a file that failed is deleted with the others")

    def test_a_colleagues_upload_linked_by_rpc_is_never_deleted(self):
        """The upload of an abandoned wizard of B, linked by A: B's, not A's."""
        theirs = self._upload(self.colleague, "theirs.eml")
        mine = self._upload(self.author, "mine.eml")
        wizard = self._wizard(self.author, theirs | mine)
        wizard.action_reset()
        self.assertFalse(mine.exists(), "the author's upload survives a reset")
        self.assertTrue(theirs.exists(), "a colleague's upload is deleted by a reset")

    def test_a_leftover_uploaded_after_a_reset_is_purged_too(self):
        """After a reset, an upload carries the wizard row's id, not 0."""
        old = self._upload(self.author, "after-reset.eml")
        old.sudo().res_id = 999999
        self._age(old, 2)
        self.Wizard.with_user(self.author).with_context(
            active_model="res.partner", active_id=self.partner.id,
        ).default_get(["target_reference"])
        self.assertFalse(old.exists(), "an old upload with a wizard id is kept")
