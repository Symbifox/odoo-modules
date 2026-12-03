import os

from odoo.tests import TransactionCase, tagged

from odoo.addons.bluefox_branding.hooks import (
    _extract_templates_from_xml, _get_active_langs, apply_bridge_overrides,
)

ICI = os.path.dirname(os.path.dirname(__file__))
ATTENDUS = {"helpdesk_mgmt.assignment_email_template", "helpdesk_mgmt.closed_ticket_template", "helpdesk_mgmt.changed_stage_template"}


@tagged("post_install", "-at_install")
class TestBridgeTemplates(TransactionCase):

    def test_files_carry_exactly_this_bridge_templates(self):
        fr = _extract_templates_from_xml(directory=ICI)
        en = _extract_templates_from_xml("mail_template_overrides_en.xml", directory=ICI)
        self.assertEqual(set(fr), ATTENDUS)
        self.assertEqual(set(en), ATTENDUS)
        for xml_id in ATTENDUS:
            self.assertEqual(set(fr[xml_id]), set(en[xml_id]), xml_id)

    def test_bluefox_branding_no_longer_carries_them(self):
        restants = set(_extract_templates_from_xml()) | set(
            _extract_templates_from_xml("mail_template_overrides_en.xml"))
        self.assertFalse(restants & ATTENDUS)

    def test_a_template_written_since_its_creation_is_kept(self):
        tmpl = self.env.ref(sorted(ATTENDUS)[0])
        self.env.cr.execute(
            "UPDATE mail_template SET create_date = now() - interval '1 day', write_date = now() "
            "WHERE id = %s", (tmpl.id,))
        tmpl.invalidate_recordset()
        tmpl.with_context(lang="en_US").body_html = "<p>Retouche du locataire</p>"
        apply_bridge_overrides(self.env, ICI)
        self.assertIn("Retouche du locataire", tmpl.with_context(lang="en_US").body_html)

    def test_an_untouched_template_is_written_in_each_language(self):
        # Chaque langue ACTIVE reçoit son texte (le français pour fr_*, l'anglais
        # sinon). Le sujet est d'abord effacé : sur une base déjà à la marque, il
        # porterait déjà le texte attendu et l'essai ne mesurerait rien.
        self.env["res.lang"]._activate_lang("fr_CA")
        langs = _get_active_langs(self.env)
        tmpl = self.env.ref(sorted(ATTENDUS)[0])
        xml_id = tmpl.get_external_id()[tmpl.id]
        for lang in langs:
            tmpl.with_context(lang=lang).subject = "Sujet d'origine"
        tmpl.flush_recordset()
        self.env.cr.execute(
            "UPDATE mail_template SET create_date = now(), write_date = now() WHERE id = %s",
            (tmpl.id,))
        tmpl.invalidate_recordset()
        fr = _extract_templates_from_xml(directory=ICI)[xml_id]
        en = _extract_templates_from_xml("mail_template_overrides_en.xml", directory=ICI)[xml_id]
        self.assertGreaterEqual(apply_bridge_overrides(self.env, ICI), 1)
        for lang in langs:
            attendu = fr if lang.startswith("fr") else en
            self.assertEqual(tmpl.with_context(lang=lang).subject, attendu["subject"], lang)
