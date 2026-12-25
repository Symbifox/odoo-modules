"""18.0.16.0.0: the retouch starts from the photo's RAW when, measured on the photo, the RAW
gives back detail its JPG lost in burnt-out whites. The record says which source the retouch used,
and why (written by the retouch script, read-only here)."""
from lxml import etree

from odoo.exceptions import AccessError
from odoo.tests import TransactionCase, new_test_user, tagged

from .test_pages import EV, _setup


@tagged("post_install", "-at_install")
class TestRetouchSource(TransactionCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        _setup(cls.env)
        cls.alex = new_test_user(cls.env, login="alex_l16", groups="base.group_user,bf_photos.group_photo_pages")
        cls.sam = new_test_user(cls.env, login="sam_l16", groups="base.group_user,bf_photos.group_photo_pages")
        cls.C = cls.env["bf.photo.contribution"]

    def _photo(self, user=None, **vals):
        vals.setdefault("filename", f"PXL_l16_{len(self.C.sudo().search([]))}.jpg")
        vals.setdefault("platform", "pexels")
        vals.setdefault("state", "kept")
        vals.setdefault("source_path", f"{EV}/{vals['filename']}")
        return self.C.with_user(user or self.alex).create(vals)

    def test_fields_are_read_only_and_not_copied(self):
        for name in ("source_kind", "source_reason"):
            field = self.C._fields[name]
            self.assertTrue(field.readonly, name)
            self.assertFalse(field.copy, name)
        self.assertEqual([k for k, _label in self.C._fields["source_kind"].selection], ["jpg", "raw"])

    def test_the_retouch_writes_the_choice_through_the_api(self):
        # the retouch script writes as the photo's author, like nc_path and the texts
        photo = self._photo()
        photo.write({"source_kind": "raw", "source_reason": "RAW : relief retrouvé dans le blanc brûlé"})
        self.assertEqual(photo.source_kind, "raw")
        self.assertIn("blanc brûlé", photo.source_reason)
        self.assertFalse(photo.copy().source_kind, "a copy was not retouched yet")

    def test_the_choice_stays_private(self):
        photo = self._photo(source_kind="raw", source_reason="relief 2 -> 18")
        with self.assertRaises(AccessError):
            photo.with_user(self.sam).read(["source_reason"])

    def test_the_form_shows_the_choice_only_once_made(self):
        arch = etree.fromstring(self.C.with_user(self.alex).get_view(view_type="form")["arch"])
        for name in ("source_kind", "source_reason"):
            nodes = arch.xpath(f"//field[@name='{name}']")
            self.assertTrue(nodes, f"{name} is on the form")
            self.assertIn("not source_kind", nodes[0].get("invisible", ""), name)
