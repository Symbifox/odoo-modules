from datetime import datetime, time, timedelta, timezone
from zoneinfo import ZoneInfo

from odoo import fields
from odoo.exceptions import AccessError
from odoo.tests import tagged

from .common import DAY, MetronomeCase, mtl


@tagged("post_install", "-at_install")
class TestProtectedWarning(MetronomeCase):

    def block(self, user, start, minutes, allday=False):
        vals = {"name": "Private title", "user_id": user.id, "start": start,
                "stop": start + timedelta(minutes=minutes),
                "partner_ids": [(6, 0, [user.partner_id.id])], "bf_block_type_id": self.focus.id}
        if allday:
            vals.update(allday=True, start_date=DAY, stop_date=DAY)
        return self.Event.sudo().create(vals)

    def draft(self, start, minutes, partners):
        return self.Event.with_user(self.alice).new({
            "name": "Draft", "start": start, "stop": start + timedelta(minutes=minutes),
            "user_id": self.alice.id, "partner_ids": [(6, 0, [p.id for p in partners])]})

    def test_invitee_with_a_block_is_named(self):
        self.block(self.bob, mtl(9), 120)
        warning = self.draft(mtl(10), 30, [self.alice.partner_id, self.bob.partner_id]) \
            .bf_metronome_protected_warning
        self.assertIn(self.bob.name, warning)
        self.assertNotIn("Private title", warning)

    def test_no_overlap_no_warning(self):
        self.block(self.bob, mtl(9), 60)
        self.assertFalse(self.draft(mtl(10), 30, [self.alice.partner_id, self.bob.partner_id])
                         .bf_metronome_protected_warning)

    def test_own_block_is_not_a_warning(self):
        self.block(self.alice, mtl(9), 120)
        self.assertFalse(self.draft(mtl(10), 30, [self.alice.partner_id, self.bob.partner_id])
                         .bf_metronome_protected_warning)

    def test_free_block_is_not_protected(self):
        block = self.block(self.bob, mtl(9), 120)
        block.show_as = "free"
        self.assertFalse(self.draft(mtl(10), 30, [self.alice.partner_id, self.bob.partner_id])
                         .bf_metronome_protected_warning)

    def test_all_day_block(self):
        self.block(self.bob, mtl(8), 600, allday=True)
        self.assertIn(self.bob.name, self.draft(mtl(14), 30, [self.alice.partner_id, self.bob.partner_id])
                      .bf_metronome_protected_warning)

    def test_saving_is_not_blocked(self):
        self.block(self.bob, mtl(9), 120)
        event = self.Event.with_user(self.alice).create({
            "name": "Saved anyway", "start": mtl(10), "stop": mtl(10, 30),
            "partner_ids": [(6, 0, [self.alice.partner_id.id, self.bob.partner_id.id])]})
        self.assertTrue(event.bf_metronome_protected_warning)


@tagged("post_install", "-at_install")
class TestShortMeetings(MetronomeCase):

    def save(self, minutes, partners, user=None, **extra):
        user = user or self.alice
        vals = dict({"name": "Meeting", "start": fields.Datetime.to_string(mtl(10)),
                     "stop": fields.Datetime.to_string(mtl(10) + timedelta(minutes=minutes)),
                     "partner_ids": [(6, 0, [p.id for p in partners])]}, **extra)
        result = self.Event.with_user(user).web_save(vals, {"stop": {}})
        event = self.Event.browse(result[0]["id"]).sudo()
        return round((event.stop - event.start).total_seconds() / 60)

    def both(self):
        return [self.alice.partner_id, self.bob.partner_id]

    def test_off_by_default(self):
        self.assertEqual(self.save(30, self.both()), 30)

    def test_shortened_from_the_form(self):
        self.alice.with_user(self.alice).write({"bf_metronome_short_meetings": True})
        self.assertEqual(self.save(30, self.both()), 25)
        self.assertEqual(self.save(45, self.both()), 40)
        self.assertEqual(self.save(60, self.both()), 50)
        self.assertEqual(self.save(90, self.both()), 80)
        self.assertEqual(self.save(20, self.both()), 20)
        self.assertEqual(self.save(50, self.both()), 50)

    def test_never_alone_nor_a_block_nor_by_create(self):
        self.alice.with_user(self.alice).write({"bf_metronome_short_meetings": True})
        self.assertEqual(self.save(30, [self.alice.partner_id]), 30)
        self.assertEqual(self.save(60, self.both(), bf_block_type_id=self.focus.id), 60)
        event = self.Event.with_user(self.alice).create({
            "name": "Synchronized", "start": mtl(10), "stop": mtl(10, 30),
            "partner_ids": [(6, 0, [p.id for p in self.both()])]})
        self.assertEqual(event.stop, mtl(10, 30))

    def test_the_editing_form_never_shortens(self):
        self.alice.with_user(self.alice).write({"bf_metronome_short_meetings": True})
        event = self.Event.with_user(self.alice).create({
            "name": "Existing", "start": mtl(10), "stop": mtl(10, 30),
            "partner_ids": [(6, 0, [p.id for p in self.both()])]})
        event.web_save({"stop": fields.Datetime.to_string(mtl(11))}, {"stop": {}})
        self.assertEqual(event.stop, mtl(11))


