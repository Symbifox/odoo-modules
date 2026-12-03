from odoo.tests import tagged

from odoo.addons.bf_property_camera.tests.test_camera import CameraCase


@tagged("post_install", "-at_install")
class TestCameraPrivacy(CameraCase):

    def test_the_purpose_and_its_notice_exist_in_both_languages(self):
        purpose = self.env.ref("bf_property_camera_privacy.purpose_property_video_surveillance")
        self.assertFalse(purpose.requires_consent)
        notice = self.env.ref("bf_property_camera_privacy.notice_property_video_surveillance")
        self.assertIn("30 jours", str(notice.body_fr))
        self.assertIn("30 days", str(notice.body_en))
        self.assertIn("reconnaissance faciale", str(notice.body_fr))

    def test_same_retention_no_warning(self):
        self.assertEqual(self.cam.retention_declared, 30)
        self.assertFalse(self.cam.retention_warning)

    def test_a_longer_retention_is_shown(self):
        self.cam.retention_days = 60
        self.assertIn("60", self.cam.retention_warning)
        self.assertIn("30", self.cam.retention_warning)

    def test_no_retention_is_shown(self):
        self.cam.retention_days = 0
        self.assertTrue(self.cam.retention_warning)

    def test_live_only_has_nothing_to_keep(self):
        self.cam.write({"recording_mode": "live_only", "retention_days": 0})
        self.assertFalse(self.cam.retention_warning)

    def test_a_company_policy_wins_over_the_common_one(self):
        purpose = self.env.ref("bf_property_camera_privacy.purpose_property_video_surveillance")
        self.env["privacy.retention.policy"].create({
            "purpose_id": purpose.id, "company_id": self.cam.company_id.id,
            "retention_days": 14, "trigger_on": "expiration",
            "destruction_method": "delete"})
        self.cam.invalidate_recordset()
        self.assertEqual(self.cam.retention_declared, 14)
        self.assertTrue(self.cam.retention_warning)

    def test_without_policy_it_says_so(self):
        self.env.ref("bf_property_camera_privacy.retention_property_video_surveillance").active = False
        self.cam.invalidate_recordset()
        self.assertIn("Aucune politique", self.cam.retention_warning)

    def test_r1_the_journal_has_its_own_purpose_and_period(self):
        self.assertEqual(self.org.camera_log_retention_declared, 365)
        self.assertFalse(self.org.camera_log_retention_warning)
        self.org.camera_log_retention_days = 90
        self.assertIn("90", self.org.camera_log_retention_warning)
        images = self.env.ref("bf_property_camera_privacy.retention_property_video_surveillance")
        self.assertNotIn("Journal", images.data_categories)

    def test_r1_the_notice_names_correction_and_sound(self):
        notice = self.env.ref("bf_property_camera_privacy.notice_property_video_surveillance")
        self.assertIn("corriger", str(notice.body_fr))
        self.assertIn("son", str(notice.body_fr))
        self.assertIn("corrected", str(notice.body_en))
        self.assertIn("sound", str(notice.body_en))

    def test_r2_the_notice_states_undertakings(self):
        notice = self.env.ref("bf_property_camera_privacy.notice_property_video_surveillance")
        self.assertIn("n'utilise aucune reconnaissance faciale", str(notice.body_fr))
        self.assertIn("uses no facial", str(notice.body_en))
        self.assertNotIn("Seules les personnes que l'organisation a nommées peuvent", str(notice.body_fr))
