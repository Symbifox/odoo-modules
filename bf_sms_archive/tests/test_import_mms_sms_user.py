"""A "SMS User" who is not "SMS Manager" imports their MMS.

Odoo 18.0.20261124 hardened ``ir.attachment.write``: when only ``res_id`` (or
only ``res_model``) changes, it now checks WRITE access on the target record.
The import wizard creates each MMS attachment with ``res_id`` 0, then points it
at the MMS part it has just created. A SMS User only has read and create on
``sms.archive.mms.part``: on the new core the re-pointing raised, the error was
swallowed, and the attachment stayed orphaned (``res_id`` 0), readable by its
creator alone, while the part pointed at it.

What these tests prove, on the importing user's own rights:

* a SMS User who is not SMS Manager imports an MMS: its attachment is attached
  to its part, and the summary counts one MMS attachment;
* a part that fails before its attachment is written (invalid base64) or after
  (the part's creation refuses) leaves no attachment behind, the summary counts
  it as not imported, and the valid part of the same file still goes through;
* the fix grants nothing more: the user still cannot point an attachment at
  another part by themselves;
* an SVG part never keeps its ``image/svg+xml`` type. The core enforces this on
  the real user even under sudo (``_check_contents`` reads
  ``sudo(False)``): this test guards the property, not the absence of sudo.

What they do not prove: the disk and Nextcloud imports. They run as the
configured watch user (``bf_sms_archive.*_watch_user_id``, uid 2 by default),
not as the superuser, and go through the same ``_flush_batch``: the same fix
covers them, but no test drives them here.
"""

import base64
from unittest.mock import patch

from odoo.exceptions import AccessError, ValidationError
from odoo.tests import TransactionCase, new_test_user, tagged

PNG = "iVBORw0KGgo="  # the 8-byte PNG signature, valid base64
BROKEN = "abc"  # "Incorrect padding": refused before the attachment is written
SVG = base64.b64encode(b'<svg xmlns="http://www.w3.org/2000/svg"/>').decode()


def _xml(*mms):
    body = "".join(mms)
    return (
        "<?xml version='1.0' encoding='UTF-8'?>"
        f'<smses count="{len(mms)}" backup_set="essai-mms">{body}</smses>'
    ).encode()


def _mms(date_ms, data, name="photo.png", text="Photo", ct="image/png"):
    return (
        f'<mms date="{date_ms}" msg_box="1" address="+15145550199" '
        f'contact_name="Essai MMS"><parts>'
        f'<part seq="0" ct="text/plain" text="{text}"/>'
        f'<part seq="1" ct="{ct}" cl="{name}" data="{data}"/>'
        f"</parts></mms>"
    )


@tagged("post_install", "-at_install")
class TestImportMmsSmsUser(TransactionCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.user = new_test_user(
            cls.env, login="essai.sms.user@bench.invalid",
            groups="base.group_user,bf_sms_archive.group_sms_user",
            email="essai.sms.user@bench.invalid", lang="en_US")

    def setUp(self):
        super().setUp()
        # The premise: SMS User, NOT SMS Manager. If a group change ever made
        # them manager, these tests would stop measuring anything.
        self.assertFalse(self.user.has_group("bf_sms_archive.group_sms_manager"))

    def _import(self, xml):
        wizard = self.env["sms.archive.import.wizard"].with_user(self.user).create({
            "file_data": base64.b64encode(xml),
            "file_name": "sms-essai.xml",
        })
        wizard.action_import()
        return wizard.result_message

    def _parts(self):
        return self.env["sms.archive.mms.part"].sudo().search([
            ("message_id.owner_id", "=", self.user.id),
        ])

    def _attachments(self, name):
        return self.env["ir.attachment"].sudo().search([
            ("name", "=", name), ("create_uid", "=", self.user.id),
        ])

    def test_sms_user_attaches_mms(self):
        summary = self._import(_xml(_mms("1764200000000", PNG)))

        parts = self._parts()
        self.assertEqual(len(parts), 1)
        att = parts.attachment_id
        self.assertEqual((att.res_model, att.res_id), ("sms.archive.mms.part", parts.id))
        self.assertIn("MMS attachments: 1", summary)
        self.assertNotIn("not imported", summary)
        # The user reads their own MMS through the part.
        self.assertEqual(
            parts.with_user(self.user).attachment_id.with_user(self.user).raw,
            base64.b64decode(PNG))

    def test_part_refused_before_write_is_counted(self):
        summary = self._import(_xml(
            _mms("1764200000000", BROKEN, name="broken.png", text="Broken"),
            _mms("1764200001000", PNG),
        ))

        self.assertEqual(self._parts().mapped("filename"), ["photo.png"])
        self.assertFalse(self._attachments("broken.png"))
        self.assertIn("MMS attachments: 1", summary)
        self.assertIn("MMS attachments not imported: 1", summary)

    def test_part_failing_after_attachment_leaves_no_orphan(self):
        # The attachment row exists by the time the part is created: make the
        # part's creation refuse, for one file name only.
        Part = type(self.env["sms.archive.mms.part"])
        create = Part.create

        def refusing_create(records, vals_list):
            vals = vals_list if isinstance(vals_list, list) else [vals_list]
            if any(v.get("filename") == "refused.png" for v in vals):
                raise ValidationError("refused for the test")
            return create(records, vals_list)

        with patch.object(Part, "create", refusing_create):
            summary = self._import(_xml(
                _mms("1764200000000", PNG, name="refused.png", text="Refused"),
                _mms("1764200001000", PNG),
            ))

        self.assertEqual(self._parts().mapped("filename"), ["photo.png"])
        self.assertFalse(self._attachments("refused.png"))
        self.assertIn("MMS attachments: 1", summary)
        self.assertIn("MMS attachments not imported: 1", summary)

    def test_user_cannot_repoint_an_attachment_themselves(self):
        self._import(_xml(
            _mms("1764200000000", PNG),
            _mms("1764200001000", PNG, name="other.png", text="Other"),
        ))
        parts = self._parts().sorted("id")
        self.assertEqual(len(parts), 2)
        att = parts[0].attachment_id.with_user(self.user)
        with self.assertRaises(AccessError):
            att.write({"res_id": parts[1].id})

    def test_svg_mms_never_keeps_svg_type(self):
        self._import(_xml(_mms("1764200000000", SVG, name="pic.svg", ct="image/svg+xml")))
        att = self._parts().attachment_id
        self.assertTrue(att)
        self.assertNotEqual(att.mimetype, "image/svg+xml")
