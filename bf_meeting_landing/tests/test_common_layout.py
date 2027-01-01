"""The module's four own emails take the common email layout
(bf_onboarding_base.bf_mail_layout) instead of drawing their own small shell."""

import re
from unittest.mock import patch

from odoo.tests import TransactionCase, new_test_user, tagged

from ..models.landing_access import SENTIER_INK, brand_values, layout_lang
from .test_acces import _Fixture

# Traces of the shell these emails drew until 18.0.2.5.0.
OLD_SHELL = ("max-height:30px", "border-radius:8px 8px 0 0", "max-width:560px")
TEMPLATES = {
    "bf_meeting_landing.mail_access_code": {"code": "123456", "minutes": 30},
    "bf_meeting_landing.mail_access_given": {"url": "https://x.test/rencontre/acces/1",
                                             "meeting": "Rencontre"},
    "bf_meeting_landing.mail_resend": {"kind": "agenda", "title": "Rencontre",
                                       "when": "lundi", "url": "https://x.test/rencontre/t",
                                       "pdf": True, "sensitive": False},
}
STYLE = re.compile(r'style="([^"]*)"')


@tagged("post_install", "-at_install")
class TestCommonLayout(_Fixture, TransactionCase):

    def setUp(self):
        super().setUp()
        self._base()
        self.company = self.env.company
        self.Otp = self.env["bf.meeting.landing.otp"]

    def _standalone(self, template, en=False):
        values = {"_en": en, **TEMPLATES[template], **brand_values(self.company)}
        mail = self.Otp._bf_standalone_mail("lecteur@essai.test", self.company,
                                            "Essai", template, values)
        self.assertTrue(mail, template)
        return str(mail.body_html)

    def _assert_in_layout(self, body, label):
        for trace in OLD_SHELL:
            self.assertNotIn(trace, body, f"{label}: old shell ({trace})")
        # The layout is there: its footer names the company, once.
        self.assertIn(self.company.name, body, label)
        self.assertEqual(body.count("Bonjour,") + body.count("Hello,"), 1, label)
        # A button carries its background AND its white text in one style.
        buttons = [st for st in STYLE.findall(body) if "inline-block" in st]
        if "code" not in label:
            self.assertTrue(buttons, f"{label}: no button found")
        for style in buttons:
            self.assertIn("background-color:#", style, f"{label}: {style}")
            self.assertIn("color:#FFFFFF", style, f"{label}: {style}")
        if "bf_mail_sentier" in self.company._fields and self.company.bf_mail_sentier:
            self.assertIn("/bf_sentier/static/src/img/bandeau_courriel.png", body, label)
            # Made absolute: a mailbox has no base URL.
            self.assertNotIn('src="/bf_sentier/', body, label)
        # No local link left: a mailbox has no base URL (logo included).
        self.assertNotIn('src="/', body, label)

    def test_standalone_mails_take_the_common_layout(self):
        for template in TEMPLATES:
            for en in (False, True):
                self._assert_in_layout(self._standalone(template, en), f"{template} en={en}")

    def test_sentier_and_plain_layouts(self):
        if "bf_mail_sentier" not in self.company._fields:
            self.skipTest("bf_sentier is not installed")
        for flag in (True, False):
            self.company.bf_mail_sentier = flag
            body = self._standalone("bf_meeting_landing.mail_resend")
            self._assert_in_layout(body, f"sentier={flag}")
            self.assertEqual("bandeau_courriel.png" in body, flag)
            if flag:
                self.assertIn(f"background-color:{SENTIER_INK}", body)

    def test_mail_keeps_no_record(self):
        values = {"_en": False, **TEMPLATES["bf_meeting_landing.mail_access_code"],
                  **brand_values(self.company)}
        mail = self.Otp._bf_standalone_mail("lecteur@essai.test", self.company,
                                            "Essai", "bf_meeting_landing.mail_access_code",
                                            values)
        self.assertFalse(mail.model)
        self.assertTrue(mail.auto_delete)

    def test_link_only_takes_the_common_layout(self):
        agenda = self._agenda()
        mail = self.env["mail.mail"].create({
            "model": "meeting.agenda", "res_id": agenda.id,
            "subject": "Ordre du jour : TITRE-SECRET-essai",
            "body_html": "<p>OBJECTIF-SENSIBLE-essai</p>",
            "recipient_ids": [(6, 0, self.guest.ids)],
        })
        (out,) = mail._prepare_outgoing_list()
        body = str(out["body"])
        self.assertNotIn("OBJECTIF-SENSIBLE-essai", body)
        self.assertNotIn("TITRE-SECRET-essai", body)
        self.assertIn("protégée", body)
        self._assert_in_layout(body, "link only")

    def test_rendered_for_a_user_who_cannot_read_the_company(self):
        """The organizer who gives access may not have the company among
        theirs: the layout is still rendered."""
        other = self.env["res.company"].create({"name": "Autre essai"})
        user = new_test_user(self.env, login="decideur-essai", groups="base.group_user",
                             company_id=other.id, company_ids=[(6, 0, other.ids)])
        self.env.invalidate_all()
        for en in (False, True):
            values = {"_en": en, **TEMPLATES["bf_meeting_landing.mail_access_given"],
                      **brand_values(self.company)}
            mail = self.Otp.with_user(user)._bf_standalone_mail(
                "lecteur@essai.test", self.company.with_user(user), "Essai",
                "bf_meeting_landing.mail_access_given", values)
            self.assertTrue(mail)
            self._assert_in_layout(str(mail.sudo().body_html), f"other user en={en}")

    def test_layout_follows_the_readers_language(self):
        """The tagline is translatable: an English reader gets the English one
        (en_CA may be active where en_US is not)."""
        active = [c for c, _n in self.env["res.lang"].get_installed()]
        # Expected language written here, not read from layout_lang (which is
        # what is measured): a base with fr_CA and en_CA active, not en_US.
        if "brand_email_tagline" not in self.company._fields \
                or "fr_CA" not in active or "en_CA" not in active:
            self.skipTest("needs bluefox_branding, fr_CA and en_CA")
        self.company.update_field_translations("brand_email_tagline", {
            "fr_CA": "DEVISE-FR-ESSAI", "en_CA": "DEVISE-EN-ESSAI"})
        english = self._standalone("bf_meeting_landing.mail_resend", en=True)
        french = self._standalone("bf_meeting_landing.mail_resend", en=False)
        self.assertIn("DEVISE-EN-ESSAI", english)
        self.assertNotIn("DEVISE-FR-ESSAI", english)
        self.assertIn("DEVISE-FR-ESSAI", french)

    def test_layout_language_is_always_active(self):
        active = [c for c, _n in self.env["res.lang"].get_installed()]
        self.company.partner_id.lang = active[0]
        for en in (False, True):
            self.assertIn(layout_lang(self.env, self.company, en), active + [self.env.lang])

    def test_layout_failure_still_sends_the_content(self):
        with patch("odoo.addons.bf_meeting_landing.models.landing_access.envelop",
                   side_effect=ValueError("boom")):
            body = self._standalone("bf_meeting_landing.mail_access_code")
        self.assertIn("123456", body)

    def test_link_only_english_and_brand_preview(self):
        agenda = self._agenda()
        # The link only speaks the agenda's language (its `lang`), else the organizer's.
        english = layout_lang(self.env, self.company, True)
        if "lang" in agenda._fields:
            agenda.lang = english
        organizer = self.event.user_id.sudo()
        organizer.lang = english
        organizer.bf_landing_sensitive_preview = False
        for preview in ("title", "brand"):
            (organizer.company_id or self.env.company).sudo() \
                .bf_landing_sensitive_preview = preview
            mail = self.env["mail.mail"].create({
                "model": "meeting.agenda", "res_id": agenda.id,
                "subject": "Ordre du jour : TITRE-SECRET-essai",
                "body_html": "<p>OBJECTIF-SENSIBLE-essai</p>",
                "recipient_ids": [(6, 0, self.guest.ids)],
            })
            (out,) = mail._prepare_outgoing_list()
            body = str(out["body"])
            self.assertNotIn("OBJECTIF-SENSIBLE-essai", body)
            self._assert_in_layout(body, f"link only {preview}")
            self.assertIn("protected", body)
            self.assertNotIn("Confidentialité", body)
