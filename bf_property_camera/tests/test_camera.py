from datetime import datetime, timedelta

from odoo import fields
from odoo.exceptions import AccessError, UserError, ValidationError
from odoo.tests import tagged
from odoo.tests.common import new_test_user

from odoo.addons.bf_property_access.tests.common import AccessCase
from odoo.addons.bf_property_camera.models.bf_property_camera import stream_url_problem


@tagged("post_install", "-at_install")
class CameraCase(AccessCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.viewer = new_test_user(
            cls.env, login="cam_lecteur", name="Lectrice des images (essai)",
            groups="base.group_user,bf_property_core.group_bf_property_user",
            tz="America/Toronto",
        )
        cls.outsider = new_test_user(
            cls.env, login="cam_autre", name="Autre employé (essai)",
            groups="base.group_user,bf_property_core.group_bf_property_user",
            tz="America/Toronto",
        )
        cls.point = cls.Point.create({
            "name": "Portier nord", "building_id": cls.building.id,
            "point_type": "entrance", "user_id": cls.concierge.id})
        cls.Camera = cls.env["bf.property.camera"]
        cls.cam = cls.Camera.create({
            "name": "Caméra du portier", "building_id": cls.building.id,
            "access_point_id": cls.point.id, "user_id": cls.manager.id,
            "field_of_view": "Le vestibule", "viewer_ids": [(6, 0, cls.viewer.ids)],
            "stream_url": "https://nvr.example.test/camera/1",
        })
        cls.Log = cls.env["bf.property.camera.log"]
        cls.Request = cls.env["bf.property.camera.request"]

    def open_wizard(self, user, kind="consultation", **vals):
        Wiz = self.env["bf.property.camera.open"].with_user(user)
        vals = dict({"camera_id": self.cam.id, "kind": kind, "reason": "maintenance"}, **vals)
        return Wiz.create(vals)

    def make_request(self, **kw):
        vals = {
            "requester_name": "Personne filmée", "organisation_id": self.org.id,
            "camera_ids": [(6, 0, self.cam.ids)], "user_id": self.manager.id,
            "period_from": datetime(2026, 12, 1, 14, 0),
            "period_to": datetime(2026, 12, 1, 15, 0),
            "date_received": self.today,
        }
        vals.update(kw)
        return self.Request.create(vals)


class TestStreamUrl(CameraCase):

    def test_plain_addresses_pass(self):
        for url in ("https://nvr.example.test/camera/1",
                    "http://192.168.1.20:8080/live",
                    "https://cloud.example.test/view?camera=12&tab=live",
            "https://cloud.example.test/view?design=a&keyframe=1&channel=2",
                    False, ""):
            self.assertIsNone(stream_url_problem(self.env, url), url)

    def test_a_secret_in_the_address_is_refused(self):
        for url in ("https://admin:hunter2@nvr.example.test/",
                    "https://admin@nvr.example.test/",
                    "https://nvr.example.test/?token=abc",
                    "https://nvr.example.test/?Access_Token=abc",
                    "https://nvr.example.test/?api-key=abc",
                    "https://nvr.example.test/?pwd=abc",
                    "https://nvr.example.test/?user=admin&camera=1",
                    "https://nvr.example.test/#access_token=abc",
                    "https://nvr.example.test/view?x=1&PASSWORD=2",
                    "https://nvr.example.test/?api_token=abc",
                    "https://nvr.example.test/?X-Auth-Token=abc",
                    "https://nvr.example.test/?AccessKeyId=abc",
                    "https://nvr.example.test/?client_secret=abc",
                    "https://nvr.example.test/?code=abc"):
            self.assertTrue(stream_url_problem(self.env, url), url)

    def test_other_schemes_and_malformed_addresses_are_refused(self):
        for url in ("javascript:alert(1)", "rtsp://nvr.example.test/stream",
                    "data:text/html,hi", "ftp://nvr.example.test/",
                    "https://", "https://nvr.example.test:99999/",
                    " https://nvr.example.test/", "https://nvr.example.test/\nx",
                    "https:\\\\nvr.example.test", "//nvr.example.test/"):
            self.assertTrue(stream_url_problem(self.env, url), url)

    def test_the_constraint_blocks_the_write(self):
        with self.assertRaises(ValidationError):
            self.cam.stream_url = "https://admin:pw@nvr.example.test/"

    def test_the_address_is_not_copied_to_the_chatter(self):
        cam = self.cam.with_context(tracking_disable=False)
        Message = self.env["mail.message"].sudo()
        dom = [("model", "=", "bf.property.camera"), ("res_id", "=", cam.id)]
        # La caméra est née dans cette transaction : Odoo ne suit pas un
        # enregistrement « en création ». On clôt ce suivi d'abord, comme le
        # ferait la transaction suivante.
        self.env.cr.precommit.run()
        before = Message.search(dom)
        cam.stream_url = "https://nvr.example.test/camera/2"
        cam.name = "Caméra du portier (renommée)"
        cam.flush_recordset()
        self.env.cr.precommit.run()
        new = Message.search(dom) - before
        bodies = " ".join(new.mapped(
            lambda m: str(m.body) + " ".join(m.tracking_value_ids.mapped(
                lambda t: f"{t.old_value_char} {t.new_value_char}"))))
        # Le témoin : le renommage, lui, est suivi. Sans lui, un suivi qui ne
        # s'écrit jamais ferait passer l'essai.
        self.assertIn("renommée", bodies)
        self.assertNotIn("nvr.example.test", bodies)


class TestWhoSeesWhat(CameraCase):

    def test_the_consultation_group_cannot_read_the_address(self):
        with self.assertRaises(AccessError):
            self.cam.with_user(self.viewer).read(["stream_url"])
        self.assertTrue(self.cam.with_user(self.viewer).has_stream_url)

    def test_the_manager_reads_the_address(self):
        self.assertEqual(self.cam.with_user(self.manager).stream_url,
                         "https://nvr.example.test/camera/1")

    def test_a_viewer_opens_the_stream_and_is_logged(self):
        wiz = self.open_wizard(self.viewer)
        action = wiz.action_confirm()
        self.assertEqual(action["type"], "ir.actions.act_url")
        self.assertEqual(action["url"], "https://nvr.example.test/camera/1")
        log = self.Log.search([("camera_id", "=", self.cam.id)])
        self.assertEqual(len(log), 1)
        self.assertEqual(log.user_id, self.viewer)
        self.assertEqual(log.kind, "consultation")

    def test_someone_not_named_cannot_open_the_stream(self):
        with self.assertRaises(AccessError):
            self.cam.with_user(self.outsider).action_open_stream()
        with self.assertRaises(AccessError):
            self.open_wizard(self.outsider).action_confirm()
        self.assertFalse(self.Log.search([("camera_id", "=", self.cam.id)]))

    def test_the_manager_is_not_a_viewer_by_rank(self):
        with self.assertRaises(AccessError):
            self.open_wizard(self.manager).action_confirm()

    def test_the_log_carries_the_caller_not_a_chosen_name(self):
        self.open_wizard(self.viewer).action_confirm()
        log = self.Log.search([("camera_id", "=", self.cam.id)])
        self.assertEqual(log.user_id, self.viewer)
        # Même en créant en sudo avec un autre nom, le journal prend l'appelant.
        forged = self.Log.with_user(self.viewer).sudo().create({
            "camera_id": self.cam.id, "kind": "consultation", "reason": "maintenance",
            "user_id": self.manager.id, "date": "2020-01-01 00:00:00"})
        self.assertEqual(forged.user_id, self.viewer)
        self.assertGreater(forged.date, datetime(2025, 1, 1))

    def test_the_log_is_append_only(self):
        self.open_wizard(self.viewer).action_confirm()
        log = self.Log.search([("camera_id", "=", self.cam.id)])
        with self.assertRaises(ValidationError):
            # Une écriture que rien d'autre ne refuse.
            log.sudo().write({"recipient": "Quelqu'un"})
        with self.assertRaises(ValidationError):
            log.sudo().unlink()
        with self.assertRaises(AccessError):
            self.Log.with_user(self.viewer).create({
                "camera_id": self.cam.id, "kind": "consultation", "reason": "maintenance"})
        with self.assertRaises(AccessError):
            log.with_user(self.viewer).read(["user_id"])

    def test_a_camera_with_a_log_cannot_be_deleted(self):
        self.open_wizard(self.viewer).action_confirm()
        with self.assertRaises(UserError):
            self.cam.with_user(self.manager).unlink()
        self.assertTrue(self.cam.exists())

    def test_a_wizard_of_someone_else_is_out_of_reach(self):
        wiz = self.open_wizard(self.viewer)
        self.assertFalse(self.env["bf.property.camera.open"].with_user(self.outsider).search(
            [("id", "=", wiz.id)]))

    def test_no_stream_address_means_no_consultation(self):
        self.cam.stream_url = False
        with self.assertRaises(UserError):
            self.open_wizard(self.viewer).action_confirm()
        self.assertFalse(self.Log.search([("camera_id", "=", self.cam.id)]))

    def test_another_company_does_not_see_the_camera(self):
        other = self.env["res.company"].create({"name": "Autre société (essai)"})
        stranger = new_test_user(
            self.env, login="cam_etranger", name="Étranger (essai)",
            groups="base.group_user,bf_property_core.group_bf_property_manager",
            company_id=other.id, company_ids=[(6, 0, other.ids)])
        self.assertFalse(self.Camera.with_user(stranger).search([("id", "=", self.cam.id)]))


class TestCameraRules(CameraCase):

    def test_the_access_point_must_be_in_the_building(self):
        other = self.env["bf.property.building"].create(
            {"name": "Autre immeuble (essai)", "organisation_id": self.org.id})
        with self.assertRaises(ValidationError):
            self.Camera.create({
                "name": "X", "building_id": other.id, "access_point_id": self.point.id,
                "field_of_view": "x"})

    def test_a_viewer_must_have_the_consultation_group(self):
        plain = new_test_user(self.env, login="cam_simple", groups="base.group_user")
        with self.assertRaises(ValidationError):
            self.cam.viewer_ids = [(4, plain.id)]
        portal = new_test_user(self.env, login="cam_portail", groups="base.group_portal")
        with self.assertRaises(ValidationError):
            self.cam.viewer_ids = [(4, portal.id)]

    def test_a_missing_sign_is_flagged(self):
        self.assertTrue(self.cam.sign_missing)
        self.cam.sign_date = self.today
        self.assertFalse(self.cam.sign_missing)

    def test_a_camera_without_a_log_can_be_deleted(self):
        cam = self.Camera.create({
            "name": "Neuve", "building_id": self.building.id,
            "access_point_id": self.point.id, "field_of_view": "x"})
        cam.with_user(self.manager).unlink()
        self.assertFalse(cam.exists())

    def test_the_point_counts_its_cameras(self):
        self.assertEqual(self.point.camera_count, 1)

    def test_an_extraction_says_what_and_to_whom(self):
        with self.assertRaises(ValidationError):
            self.open_wizard(self.viewer, kind="extraction", reason="police",
                             reason_note="Dossier 1").action_confirm()
        self.open_wizard(
            self.viewer, kind="extraction", reason="police", reason_note="Dossier 1",
            period_from=datetime(2026, 12, 1, 14), period_to=datetime(2026, 12, 1, 15),
            recipient="Service de police").action_confirm()
        log = self.Log.search([("camera_id", "=", self.cam.id)])
        self.assertEqual(log.kind, "extraction")
        self.assertEqual(log.recipient, "Service de police")

    def test_an_incident_needs_a_note(self):
        with self.assertRaises(ValidationError):
            self.open_wizard(self.viewer, reason="incident").action_confirm()

    def test_an_access_request_reason_needs_the_request(self):
        with self.assertRaises(ValidationError):
            self.open_wizard(self.viewer, reason="access_request").action_confirm()
        req = self.make_request()
        self.open_wizard(self.viewer, reason="access_request",
                         request_id=req.id).action_confirm()
        self.assertEqual(req.log_ids.user_id, self.viewer)


class TestAccessRequest(CameraCase):

    def test_the_answer_is_due_in_thirty_days(self):
        req = self.make_request()
        self.assertEqual(req.date_due, self.today + timedelta(days=30))
        act = req.activity_ids
        self.assertEqual(len(act), 1)
        self.assertEqual(act.date_deadline, req.date_due)
        self.assertEqual(act.user_id, self.manager)

    def test_a_refusal_must_be_reasoned(self):
        req = self.make_request()
        with self.assertRaises(ValidationError):
            req.action_refuse()
        req.decision_note = "Art. 40 : un tiers serait reconnaissable. Recours : CAI."
        req.action_refuse()
        self.assertEqual(req.state, "refused")
        self.assertEqual(req.date_decision, self.today)
        self.assertFalse(req.activity_ids)

    def test_erasure_before_the_due_date_is_flagged(self):
        now = fields.Datetime.now()
        req = self.make_request(period_from=now - timedelta(hours=2),
                                period_to=now - timedelta(hours=1))
        self.assertTrue(req.erasure_warning)
        self.assertLessEqual(req.images_erased_on, req.date_due)
        self.cam.retention_days = 90
        req.invalidate_recordset()
        self.assertFalse(req.erasure_warning)

    def test_images_already_erased_are_flagged(self):
        req = self.make_request(period_from=datetime(2020, 1, 1, 10),
                                period_to=datetime(2020, 1, 1, 11))
        self.assertIn("effacées", req.erasure_warning)

    def test_a_live_only_camera_has_nothing_to_hand(self):
        self.cam.recording_mode = "live_only"
        req = self.make_request()
        self.assertFalse(req.images_erased_on)
        self.assertTrue(req.erasure_warning)

    def test_cameras_of_another_organisation_are_refused(self):
        org2 = self.env["bf.property.organisation"].create(
            {"name": "Autre syndicat (essai)", "kind": "syndicat"})
        with self.assertRaises(ValidationError):
            self.make_request(organisation_id=org2.id)

    def test_the_consultation_group_reads_only_its_requests(self):
        mine = self.make_request(user_id=self.outsider.id)
        theirs = self.make_request(user_id=self.manager.id)
        seen = self.Request.with_user(self.outsider).search([])
        self.assertIn(mine, seen)
        # Visée par une caméra dont l'autre employé ne voit pas les images.
        self.assertNotIn(theirs, seen)
        # La lectrice voit celles qui visent sa caméra.
        self.assertIn(theirs, self.Request.with_user(self.viewer).search([]))
        self.assertIn(theirs, self.Request.with_user(self.manager).search([]))


class TestPurgeAndEfvp(CameraCase):

    def age(self, records, field, days):
        # Écrire d'abord ce qui attend en cache : sinon il écraserait la date
        # vieillie au prochain vidage, et l'essai ne mesurerait rien.
        self.env.flush_all()
        old = fields.Datetime.now() - timedelta(days=days)
        self.env.cr.execute(
            f"UPDATE {records._table} SET {field} = %s WHERE id IN %s",
            (old if field != "date_decision" else old.date(), tuple(records.ids)))
        records.invalidate_recordset()

    def test_the_purge_removes_what_is_old_and_keeps_what_is_open(self):
        self.open_wizard(self.viewer).action_confirm()
        old_log = self.Log.search([("camera_id", "=", self.cam.id)])
        self.age(old_log, "date", 400)
        open_req = self.make_request()
        self.open_wizard(self.viewer, reason="access_request",
                         request_id=open_req.id).action_confirm()
        self.age(open_req.log_ids, "date", 400)
        done_req = self.make_request(decision_note="x")
        done_req.action_grant()
        self.age(done_req, "closed_at", 400)
        recent = self.open_wizard(self.viewer).action_confirm()
        del recent
        self.env["bf.property.organisation"]._cron_camera_purge()
        self.assertFalse(old_log.exists())
        self.assertFalse(done_req.exists())
        self.assertTrue(open_req.exists())
        self.assertTrue(open_req.log_ids, "le journal d'une demande ouverte reste")
        self.assertEqual(len(self.Log.search([("camera_id", "=", self.cam.id),
                                              ("request_id", "=", False)])), 1)

    def test_an_open_request_with_a_stray_decision_date_is_kept(self):
        req = self.make_request()
        # Posée en SQL : la contrainte la refuse désormais, mais une base plus
        # ancienne ou une écriture directe peut la porter.
        self.age(req, "date_decision", 400)
        self.assertLess(req.date_decision, self.today - timedelta(days=365))
        self.env["bf.property.organisation"]._cron_camera_purge()
        self.assertTrue(req.exists())

    def test_zero_means_never(self):
        self.org.camera_log_retention_days = 0
        self.open_wizard(self.viewer).action_confirm()
        log = self.Log.search([("camera_id", "=", self.cam.id)])
        self.age(log, "date", 4000)
        self.env["bf.property.organisation"]._cron_camera_purge()
        self.assertTrue(log.exists())

    def test_the_efvp_gets_a_camera_section_without_names(self):
        extras = self.org._bf_access_efvp_extras()
        section = [e for e in extras if e["title"] == "Caméras"]
        self.assertEqual(len(section), 1)
        text = " ".join(section[0]["items"])
        self.assertIn("Caméra du portier", text)
        self.assertIn("Le vestibule", text)
        self.assertNotIn(self.viewer.name, text)
        self.assertNotIn("nvr.example.test", text)
        self.assertIn("Aucune affiche", text)

    def test_no_camera_no_section(self):
        org2 = self.env["bf.property.organisation"].create(
            {"name": "Sans caméra (essai)", "kind": "syndicat"})
        self.assertFalse([e for e in org2._bf_access_efvp_extras()
                          if e["title"] == "Caméras"])


class TestHardening(CameraCase):
    """Les détournements éprouvés : chacun a son essai."""

    def age(self, records, field, days):
        self.env.flush_all()
        old = fields.Datetime.now() - timedelta(days=days)
        self.env.cr.execute(
            f"UPDATE {records._table} SET {field} = %s WHERE id IN %s",
            (old if field in ("date", "closed_at") else old.date(), tuple(records.ids)))
        records.invalidate_recordset()

    # antidater la réponse d'une demande qui n'est pas la sienne pour
    # faire effacer le journal la nuit même.
    def test_b1_a_viewer_cannot_answer_a_request_of_someone_else(self):
        req = self.make_request(user_id=self.manager.id)
        self.open_wizard(self.viewer, reason="access_request", request_id=req.id).action_confirm()
        as_viewer = req.with_user(self.viewer)
        self.assertTrue(as_viewer.read(["state"]))  # elle la lit
        with self.assertRaises(AccessError):
            as_viewer.write({"state": "withdrawn", "date_decision": self.today})
        with self.assertRaises(AccessError):
            as_viewer.action_withdrawn()
        self.assertEqual(req.state, "received")

    def test_b1_the_decision_date_is_bounded(self):
        req = self.make_request(date_received=self.today - timedelta(days=3))
        with self.assertRaises(ValidationError):
            req.write({"state": "withdrawn", "date_decision": "2000-01-01"})
        with self.assertRaises(ValidationError):
            req.write({"state": "withdrawn", "date_decision": self.today + timedelta(days=1)})
        with self.assertRaises(ValidationError):
            req.write({"date_decision": self.today})  # encore à répondre
        with self.assertRaises(ValidationError):
            self.make_request(date_received=self.today + timedelta(days=1))

    def test_b1_each_line_goes_on_its_own_date(self):
        req = self.make_request(date_received=self.today - timedelta(days=500))
        self.open_wizard(self.viewer, reason="access_request", request_id=req.id).action_confirm()
        req.write({"state": "withdrawn", "date_decision": self.today - timedelta(days=499)})
        self.env["bf.property.organisation"]._cron_camera_purge()
        self.assertTrue(req.exists(), "la demande reste tant qu'une ligne s'y rattache")
        self.assertEqual(len(req.log_ids), 1, "la ligne récente reste")
        self.age(req.log_ids, "date", 400)
        self.env["bf.property.organisation"]._cron_camera_purge()
        self.assertTrue(req.exists(), "close aujourd'hui par le serveur : pas encore échue")
        self.age(req, "closed_at", 400)
        self.env["bf.property.organisation"]._cron_camera_purge()
        self.assertFalse(req.exists())

    def test_b1_the_responsible_answers_their_own(self):
        req = self.make_request(user_id=self.outsider.id)
        req.with_user(self.outsider).action_grant()
        self.assertEqual(req.state, "granted")
        with self.assertRaises(AccessError):
            req.with_user(self.outsider).write({"user_id": self.viewer.id})

    def test_b1_the_consultation_creates_only_for_itself(self):
        Req = self.Request.with_user(self.viewer)
        vals = {"requester_name": "X", "organisation_id": self.org.id,
                "camera_ids": [(6, 0, self.cam.ids)],
                "period_from": datetime(2026, 12, 1, 14), "period_to": datetime(2026, 12, 1, 15)}
        with self.assertRaises(AccessError):
            Req.create(dict(vals, user_id=self.manager.id))
        self.assertEqual(Req.create(dict(vals)).user_id, self.viewer)

    # le journal d'une demande ne bloque plus la Consultation.
    def test_i1_the_request_form_opens_for_the_consultation(self):
        req = self.make_request(user_id=self.viewer.id)
        self.open_wizard(self.viewer, reason="access_request", request_id=req.id).action_confirm()
        views = self.Request.with_user(self.viewer).get_views([(False, "form")])
        arch = views["views"]["form"]["arch"]
        self.assertNotIn('name="log_ids"', arch)
        spec = {f: {} for f in views["models"]["bf.property.camera.request"]["fields"]
                if f not in ("camera_ids", "activity_ids", "message_ids", "message_follower_ids",
                             "website_message_ids", "rating_ids")}
        self.assertTrue(req.with_user(self.viewer).web_read(spec))

    # une demande ouverte ou documentée ne se supprime pas.
    def test_i2_an_open_or_documented_request_is_not_deleted(self):
        req = self.make_request()
        with self.assertRaises(UserError):
            req.with_user(self.manager).unlink()
        self.open_wizard(self.viewer, reason="access_request", request_id=req.id).action_confirm()
        req.action_grant()
        with self.assertRaises(UserError):
            req.with_user(self.manager).unlink()
        clean = self.make_request()
        clean.action_withdrawn()
        clean.with_user(self.manager).unlink()
        self.assertFalse(clean.exists())

    # le journal ne se réécrit pas en déplaçant la caméra.
    def test_i3_the_journal_keeps_its_building(self):
        self.open_wizard(self.viewer).action_confirm()
        log = self.Log.search([("camera_id", "=", self.cam.id)])
        self.assertEqual(log.building_id, self.building)
        self.assertFalse(self.Log._fields["building_id"].related)
        other = self.env["bf.property.building"].create(
            {"name": "Ailleurs (essai)", "organisation_id": self.org.id})
        point = self.Point.create({"name": "Portier ailleurs", "building_id": other.id,
                                   "point_type": "entrance", "user_id": self.concierge.id})
        # Un déplacement par ailleurs valide (le point suit) : seul le journal
        # doit le refuser.
        with self.assertRaisesRegex(UserError, "journal"):
            self.cam.write({"building_id": other.id, "access_point_id": point.id})
        self.assertEqual(self.cam.building_id, self.building)

    # La garde attrape les formes réelles de secrets.
    def test_i4_more_secret_shapes_are_refused(self):
        for url in ("https://h.example.test/#/view?key=SECRET",
                    "https://h.example.test/#/live?sig=abc",
                    "https://h.example.test/live;jsessionid=ABC123",
                    "https://h.example.test/?a=1;token=x",
                    "https://h.example.test/?pw=x", "https://h.example.test/?u=admin&p=x",
                    "https://h.example.test/#/view?u=admin&p=x",
                    "https://h.example.test/?passcode=1", "https://h.example.test/?passphrase=1",
                    "https://h.example.test/?appkey=1", "https://h.example.test/?app_key=1",
                    "https://h.example.test/?hmac=1", "https://h.example.test/?pin=1",
                    "https://h.example.test/?ticket=1", "https://h.example.test/?sessid=1",
                    "https://h.example.test/?PHPSESSID=1", "https://h.example.test/?otp=1",
                    "https://h.example.test/?cred=1",
                    "https://h.example.test/?next=rtsp%3A%2F%2Fadmin%3Apw%4010.0.0.1",
                    "https://h.example.test/?rtsp=rtsp://admin:pw@10.0.0.1/",
                    "https://h.example.test/live/token/abcdef",
                    "http://public.example.com/live"):
            self.assertTrue(stream_url_problem(self.env, url), url)
        for url in ("http://nvr.local/live", "http://nvr/live", "http://10.0.0.5:8000/",
                    "https://h.example.test/login", "https://h.example.test/?p=2",
                    "https://h.example.test/#/devices/12/live"):
            self.assertIsNone(stream_url_problem(self.env, url), url)

    # l'effacement commence par le début de la période.
    def test_i5_erasure_counts_from_the_start_of_the_period(self):
        now = fields.Datetime.now()
        self.cam.retention_days = 60
        req = self.make_request(period_from=now - timedelta(days=50), period_to=now)
        self.assertTrue(req.erasure_warning)
        self.assertLessEqual(req.images_erased_on, req.date_due)

    # une demande en recours ne se purge pas.
    def test_i6_a_request_under_recourse_is_kept(self):
        req = self.make_request(date_received=self.today - timedelta(days=500),
                                decision_note="Art. 40. Recours : CAI.")
        req.write({"state": "refused", "date_decision": self.today - timedelta(days=499),
                   "recourse_pending": True})
        self.env["bf.property.organisation"]._cron_camera_purge()
        self.assertTrue(req.exists())
        with self.assertRaises(UserError):
            req.with_user(self.manager).unlink()

    # une organisation archivée se purge aussi.
    def test_i9_an_archived_organisation_is_purged(self):
        self.open_wizard(self.viewer).action_confirm()
        log = self.Log.search([("camera_id", "=", self.cam.id)])
        self.age(log, "date", 400)
        self.org.active = False
        self.env["bf.property.organisation"]._cron_camera_purge()
        self.assertFalse(log.exists())

    # pas de geste sur une demande close ni sur une caméra archivée.
    def test_m2_closed_request_and_archived_camera(self):
        req = self.make_request()
        req.action_withdrawn()
        with self.assertRaises(UserError):
            self.open_wizard(self.viewer, reason="access_request",
                             request_id=req.id).action_confirm()
        self.cam.active = False
        with self.assertRaises(UserError):
            self.open_wizard(self.viewer).action_confirm()

    # pas de conservation négative.
    def test_m3_negative_retention_is_refused(self):
        with self.assertRaises(ValidationError):
            self.org.camera_log_retention_days = -5

    # une caméra qui enregistre sans conservation déclarée avertit.
    def test_m4_recording_without_retention_warns(self):
        self.cam.retention_days = 0
        req = self.make_request()
        self.assertTrue(req.erasure_warning)

    # une valeur par défaut de l'adresse ne sort pas à la Consultation.
    def test_m5_a_default_address_is_not_served(self):
        self.env["ir.default"].set("bf.property.camera", "stream_url",
                                   "https://nvr.example.test/defaut")
        self.assertNotIn("stream_url", self.Camera.with_user(self.viewer).default_get(
            ["stream_url", "name"]))
        self.assertEqual(self.Camera.with_user(self.manager).default_get(
            ["stream_url"]).get("stream_url"), "https://nvr.example.test/defaut")


class TestHardeningPurge(CameraCase):
    """La purge et les dates qui la décident : chaque détournement a son essai."""

    def age(self, records, field, days):
        self.env.flush_all()
        old = fields.Datetime.now() - timedelta(days=days)
        self.env.cr.execute(
            f"UPDATE {records._table} SET {field} = %s WHERE id IN %s",
            (old if field in ("date", "closed_at") else old.date(), tuple(records.ids)))
        records.invalidate_recordset()

    # le responsable (Consultation) ne fait plus purger une demande.
    def test_b1_the_responsible_cannot_end_a_recourse_nor_move_the_receipt(self):
        req = self.make_request(user_id=self.outsider.id, decision_note="Art. 40. Recours : CAI.")
        req.write({"state": "refused", "date_decision": self.today, "recourse_pending": True})
        mine = req.with_user(self.outsider)
        with self.assertRaises(AccessError):
            mine.write({"recourse_pending": False})
        with self.assertRaises(AccessError):
            mine.write({"date_received": self.today - timedelta(days=800)})
        with self.assertRaises(UserError):
            req.with_user(self.manager).write({"date_received": self.today - timedelta(days=1)})
        self.assertTrue(req.recourse_pending)

    def test_b1_the_purge_reads_the_server_date_not_the_typed_one(self):
        req = self.make_request(date_received=self.today - timedelta(days=800))
        req.write({"state": "withdrawn", "date_decision": self.today - timedelta(days=799),
                   "closed_at": "2000-01-01 00:00:00"})
        self.assertGreater(req.closed_at, datetime(2025, 1, 1), "closed_at ne se choisit pas")
        req.write({"closed_at": "2000-01-01 00:00:00"})
        self.assertGreater(req.closed_at, datetime(2025, 1, 1), "ni seule, ni avec l'état")
        self.env["bf.property.organisation"]._cron_camera_purge()
        self.assertTrue(req.exists())

    def test_b1_a_request_is_born_received(self):
        with self.assertRaises(UserError):
            self.make_request(state="withdrawn", date_decision=self.today)

    def test_b1_reopening_clears_the_server_date(self):
        req = self.make_request()
        req.action_withdrawn()
        self.assertTrue(req.closed_at)
        req.action_reopen()
        self.assertFalse(req.closed_at)

    # le contexte de purge ne se choisit pas au client.
    def test_ia_the_purge_context_needs_the_superuser(self):
        req = self.make_request()
        with self.assertRaises(UserError):
            req.with_user(self.manager).with_context(bf_camera_purge=True).unlink()
        self.open_wizard(self.viewer).action_confirm()
        log = self.Log.search([("camera_id", "=", self.cam.id)])
        with self.assertRaises(ValidationError):
            log.with_user(self.manager).sudo(False).with_context(bf_camera_purge=True).unlink()

    # la Consultation saisit une demande pour elle-même sans échec.
    def test_ib_the_consultation_keeps_its_own_request(self):
        form_vals = self.Request.with_user(self.viewer).onchange(
            {"camera_ids": [(6, 0, self.cam.ids)], "user_id": self.viewer.id},
            ["camera_ids"], {"camera_ids": {}, "user_id": {}, "organisation_id": {}})
        self.assertNotIn("user_id", form_vals.get("value", {}))
        req = self.Request.with_user(self.viewer).create({
            "requester_name": "X", "organisation_id": self.org.id,
            "camera_ids": [(6, 0, self.cam.ids)],
            "period_from": datetime(2026, 12, 1, 14), "period_to": datetime(2026, 12, 1, 15)})
        self.assertEqual(req.user_id, self.viewer)

    # après un refus, garder les images.
    def test_ic_keep_the_footage_after_a_refusal(self):
        req = self.make_request(decision_note="Art. 40. Recours : CAI.")
        req.action_refuse()
        self.assertIn("Commission", req.erasure_warning)
        req.action_reopen()
        req.action_grant()
        self.assertFalse(req.erasure_warning)

    # l'activité suit la personne et l'échéance.
    def test_me_the_activity_follows_the_request(self):
        req = self.make_request()
        req.write({"user_id": self.outsider.id,
                   "date_received": self.today - timedelta(days=5)})
        act = req.activity_ids
        self.assertEqual(act.user_id, self.outsider)
        self.assertEqual(act.date_deadline, req.date_due)

    # une ligne d'une organisation que sa demande a quittée part quand même.
    def test_md_a_line_and_its_request_in_two_organisations(self):
        req = self.make_request()
        self.open_wizard(self.viewer, reason="access_request", request_id=req.id).action_confirm()
        req.action_withdrawn()
        line = req.log_ids
        org2 = self.env["bf.property.organisation"].create(
            {"name": "Repreneur (essai)", "kind": "syndicat"})
        self.env.flush_all()
        self.env.cr.execute("UPDATE bf_property_camera_request SET organisation_id = %s "
                            "WHERE id = %s", (org2.id, req.id))
        req.invalidate_recordset()
        self.age(line, "date", 400)
        self.age(req, "closed_at", 400)
        self.env["bf.property.organisation"]._cron_camera_purge()
        self.assertFalse(line.exists())
        self.assertFalse(req.exists())

    # M-a, M-b : la garde d'adresse, formes réelles et faux positifs.
    def test_mab_address_guard_round_2(self):
        for url in ("https://h.example.test/?loginuse=admin&loginpas=hunter2",
                    "https://h.example.test/?basic=YWRtaW4=",
                    "https://h.example.test/view/token=abc",
                    "https://h.example.test/?access_code=1",
                    "https://h.example.test/live/eyJhbGciOi.eyJzdWIiOiJ4.sig"):
            self.assertTrue(stream_url_problem(self.env, url), url)
        for url in ("https://h.example.test/?passive=1", "https://h.example.test/?bypass=1",
                    "https://h.example.test/?author=1", "https://h.example.test/?hotkey=1",
                    "https://h.example.test/?spin=1", "https://h.example.test/?deviceSid=1",
                    "https://h.example.test/?q=a;b", "http://100.100.1.2/",
                    "http://nvr.tail1234.ts.net/", "http://nvr.home/"):
            self.assertIsNone(stream_url_problem(self.env, url), url)


@tagged("post_install", "-at_install")
class TestNotices(CameraCase):
    """Ce que reçoit la personne responsable d'une demande. Après l'installation :
    pendant celle-ci, Odoo ne dit à personne « vous avez été assigné ». Et sans
    `tracking_disable` (posé par la classe mère), qui coupe aussi cet avis."""

    def setUp(self):
        super().setUp()
        self.env = self.env(context=dict(self.env.context, tracking_disable=False))
        self.Request = self.env["bf.property.camera.request"]

    def _mails_to(self, user):
        """Les messages envoyés par courriel à la personne (le courriel, lui, part
        et s'efface aussitôt sous les essais). L'avis « vous avez été assigné »
        part au pré-commit : on le joue avant de compter."""
        self.env.flush_all()
        self.env.cr.precommit.run()
        self.env.flush_all()
        return self.env["mail.notification"].sudo().search([
            ("res_partner_id", "=", user.partner_id.id),
            ("notification_type", "=", "email")]).mail_message_id

    def test_a_request_has_a_name(self):
        req = self.make_request(requester_name="Personne Exemple")
        self.assertEqual(req.display_name, "Personne Exemple")

    def test_one_notice_in_the_language_of_the_person_responsible(self):
        self.env["res.lang"]._activate_lang("en_CA")
        self.outsider.write({"lang": "en_CA", "notification_type": "email"})
        req = self.make_request(user_id=self.outsider.id)
        mails = self._mails_to(self.outsider)
        self.assertEqual(len(mails), 1, mails.mapped("subject"))
        self.assertIn("Personne", mails.subject)
        self.assertNotIn("bf.property.camera.request,", mails.subject)
        self.assertEqual(req.activity_ids.summary, "Answer within 30 days (s. 32)")

    def test_reassigning_sends_one_notice(self):
        self.viewer.write({"notification_type": "email"})
        req = self.make_request()
        before = len(self._mails_to(self.viewer))
        req.write({"user_id": self.viewer.id})
        self.assertEqual(len(self._mails_to(self.viewer)) - before, 1)
        self.assertEqual(req.activity_ids.user_id, self.viewer)


@tagged("post_install", "-at_install")
class TestStreamLinkNotClickable(CameraCase):
    """L'adresse du flux ne s'ouvre que par l'assistant : jamais un lien dans la fiche."""

    def test_l_adresse_du_flux_n_est_pas_un_lien(self):
        from lxml import etree
        arch = self.env["bf.property.camera"].with_user(self.manager).get_view(
            view_type="form")["arch"]
        champs = etree.fromstring(arch).xpath("//field[@name='stream_url']")
        self.assertTrue(champs, "le gestionnaire doit pouvoir lire l'adresse pour la saisir")
        for champ in champs:
            self.assertNotIn(champ.get("widget"), ("url", "CopyClipboardURL"),
                             "un widget de lien ouvrirait le flux sans motif ni journal")


class AreaCase(CameraCase):
    """Une aire de stationnement, et une caméra qui ne surveille aucune porte."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.Area = cls.env["bf.property.camera.area"]
        cls.parking = cls.Area.create({
            "name": "Stationnement intérieur", "building_id": cls.building.id,
            "area_type": "parking",
            "reason": "Deux entrées par effraction dans des voitures depuis l'été.",
        })

    def area_cam(self, **kw):
        vals = {"name": "Caméra du stationnement", "building_id": self.building.id,
                "area_id": self.parking.id, "field_of_view": "La rampe et les allées"}
        vals.update(kw)
        return self.Camera.create(vals)


@tagged("post_install", "-at_install")
class TestCommonAreas(AreaCase):
    """Aires communes : une caméra qui ne surveille aucune porte."""

    def test_a_camera_needs_a_point_or_an_area(self):
        with self.assertRaises(ValidationError):
            self.Camera.create({"name": "Nulle part", "building_id": self.building.id,
                                "field_of_view": "x"})
        cam = self.area_cam()
        self.assertFalse(cam.access_point_id)
        with self.assertRaises(ValidationError):
            cam.area_id = False

    def test_the_area_must_be_in_the_building(self):
        other = self.env["bf.property.building"].create(
            {"name": "Autre immeuble (essai)", "organisation_id": self.org.id})
        with self.assertRaises(ValidationError):
            self.area_cam(building_id=other.id)
        cam = self.area_cam()
        with self.assertRaises(ValidationError):
            self.parking.building_id = other

    def test_toilets_and_changing_rooms_are_never_an_area(self):
        for name in ("Toilettes du hall", "Salle de bain du gym", "Vestiaire de la piscine",
                     "WC du rez-de-chaussée", "Washroom", "Locker room", "Bathrooms",
                     "Washrooms", "Restrooms", "Changing rooms", "Locker rooms",
                     "Salles de bains du gym", "Salle d'eau", "Sanitaires", "W.C.", "Lavabos",
                     "Cabines d'essayage", "Cabinet d'aisances", "Men's room", "Salledebain",
                     "Toi\u200blettes", "Vesti\u00adaire", "Chambre de bain",
                     "Chambres de bains", "Change room", "Changeroom", "Bath room",
                     "Rest room", "Wash room", "Toil ettes", "Urinoirs", "SDB",
                     "Dressing room", "Sauna"):
            with self.assertRaises(ValidationError, msg=name):
                self.Area.create({"name": name, "building_id": self.building.id,
                                  "area_type": "other", "reason": "Une raison assez longue."})
        for name in ("Couloir des logements 201 à 210", "Bainville", "Hall", "Showroom",
                     "Lockers", "Salle de toilettage", "Restaurant"):
            self.Area.create({"name": name, "building_id": self.building.id,
                              "area_type": "other", "reason": "Une raison assez longue."})
        with self.assertRaises(ValidationError):
            self.parking.name = "Douches du stationnement"

    def test_filming_an_area_needs_a_reason(self):
        for reason in ("", "   ", "Prudence", "Par prudence", "Pour sécurité", "Au cas où..",
                       "..........", "aaaaaaaaaa"):
            with self.assertRaises(ValidationError, msg=repr(reason)):
                self.Area.create({"name": "Hall", "building_id": self.building.id,
                                  "area_type": "hall", "reason": reason})

    def test_a_corridor_camera_says_what_it_does_not_film(self):
        corridor = self.Area.create({
            "name": "Couloir du 2e", "building_id": self.building.id,
            "area_type": "corridor", "reason": "Graffitis répétés dans le couloir."})
        with self.assertRaises(ValidationError):
            self.area_cam(area_id=corridor.id)
        for empty in ("  ", ".", "\u200b", "- -", "Aucune", "Néant", "Rien du tout",
                      "aaaaa", "12345", "Aucun élément exclu"):
            with self.assertRaises(ValidationError, msg=repr(empty)):
                self.area_cam(area_id=corridor.id, field_excluded=empty)
        cam = self.area_cam(area_id=corridor.id, field_excluded="Les portes des logements")
        with self.assertRaises(ValidationError):
            cam.field_excluded = "  "
        # L'aire qui devient un couloir est tenue à la même règle.
        bare = self.area_cam(field_excluded="Les places numérotées")
        with self.assertRaises(ValidationError):
            self.parking.area_type = "corridor"
        bare.field_excluded = "Les places numérotées et les portes de l'ascenseur"
        self.parking.area_type = "corridor"
        self.area_cam(area_id=corridor.id, field_excluded="The doors of the units")

    def test_the_area_sign_covers_its_cameras(self):
        cam = self.area_cam()
        self.assertTrue(cam.sign_missing)
        self.parking.sign_date = self.today
        self.assertFalse(cam.sign_missing)
        self.assertEqual(cam.area_sign_date, self.today)
        # La caméra du portier, sans aire, garde sa propre affiche.
        self.assertTrue(self.cam.sign_missing)

    def test_the_area_counts_its_cameras_and_a_used_area_is_kept(self):
        self.area_cam()
        self.area_cam(name="Deuxième caméra")
        self.assertEqual(self.parking.camera_count, 2)
        with self.assertRaises(UserError):
            self.parking.unlink()
        # Même quand ses caméras sont archivées.
        self.parking.camera_ids.active = False
        self.assertEqual(self.parking.camera_count, 0)
        with self.assertRaises(UserError):
            self.parking.unlink()
        empty = self.Area.create({"name": "Hall", "building_id": self.building.id,
                                  "area_type": "hall", "reason": "Une raison assez longue."})
        empty.with_user(self.manager).unlink()
        self.assertFalse(empty.exists())

    def test_the_consultation_reads_an_area_but_does_not_write(self):
        area = self.parking.with_user(self.viewer)
        self.assertEqual(area.reason, self.parking.reason)
        with self.assertRaises(AccessError):
            area.name = "Renommée"
        with self.assertRaises(AccessError):
            self.Area.with_user(self.viewer).create({
                "name": "Hall", "building_id": self.building.id, "area_type": "hall",
                "reason": "Une raison assez longue."})
        self.parking.with_user(self.manager).name = "Stationnement souterrain"

    def test_another_company_does_not_see_the_area(self):
        other = self.env["res.company"].create({"name": "Autre société (essai)"})
        stranger = new_test_user(
            self.env, login="aire_etranger", name="Étranger (essai)",
            groups="base.group_user,bf_property_core.group_bf_property_manager",
            company_id=other.id, company_ids=[(6, 0, other.ids)])
        self.assertFalse(self.Area.with_user(stranger).search([("id", "=", self.parking.id)]))

    def test_an_area_camera_works_like_a_door_camera(self):
        cam = self.area_cam(viewer_ids=[(6, 0, self.viewer.ids)],
                            stream_url="https://nvr.example.test/camera/2")
        wiz = self.env["bf.property.camera.open"].with_user(self.viewer).create(
            {"camera_id": cam.id, "kind": "consultation", "reason": "maintenance"})
        wiz.action_confirm()
        log = self.Log.sudo().search([("camera_id", "=", cam.id)])
        self.assertEqual(len(log), 1)
        self.assertEqual(log.building_id, self.building)
        req = self.make_request(camera_ids=[(6, 0, (self.cam | cam).ids)])
        self.assertEqual(req.camera_ids, self.cam | cam)

    def test_the_efvp_names_the_area_and_its_reason(self):
        self.area_cam()
        text = " ".join(next(e for e in self.org._bf_access_efvp_extras()
                             if e["title"] == "Caméras")["items"])
        self.assertIn("Aire filmée : Stationnement intérieur (Stationnement", text)
        self.assertIn("Deux entrées par effraction", text)
        self.assertIn("Solutions moins intrusives envisagées : rien n'est déclaré", text)
        self.assertIn("Caméra du stationnement (Stationnement intérieur)", text)
        self.assertIn("Caméra du portier (Portier nord)", text)
        self.assertIn("Aucune affiche déclarée pour l'aire", text)
        self.parking.write({"sign_date": self.today, "alternatives": "Éclairage renforcé"})
        text = " ".join(next(e for e in self.org._bf_access_efvp_extras()
                             if e["title"] == "Caméras")["items"])
        self.assertIn("Affiche : celle de l'aire.", text)
        self.assertIn("Éclairage renforcé", text)


@tagged("post_install", "-at_install")
class TestCommonAreasHardening(AreaCase):
    """Les contournements essayés sur les aires communes : chacun a son essai."""

    def test_the_no_sign_filter_keeps_door_cameras(self):
        from lxml import etree
        from odoo.tools.safe_eval import safe_eval
        arch = self.Camera.get_view(view_type="search")["arch"]
        domain = safe_eval(etree.fromstring(arch).xpath(
            "//filter[@name='sign_missing_f']")[0].get("domain"))
        area_no_sign = self.area_cam()
        area_signed = self.area_cam(name="Couverte")
        self.parking.sign_date = False
        signed_area = self.Area.create({
            "name": "Hall", "building_id": self.building.id, "area_type": "hall",
            "reason": "Une raison assez longue.", "sign_date": self.today})
        area_signed.area_id = signed_area
        found = self.Camera.search(domain + [("building_id", "=", self.building.id)])
        self.assertIn(self.cam, found, "la caméra de portier sans affiche")
        self.assertIn(area_no_sign, found)
        self.assertNotIn(area_signed, found)
        self.assertEqual(set(found.ids), set(found.filtered("sign_missing").ids))

    def test_an_area_with_active_cameras_is_not_archived(self):
        cam = self.area_cam()
        self.parking.sign_date = self.today
        with self.assertRaises(ValidationError):
            self.parking.active = False
        cam.active = False
        self.parking.active = False
        # Désarchiver la caméra sur une aire archivée : refusé.
        with self.assertRaises(ValidationError):
            cam.active = True
        hall = self.Area.create({"name": "Hall", "building_id": self.building.id,
                                 "area_type": "hall", "reason": "Une raison assez longue."})
        with self.assertRaises(ValidationError):
            self.area_cam(area_id=self.parking.id, name="Sur une aire archivée")
        cam.write({"area_id": hall.id, "active": True})
        self.assertTrue(cam.sign_missing)

    def test_an_archived_camera_does_not_dodge_the_area_guards(self):
        other = self.env["bf.property.building"].create(
            {"name": "Autre immeuble (essai)", "organisation_id": self.org.id})
        cam = self.area_cam()
        cam.active = False
        with self.assertRaises(ValidationError):
            self.parking.building_id = other
        with self.assertRaises(ValidationError):
            self.parking.area_type = "corridor"
        cam.field_excluded = "Les portes de l'ascenseur"
        self.parking.area_type = "corridor"
        cam.active = True

    def test_no_camera_on_the_door_of_a_unit(self):
        door = self.Point.create({
            "name": "Porte du 101", "building_id": self.building.id,
            "point_type": "unit_door", "unit_id": self.unit1.id,
            "user_id": self.concierge.id})
        with self.assertRaises(ValidationError):
            self.Camera.create({"name": "Caméra du 101", "building_id": self.building.id,
                                "access_point_id": door.id, "field_of_view": "x"})
        with self.assertRaises(ValidationError):
            self.cam.access_point_id = door

    def test_a_point_with_a_camera_does_not_become_a_unit_door(self):
        other = self.Point.create({
            "name": "Local technique", "building_id": self.building.id,
            "point_type": "other", "user_id": self.concierge.id})
        cam = self.Camera.create({"name": "Caméra du local", "building_id": self.building.id,
                                  "access_point_id": other.id, "field_of_view": "x"})
        with self.assertRaises(ValidationError):
            other.write({"point_type": "unit_door", "unit_id": self.unit1.id})
        cam.active = False
        with self.assertRaises(ValidationError):
            other.write({"point_type": "unit_door", "unit_id": self.unit1.id})

    def test_an_area_type_is_chosen_not_defaulted(self):
        self.assertFalse(self.Area.default_get(["area_type"]).get("area_type"))
        from psycopg2 import IntegrityError
        from odoo.tools import mute_logger
        with self.assertRaises(IntegrityError), mute_logger("odoo.sql_db"):
            with self.env.cr.savepoint():
                self.Area.create({"name": "Couloir du 3e", "building_id": self.building.id,
                                  "reason": "Une raison assez longue ici."})

    def test_the_area_list_does_not_delete_a_camera(self):
        from lxml import etree
        arch = self.Area.get_view(view_type="form")["arch"]
        lst = etree.fromstring(arch).xpath("//field[@name='camera_ids']/list")[0]
        self.assertEqual(lst.get("delete"), "0")


@tagged("post_install", "-at_install")
class TestScreenWording(AreaCase):
    """Ce que l'écran dit doit correspondre à ce qu'il montre."""

    def test_a_message_quotes_the_field_label_shown_on_screen(self):
        # Un message qui cite un libellé « … » cite sa traduction anglaise
        # telle quelle, entre guillemets : sinon la personne cherche un champ
        # qui n'existe pas à l'écran.
        import re
        from odoo.tools.misc import file_open
        from odoo.tools.translate import PoFileReader
        with file_open("bf_property_camera/i18n/en_CA.po", "rb") as f:
            entries = {e["src"]: e["value"] for e in PoFileReader(f) if e.get("value")}
        checked = 0
        for src, value in entries.items():
            for quoted in re.findall(r"« ([^»]+?) »", src):
                if quoted in entries and quoted[0].isupper() and len(quoted) < 60:
                    checked += 1
                    self.assertIn('"%s"' % entries[quoted], value, src)
        self.assertGreater(checked, 1)

    def test_the_area_sign_column_is_shown_by_default(self):
        from lxml import etree
        arch = self.Camera.get_view(view_type="list")["arch"]
        col = etree.fromstring(arch).xpath("//field[@name='area_sign_date']")[0]
        self.assertEqual(col.get("optional"), "show")

    def test_the_alternatives_example_reads_as_an_example(self):
        from lxml import etree
        arch = self.Area.get_view(view_type="form")["arch"]
        fld = etree.fromstring(arch).xpath("//field[@name='alternatives']")[0]
        self.assertTrue(fld.get("placeholder", "").startswith("p. ex."))

    def test_the_access_point_is_not_squeezed_by_a_long_label(self):
        # « Person responsible », le plus long libellé anglais, élargissait la
        # colonne des libellés du groupe du point d'accès et coupait sa valeur.
        from lxml import etree
        arch = etree.fromstring(self.Camera.get_view(view_type="form")["arch"])
        point = arch.xpath("//field[@name='access_point_id']")[0].getparent()
        names = {f.get("name") for f in point.xpath("field")}
        self.assertNotIn("user_id", names)
        self.assertIn("user_id", {f.get("name") for f in arch.xpath("//group/group/field")})

    def test_the_short_journal_columns_keep_their_width(self):
        # Le texte libre (« Remises à », le motif) prend le reste : les
        # colonnes courtes ne doivent pas être coupées pour lui faire place.
        from lxml import etree
        Log = self.env["bf.property.camera.log"]
        lists = [etree.fromstring(Log.get_view(view_type="list")["arch"])]
        form = etree.fromstring(
            self.env["bf.property.camera.request"].get_view(view_type="form")["arch"])
        lists += form.xpath("//field[@name='log_ids']/list")
        self.assertEqual(len(lists), 2)
        for lst in lists:
            for name in ("camera_id", "user_id", "kind"):
                self.assertTrue(lst.xpath("field[@name='%s']" % name)[0].get("width"), name)

    def test_the_request_actions_have_a_title(self):
        from lxml import etree
        form = etree.fromstring(
            self.env["bf.property.camera.request"].get_view(view_type="form")["arch"])
        logs = form.xpath("//field[@name='log_ids']")[0]
        title = logs.getprevious()
        self.assertEqual(title.tag, "separator")
        self.assertTrue(title.get("string"))
        self.assertEqual(title.get("invisible"), logs.get("invisible"))
