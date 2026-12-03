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


@tagged("post_install", "-at_install")
class TestCommonAreasNotice(CameraCase):
    """18.0.1.1.0 : l'avis et le résumé nomment les aires communes, et la
    migration ne réécrit que les textes encore intacts de la 18.0.1.0.0."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.notice = cls.env.ref("bf_property_camera_privacy.notice_property_video_surveillance")
        cls.purpose = cls.env.ref("bf_property_camera_privacy.purpose_property_video_surveillance")
        cls.mod = cls.migration()
        cls.OLD = cls.mod.OLD

    @classmethod
    def migration(cls):
        import importlib.util
        from odoo.modules.module import get_module_path
        path = "%s/migrations/18.0.1.1.0/post-migrate.py" % get_module_path(
            "bf_property_camera_privacy")
        spec = importlib.util.spec_from_file_location("bf_cam_priv_110", path)
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        return mod

    def html(self, text):
        return "<p>%s</p>" % text

    def set_old(self, **summary):
        """Les textes de la 18.0.1.0.0, en entier ; `summary` en remplace des langues."""
        import json
        self.notice.write({"body_fr": self.html(self.OLD["OLD_BODY_FR"]),
                           "body_en": self.html(self.OLD["OLD_BODY_EN"])})
        values = {"en_US": self.html(self.OLD["OLD_SUMMARY_FR"]),
                  "en_CA": self.html(self.OLD["OLD_SUMMARY_EN"])}
        values.update(summary)
        self.env.flush_all()
        self.env.cr.execute(
            "UPDATE privacy_purpose SET plain_language_summary = %s::jsonb WHERE id = %s",
            (json.dumps(values), self.purpose.id))
        self.purpose.invalidate_recordset()

    def run_migration(self):
        self.mod.migrate(self.env.cr, "18.0.1.0.0")
        self.notice.invalidate_recordset()

    def summary(self):
        self.env.flush_all()
        self.env.cr.execute("SELECT plain_language_summary FROM privacy_purpose WHERE id = %s",
                            (self.purpose.id,))
        return self.env.cr.fetchone()[0]

    def test_the_texts_name_the_common_areas(self):
        self.assertIn("aires communes", str(self.notice.body_fr))
        self.assertIn("toilette ou un vestiaire", str(self.notice.body_fr))
        self.assertIn("common areas", str(self.notice.body_en))
        self.assertIn("washroom", str(self.notice.body_en))
        self.assertIn("aires communes", self.summary()["en_US"])

    def test_the_migration_rewrites_the_whole_old_text(self):
        self.set_old(fr_CA=self.html(self.OLD["OLD_SUMMARY_FR"]))
        self.run_migration()
        self.assertIn("aires communes", str(self.notice.body_fr))
        self.assertIn("common areas", str(self.notice.body_en))
        values = self.summary()
        self.assertIn("aires communes", values["en_US"])
        self.assertIn("aires communes", values["fr_CA"])
        # Retraduit depuis le catalogue : anglais, et le terme neuf aussi.
        self.assertIn("common areas, such as the lobby, the parking garage",
                      " ".join(values["en_CA"].split()))
        self.assertIn("The organisation uses no facial recognition.", values["en_CA"])
        self.assertNotIn("aires communes", values["en_CA"])

    def test_a_late_edit_of_the_notice_is_kept(self):
        self.set_old()
        edited = self.OLD["OLD_BODY_FR"].replace(
            "s'effacent d'elles-mêmes après la durée fixée par l'organisation",
            "s'effacent après 7 jours (réglage de notre enregistreur)")
        self.assertNotEqual(edited, self.OLD["OLD_BODY_FR"])
        self.notice.body_fr = self.html(edited)
        self.run_migration()
        self.assertIn("7 jours (réglage de notre enregistreur)", str(self.notice.body_fr))
        self.assertNotIn("aires communes", str(self.notice.body_fr))
        self.assertIn("common areas", str(self.notice.body_en))

    def test_a_summary_edited_in_any_language_is_kept(self):
        late_fr = self.OLD["OLD_SUMMARY_FR"].replace("30 jours", "15 jours (notre politique)")
        late_en = self.OLD["OLD_SUMMARY_EN"].replace("30 days", "15 days (our policy)")
        self.assertNotEqual(late_fr, self.OLD["OLD_SUMMARY_FR"])
        self.assertNotEqual(late_en, self.OLD["OLD_SUMMARY_EN"])
        for edit in ({"en_US": self.html(late_fr)}, {"en_CA": self.html(late_en)},
                     {"fr_CA": self.html(late_fr)}):
            self.set_old(**edit)
            before = self.summary()
            self.run_migration()
            self.assertEqual(self.summary(), before, edit)

    def test_running_it_again_changes_and_warns_nothing(self):
        self.set_old()
        self.run_migration()
        notice, summary = (self.notice.body_fr, self.notice.body_en), self.summary()
        with self.assertNoLogs(self.mod._logger.name, "WARNING"):
            self.run_migration()
        self.assertEqual((self.notice.body_fr, self.notice.body_en), notice)
        self.assertEqual(self.summary(), summary)

    def test_an_empty_text_does_not_break_it(self):
        self.set_old()
        self.notice.write({"body_en": False})
        self.env.cr.execute("UPDATE privacy_purpose SET plain_language_summary = NULL "
                            "WHERE id = %s", (self.purpose.id,))
        self.purpose.invalidate_recordset()
        self.run_migration()
        self.assertIn("aires communes", str(self.notice.body_fr))
        self.assertFalse(self.notice.body_en)
        self.assertIsNone(self.summary())