@tagged("post_install", "-at_install")
class TestTeamRoutine(MetronomeCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.team = cls.env["res.groups"].create({
            "name": "MT team", "users": [(6, 0, [cls.alice.id, cls.bob.id])]})
        cls.portal = cls.env["res.users"].create({
            "name": "MT portal", "login": "mt_portal",
            "groups_id": [(6, 0, [cls.env.ref("base.group_portal").id])]})
        cls.team.users = [(4, cls.portal.id)]

    def wizard(self, **vals):
        return self.env["bf.metronome.team.routine"].with_user(self.admin).create(
            dict({"group_id": self.team.id, "preset": "no_meeting_day", "weekday": "thu"}, **vals))

    def mine(self, user):
        return self.Routine.with_user(user).with_context(active_test=False).search([])

    def test_each_member_gets_their_own(self):
        wizard = self.wizard()
        self.assertEqual(wizard.member_count, 2, "internal and active members only")
        wizard.action_apply()
        for user in (self.alice, self.bob):
            routine = self.mine(user)
            self.assertEqual(len(routine), 1)
            self.assertEqual(routine.assigned_by_id, self.admin)
            self.assertEqual(routine.user_id, user)
            self.assertEqual(routine.tz_mode, "organization")
            self.assertEqual([routine[d] for d in ("wed", "thu")], [False, True])
        self.assertFalse(self.Routine.sudo().with_context(active_test=False).search(
            [("user_id", "=", self.portal.id)]))
        self.assertFalse(self.Routine.with_user(self.admin).search([("user_id", "!=", self.admin.id)]),
                         "the administrator does not see the routines afterwards")

    def test_the_person_keeps_control_and_archiving_holds(self):
        self.wizard().action_apply()
        routine = self.mine(self.alice)
        routine.with_user(self.alice).write({"start_time": 9.0, "active": False})
        result = self.wizard().action_apply()
        self.assertIn("0 routine(s) set up; 2 person(s) already", result["params"]["message"])
        self.assertEqual(self.mine(self.alice), routine, "an archived routine is not recreated")
        self.assertFalse(routine.active)

    def test_preset_changed_or_routine_deleted_is_not_recreated(self):
        self.wizard().action_apply()
        self.mine(self.alice).with_user(self.alice).write({"preset": "custom"})
        self.mine(self.bob).with_user(self.bob).unlink()
        result = self.wizard().action_apply()
        self.assertIn("0 routine(s) set up", result["params"]["message"])
        self.assertEqual(len(self.mine(self.alice)), 1)
        self.assertEqual(len(self.mine(self.bob)), 1)
        self.assertFalse(self.mine(self.bob).active)

    def test_only_an_administrator(self):
        with self.assertRaises(AccessError):
            self.env["bf.metronome.team.routine"].with_user(self.alice).create({"group_id": self.team.id})
        # Her own wizard, slipped in as superuser: the action itself still refuses her.
        wizard = self.env["bf.metronome.team.routine"].with_user(self.alice).sudo().create(
            {"group_id": self.team.id, "preset": "no_meeting_day", "weekday": "thu"})
        with self.assertRaisesRegex(AccessError, "Only an administrator"):
            wizard.with_user(self.alice).action_apply()
        self.assertFalse(self.Routine.sudo().search([("user_id", "in", (self.alice | self.bob).ids)]))

    def test_wizard_of_another_admin_is_not_readable(self):
        other = self.env["res.users"].create({
            "name": "MT admin 2", "login": "mt_admin2",
            "groups_id": [(6, 0, [self.env.ref("base.group_system").id])]})
        wizard = self.wizard()
        self.assertFalse(self.env["bf.metronome.team.routine"].with_user(other).search([("id", "=", wizard.id)]))


@tagged("post_install", "-at_install")
class TestWeekHoursOnRoutine(MetronomeCase):

    def test_kept_hours_this_week(self):
        routine = self.routine(preset="daily_focus")
        Week = self.env["bf.metronome.week"]
        today = datetime.now(timezone.utc).astimezone(ZoneInfo("America/Montreal")).date()
        wednesday = Week._bf_monday(today) + timedelta(days=2)
        start = datetime.combine(wednesday, time(15, 0))  # 10:00 in Montreal
        self.Event.sudo().create({
            "name": "Block", "start": start, "stop": start + timedelta(hours=2), "user_id": self.alice.id,
            "partner_ids": [(6, 0, [self.alice.partner_id.id])], "bf_block_type_id": self.focus.id,
            "bf_metronome_routine_id": routine.id, "bf_metronome_date": wednesday})
        self.meeting(start + timedelta(minutes=30), 30, [self.alice.partner_id, self.bob.partner_id])
        figures = Week._bf_current_week_protected(self.alice)
        self.assertEqual(figures, {"protected": 2.0, "kept": 1.5})
        self.assertEqual((routine.week_protected_hours, routine.week_kept_hours), (2.0, 1.5))
        other = self.routine(preset="weekly_review", name="Other")
        self.assertEqual(other.week_protected_hours, 0.0, "per routine")


@tagged("post_install", "-at_install")
class TestFrenchName(MetronomeCase):

    def test_french_name_is_a_translation_not_the_source(self):
        from odoo.addons.bf_metronome.hooks import set_french_names
        self.env["res.lang"]._activate_lang("fr_CA")
        module = self.env["ir.module.module"].search([("name", "=", "bf_metronome")])
        set_french_names(self.env)
        module.flush_recordset()
        self.env.cr.execute("SELECT shortdesc->>'en_US', shortdesc->>'fr_CA' FROM ir_module_module WHERE id = %s",
                            [module.id])
        self.assertEqual(self.env.cr.fetchone(), ("Metronome - Time Management", "Métronome - Gestion du temps"))
        found = self.env["ir.module.module"].with_context(lang="fr_CA").search(
            [("shortdesc", "ilike", "Gestion du temps")])
        self.assertIn(module, found)
