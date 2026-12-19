from dateutil.relativedelta import relativedelta

from odoo.exceptions import UserError
from odoo.tests import Form, new_test_user, tagged

from odoo.addons.bf_insurance.tests.test_policy import BfInsuranceCase


@tagged("post_install", "-at_install")
class TestFleetInsurance(BfInsuranceCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.auto = cls.env.ref("bf_insurance.coverage_type_auto")
        cls.nonowned = cls.env.ref("bf_insurance.coverage_type_nonowned_auto")
        brand = cls.env["fleet.vehicle.model.brand"].create({"name": "Marque essai"})
        cls.model = cls.env["fleet.vehicle.model"].create({"name": "Camionnette", "brand_id": brand.id})
        cls.registered = cls.env.ref("fleet.fleet_vehicle_state_registered")
        cls.downgraded = cls.env.ref("fleet.fleet_vehicle_state_downgraded")
        cls.fleet_user = new_test_user(
            cls.env, login="qa-flotte-essai", groups="fleet.fleet_group_user",
            email="qa-flotte@example.com", company_id=cls.company.id,
            company_ids=[(6, 0, [cls.company.id])],
        )
        cls.admin = new_test_user(
            cls.env, login="qa-flotte-admin-essai",
            groups="bf_insurance.group_bf_insurance_manager,fleet.fleet_group_user",
            email="qa-flotte-admin@example.com", company_id=cls.company.id,
            company_ids=[(6, 0, [cls.company.id])],
        )

    def _vehicle(self, plate="ABC 123", **vals):
        values = {
            "model_id": self.model.id,
            "license_plate": plate,
            "company_id": self.company.id,
            "state_id": self.registered.id,
        }
        values.update(vals)
        return self.env["fleet.vehicle"].create(values)

    def _auto_policy(self, vehicles=None, activate=True, coverage=None, **vals):
        values = {
            "name": "Automobile",
            "coverage_ids": [(0, 0, {
                "coverage_type_id": (coverage or self.auto).id, "limit_occurrence": 2000000,
            })],
        }
        if vehicles is not None:
            values["vehicle_ids"] = [(6, 0, vehicles.ids)]
        values.update(vals)
        policy = self._policy(**values)
        if activate:
            policy.action_activate()
        return policy

    def test_listed_vehicle_is_covered(self):
        car = self._vehicle()
        self.assertEqual(car.bf_insurance_status, "uncovered")
        policy = self._auto_policy(car)
        car.invalidate_recordset()
        self.assertEqual(car.bf_insurance_status, "covered")
        self.assertEqual(car.bf_insurance_until, policy.date_end)

    def test_draft_or_lapsed_policy_does_not_cover(self):
        car = self._vehicle()
        self._auto_policy(car, activate=False)
        self.assertEqual(car.bf_insurance_status, "uncovered")
        policy = self._auto_policy(car)
        policy.action_cancel()
        car.invalidate_recordset()
        self.assertEqual(car.bf_insurance_status, "uncovered")

    def test_fleet_policy_covers_every_vehicle(self):
        car = self._vehicle()
        self._auto_policy(covers_all_vehicles=True)
        self.assertEqual(car.bf_insurance_status, "covered")

    def test_non_owned_or_liability_does_not_cover(self):
        car = self._vehicle()
        self._auto_policy(car, coverage=self.nonowned)
        self._auto_policy(car, coverage=self.cgl, name="RC")
        self.assertEqual(car.bf_insurance_status, "uncovered")

    def test_off_the_road_needs_no_policy(self):
        car = self._vehicle(state_id=self.downgraded.id)
        self.assertEqual(car.bf_insurance_status, "not_required")
        self.env["fleet.vehicle"]._cron_bf_insurance_vehicles()
        self.assertFalse(car.activity_ids)

    def test_expiring_until_a_renewal_covers_it(self):
        car = self._vehicle()
        policy = self._auto_policy(car, date_end=self.today + relativedelta(days=20))
        self.assertEqual(car.bf_insurance_status, "expiring")
        action = policy.action_renew()
        renewal = self.Policy.browse(action["res_id"])
        self.assertEqual(renewal.vehicle_ids, car)
        renewal.action_activate()
        car.invalidate_recordset()
        self.assertEqual(car.bf_insurance_status, "covered")
        self.assertEqual(car.bf_insurance_until, renewal.date_end)

    def test_other_company_policy_does_not_cover(self):
        other = self.env["res.company"].create({"name": "Autre essai f"})
        self.env.user.company_ids |= other
        car = self._vehicle()
        self._policy(
            name="Ailleurs", company_id=other.id, covers_all_vehicles=True,
            coverage_ids=[(0, 0, {"coverage_type_id": self.auto.id, "limit_occurrence": 1})],
        ).with_context(allowed_company_ids=[other.id]).action_activate()
        self.assertEqual(car.bf_insurance_status, "uncovered")
        with self.assertRaises(UserError):
            self._policy(name="Ailleurs 2", company_id=other.id, vehicle_ids=[(6, 0, car.ids)])

    def test_reminder_once_then_closed_when_covered(self):
        car = self._vehicle()
        Vehicle = self.env["fleet.vehicle"]
        Vehicle._cron_bf_insurance_vehicles()
        Vehicle._cron_bf_insurance_vehicles()
        self.assertEqual(len(car.activity_ids), 1)
        self.assertEqual(car.activity_ids.user_id, self.admin)
        policy = self._auto_policy()
        policy.vehicle_ids = car
        self.assertFalse(car.activity_ids)

    def test_reminder_comes_back_when_removed(self):
        car = self._vehicle()
        policy = self._auto_policy(car)
        Vehicle = self.env["fleet.vehicle"]
        Vehicle._cron_bf_insurance_vehicles()
        self.assertFalse(car.activity_ids)
        policy.vehicle_ids = False
        Vehicle._cron_bf_insurance_vehicles()
        self.assertEqual(len(car.activity_ids), 1)

    def test_archived_or_sold_vehicle_closes_the_reminder(self):
        car = self._vehicle()
        self.env["fleet.vehicle"]._cron_bf_insurance_vehicles()
        self.assertTrue(car.activity_ids)
        car.state_id = self.downgraded
        self.assertFalse(car.activity_ids)
        car.state_id = self.registered
        self.env["fleet.vehicle"]._cron_bf_insurance_vehicles()
        self.assertTrue(car.activity_ids)
        car.active = False
        self.assertFalse(car.with_context(active_test=False).activity_ids)

    def test_manager_with_insurance_rights_gets_the_reminder(self):
        manager = new_test_user(
            self.env, login="qa-flotte-gest-essai",
            groups="fleet.fleet_group_manager,bf_insurance.group_bf_insurance_user",
            email="qa-flotte-gest@example.com", company_id=self.company.id,
            company_ids=[(6, 0, [self.company.id])],
        )
        car = self._vehicle(manager_id=manager.id)
        self.env["fleet.vehicle"]._cron_bf_insurance_vehicles()
        self.assertEqual(car.activity_ids.user_id, manager)

    def test_fleet_manager_opens_the_vehicle_without_insurance_rights(self):
        manager = new_test_user(
            self.env, login="qa-flotte-seul-essai", groups="fleet.fleet_group_manager",
            email="qa-flotte-seul@example.com", company_id=self.company.id,
            company_ids=[(6, 0, [self.company.id])],
        )
        car = self._vehicle()
        self._auto_policy(car)
        form = Form(car.with_user(manager))
        self.assertEqual(form.bf_insurance_status, "covered")
        self.assertNotIn("bf_insurance_policy_ids", car.with_user(manager).fields_get())

    def test_insurance_user_without_fleet_opens_an_auto_policy(self):
        insurer_only = new_test_user(
            self.env, login="qa-assur-seul-essai", groups="bf_insurance.group_bf_insurance_manager",
            email="qa-assur-seul@example.com", company_id=self.company.id,
            company_ids=[(6, 0, [self.company.id])],
        )
        policy = self._auto_policy(self._vehicle())
        form = Form(policy.with_user(insurer_only))
        self.assertEqual(form.name, "Automobile")
        form.premium = 1234
        form.save()
        self.assertEqual(policy.premium, 1234)
        # As in a new request: a record created in this transaction is not
        # tracked until its precommit has run (mail discards it at create),
        # and the cache is cold, so the tracking reads the vehicles anew.
        self.env.cr.flush()
        self.env.invalidate_all()
        policy.with_user(insurer_only).write({"premium": 4321})
        policy.flush_recordset()
        self.assertEqual(policy.premium, 4321)
        self.assertEqual(policy.with_user(insurer_only).read(["vehicle_count"])[0]["vehicle_count"], 1)

    def test_reminder_goes_to_someone_who_can_open_the_vehicle(self):
        self.admin.groups_id -= self.env.ref("fleet.fleet_group_user")
        manager = new_test_user(
            self.env, login="qa-flotte-gest2-essai", groups="fleet.fleet_group_manager",
            email="qa-flotte-gest2@example.com", company_id=self.company.id,
            company_ids=[(6, 0, [self.company.id])],
        )
        car = self._vehicle(manager_id=manager.id)
        self.env["fleet.vehicle"]._cron_bf_insurance_vehicles()
        self.assertEqual(car.activity_ids.user_id, manager)

    def test_status_holds_while_the_form_is_edited(self):
        bare = self._vehicle("NUE 9")
        insured = self._vehicle("INS 9")
        policy = self._auto_policy(insured)
        Vehicle = self.env["fleet.vehicle"]
        editing = Vehicle.new({"state_id": self.registered.id, "company_id": self.company.id}, origin=bare)
        self.assertEqual(editing.bf_insurance_status, "uncovered")
        editing = Vehicle.new({"state_id": self.registered.id, "company_id": self.company.id}, origin=insured)
        self.assertEqual(editing.bf_insurance_status, "covered")
        self.assertEqual(editing.bf_insurance_until, policy.date_end)

    def test_a_kept_done_reminder_does_not_block_the_next(self):
        self.env.ref("mail.mail_activity_data_todo").keep_done = True
        car = self._vehicle()
        Vehicle = self.env["fleet.vehicle"]
        Vehicle._cron_bf_insurance_vehicles()
        policy = self._auto_policy(car)
        self.assertFalse(car.bf_insurance_activity_id)
        policy.vehicle_ids = False
        Vehicle._cron_bf_insurance_vehicles()
        self.assertEqual(len(car.activity_ids), 1)

    def test_reminder_marked_done_by_hand_with_kept_activities(self):
        self.env.ref("mail.mail_activity_data_todo").keep_done = True
        car = self._vehicle()
        Vehicle = self.env["fleet.vehicle"]
        Vehicle._cron_bf_insurance_vehicles()
        car.activity_ids.action_feedback(feedback="vu")
        self.assertFalse(car.bf_insurance_activity_id)
        Vehicle._cron_bf_insurance_vehicles()
        self.assertEqual(len(car.activity_ids), 1)

    def test_vehicle_without_company_reminder_closes_at_once(self):
        car = self._vehicle(company_id=False)
        self.env["fleet.vehicle"]._cron_bf_insurance_vehicles()
        self.assertTrue(car.activity_ids)
        self._auto_policy(covers_all_vehicles=True)
        self.assertFalse(car.activity_ids)

    def test_moving_a_vehicle_takes_it_off_the_old_policies(self):
        other = self.env["res.company"].create({"name": "Autre essai h"})
        self.env.user.company_ids |= other
        car = self._vehicle()
        policy = self._auto_policy(car)
        car.with_context(allowed_company_ids=[self.company.id, other.id]).company_id = other
        self.assertFalse(policy.vehicle_ids)
        self.assertIn("taken off", policy.message_ids[:1].body)

    def test_the_vehicle_side_cannot_write_the_policies(self):
        car = self._vehicle()
        policy = self._auto_policy()
        with self.assertRaisesRegex(UserError, "from the policy"):
            car.with_user(self.admin).write({"bf_insurance_policy_ids": [(4, policy.id)]})

    def test_search_by_status(self):
        insured = self._vehicle("INS 001")
        bare = self._vehicle("NUE 002")
        self._auto_policy(insured)
        found = self.env["fleet.vehicle"].search([
            ("bf_insurance_status", "=", "uncovered"), ("company_id", "=", self.company.id),
        ])
        self.assertIn(bare, found)
        self.assertNotIn(insured, found)

    def test_a_policy_not_started_does_not_cover_yet(self):
        car = self._vehicle()
        self._auto_policy(car, date_start=self.today + relativedelta(days=10),
                          date_end=self.today + relativedelta(years=1))
        self.assertEqual(car.bf_insurance_status, "uncovered")

    def test_fleet_policy_covers_its_own_company_only(self):
        other = self.env["res.company"].create({"name": "Autre essai g"})
        self.env.user.company_ids |= other
        mine = self._vehicle("MIEN 1")
        theirs = self._vehicle("AUTRE 2", company_id=other.id)
        self._auto_policy(covers_all_vehicles=True)
        both = (mine | theirs).with_context(allowed_company_ids=[self.company.id, other.id])
        self.assertEqual(both.mapped("bf_insurance_status"), ["covered", "uncovered"])

    def test_scheduled_check_closes_the_reminder_of_an_archived_vehicle(self):
        car = self._vehicle()
        Vehicle = self.env["fleet.vehicle"]
        Vehicle._cron_bf_insurance_vehicles()
        self.assertTrue(car.activity_ids)
        # Archived without going through the vehicle's write (an import, SQL).
        self.env.cr.execute("UPDATE fleet_vehicle SET active = false WHERE id = %s", [car.id])
        car.invalidate_recordset()
        Vehicle._cron_bf_insurance_vehicles()
        self.assertFalse(car.with_context(active_test=False).activity_ids)

    def test_expiring_follows_the_lead_of_the_last_period(self):
        car = self._vehicle()
        current = self._auto_policy(car, date_end=self.today + relativedelta(days=20), renewal_lead_days=10)
        renewal = self.Policy.browse(current.action_renew()["res_id"])
        renewal.write({"date_end": self.today + relativedelta(days=60), "renewal_lead_days": 90})
        renewal.action_activate()
        car.invalidate_recordset()
        self.assertEqual(car.bf_insurance_until, renewal.date_end)
        self.assertEqual(car.bf_insurance_status, "expiring")

    def test_fleet_manager_duplicates_a_vehicle(self):
        manager = new_test_user(
            self.env, login="qa-flotte-copie-essai", groups="fleet.fleet_group_manager",
            email="qa-flotte-copie@example.com", company_id=self.company.id,
            company_ids=[(6, 0, [self.company.id])],
        )
        car = self._vehicle()
        self._auto_policy(car)
        twin = car.with_user(manager).copy()
        self.assertFalse(twin.sudo().bf_insurance_policy_ids)
        self.assertEqual(twin.bf_insurance_status, "uncovered")

    def test_a_past_policy_keeps_the_vehicle_that_moved(self):
        other = self.env["res.company"].create({"name": "Autre essai i"})
        self.env.user.company_ids |= other
        car = self._vehicle()
        past = self._auto_policy(car, date_start=self.today - relativedelta(years=2),
                                 date_end=self.today - relativedelta(years=1))
        self.assertEqual(past.state, "expired")
        car.with_context(allowed_company_ids=[self.company.id, other.id]).company_id = other
        self.assertEqual(past.vehicle_ids, car)

    def test_a_manager_of_another_company_is_not_the_recipient(self):
        other = self.env["res.company"].create({"name": "Autre essai j"})
        outsider = new_test_user(
            self.env, login="qa-flotte-ailleurs-essai",
            groups="fleet.fleet_group_manager,bf_insurance.group_bf_insurance_user",
            email="qa-flotte-ailleurs@example.com", company_id=other.id,
            company_ids=[(6, 0, [other.id])],
        )
        car = self._vehicle()
        car.sudo().manager_id = outsider
        self.env["fleet.vehicle"]._cron_bf_insurance_vehicles()
        self.assertEqual(car.activity_ids.user_id, self.admin)
