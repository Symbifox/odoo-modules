from datetime import timedelta
from unittest.mock import patch

from odoo import fields
from odoo.exceptions import AccessError, ValidationError
from odoo.tests import tagged
from odoo.tools import mute_logger

from .common import DAY, NIGHT, MetronomeCase, mtl


@tagged("post_install", "-at_install")
class TestRoutine(MetronomeCase):

    def test_preset_fills_the_routine(self):
        routine = self.routine(preset="protected_morning")
        self.assertEqual(routine.end_mode, "first_meeting")
        self.assertEqual((routine.start_time, routine.end_time), (8.0, 12.0))
        self.assertEqual([routine[d] for d in ("mon", "fri", "sat", "sun")], [True, True, False, False])
        self.assertEqual(routine.block_type_id, self.focus)
        self.assertEqual(routine.name, "MT routine", "a name given wins over the preset's")

    def test_until_first_meeting(self):
        routine = self.routine(preset="protected_morning")
        self.meeting(mtl(10), 60, [self.alice.partner_id, self.bob.partner_id])
        block = routine._bf_post(NIGHT)
        self.assertEqual((block.start, block.stop), (mtl(8), mtl(10)))
        self.assertEqual(block.user_id, self.alice)
        self.assertEqual(block.partner_ids, self.alice.partner_id)
        self.assertEqual(block.bf_block_type_id, self.focus)
        self.assertEqual(block.show_as, "busy")
        self.assertEqual(block.bf_metronome_date, DAY)
        self.assertIn("My routines", block.description)
        self.assertEqual(routine.last_target_date, DAY)

    def test_no_meeting_falls_back_on_the_latest_end(self):
        routine = self.routine(preset="protected_morning")
        block = routine._bf_post(NIGHT)
        self.assertEqual((block.start, block.stop), (mtl(8), mtl(12)))

    def test_declined_and_lonely_events_are_not_meetings(self):
        routine = self.routine(preset="protected_morning")
        declined = self.meeting(mtl(9), 30, [self.alice.partner_id, self.bob.partner_id])
        declined.attendee_ids.filtered(lambda a: a.partner_id == self.alice.partner_id).state = "declined"
        self.meeting(mtl(9, 30), 30, [self.alice.partner_id], organizer=self.alice)
        self.meeting(mtl(10), 30, [self.alice.partner_id, self.bob.partner_id], show_as="free")
        block = routine._bf_post(NIGHT)
        self.assertEqual(block.stop, mtl(12))

    def test_too_short_is_skipped(self):
        routine = self.routine(preset="protected_morning", min_minutes=15)
        self.meeting(mtl(8, 10), 30, [self.alice.partner_id, self.bob.partner_id])
        self.assertFalse(routine._bf_post(NIGHT))
        self.assertFalse(self.blocks(routine))
        self.assertIn("less than 15", routine.last_result)
        self.assertEqual(routine.last_target_date, DAY)

    def test_meeting_under_way_is_skipped(self):
        routine = self.routine(preset="protected_morning")
        self.meeting(mtl(7, 30), 90, [self.alice.partner_id, self.bob.partner_id])
        self.assertFalse(routine._bf_post(NIGHT))
        self.assertIn("under way", routine.last_result)

    def test_posted_over_existing_meeting(self):
        routine = self.routine(preset="daily_focus")
        meeting = self.meeting(mtl(10), 30, [self.alice.partner_id, self.bob.partner_id])
        block = routine._bf_post(NIGHT)
        self.assertEqual((block.start, block.stop), (mtl(9), mtl(11)))
        self.assertTrue(meeting.active)
        self.assertEqual(meeting.start, mtl(10))
        self.assertEqual(meeting.attendee_ids.mapped("state"), ["accepted", "accepted"])

    def test_once_per_day_even_if_the_block_is_deleted(self):
        routine = self.routine(preset="daily_focus")
        block = routine._bf_post(NIGHT)
        self.assertTrue(block)
        self.assertFalse(routine._bf_post(NIGHT + timedelta(minutes=5)))
        block.unlink()
        self.assertFalse(routine._bf_post(NIGHT + timedelta(minutes=10)))
        self.assertFalse(self.blocks(routine))

    def test_existing_block_of_the_day_is_not_doubled(self):
        routine = self.routine(preset="daily_focus")
        routine._bf_post(NIGHT)
        routine.sudo().last_target_date = False
        routine._bf_post(NIGHT)
        self.assertEqual(len(self.blocks(routine)), 1)

    def test_day_not_selected(self):
        routine = self.routine(preset="weekly_review")  # Friday only; DAY is a Thursday
        self.assertFalse(routine._bf_post(NIGHT))
        self.assertFalse(self.blocks(routine))
        friday = routine._bf_post(NIGHT + timedelta(days=1))
        self.assertEqual(friday.start, mtl(15, d=11))

    def test_whole_day(self):
        routine = self.routine(preset="no_meeting_day", wed=False, thu=True)
        block = routine._bf_post(NIGHT)
        self.assertTrue(block.allday)
        self.assertEqual(block.start_date, DAY)

    def test_time_zone_of_the_organization(self):
        self.alice.company_id.partner_id.tz = "Europe/Paris"
        mine = self.routine(preset="daily_focus", tz_mode="person")
        org = self.routine(preset="daily_focus", tz_mode="organization", name="Org")
        self.assertEqual(org.tz, "Europe/Paris")
        # 9:00 in Paris (UTC+1) is 08:00 UTC; the night there comes 6 hours earlier.
        self.assertEqual(org._bf_post(mtl(19, d=9)).start.hour, 8)
        self.assertEqual(mine._bf_post(NIGHT).start, mtl(9))

    def test_already_over_is_not_posted(self):
        routine = self.routine(preset="daily_focus", run_time=12.0, start_time=9.0, end_time=11.0)
        # Run time 12:00 is after the start: the block is for the next day, never in the past.
        block = routine._bf_post(mtl(12, 30))
        self.assertEqual(block.start, mtl(9, d=11))

    def test_inactive_person_gets_nothing(self):
        routine = self.routine(preset="daily_focus")
        self.alice.active = False
        self.assertFalse(routine._bf_post(NIGHT))

    def test_ownership(self):
        routine = self.routine(user_id=self.bob.id, assigned_by_id=self.admin.id)
        self.assertEqual(routine.user_id, self.alice, "a routine is created for oneself")
        self.assertFalse(routine.assigned_by_id, "nobody claims to have set it up")
        with self.assertRaises(AccessError):
            routine.with_user(self.alice).write({"user_id": self.bob.id})
        with self.assertRaises(AccessError):
            routine.with_user(self.alice).write({"assigned_by_id": self.admin.id})
        for other in (self.bob, self.admin):
            self.assertFalse(self.Routine.with_user(other).search([("id", "=", routine.id)]))
            with self.assertRaises(AccessError):
                routine.with_user(other).read(["name"])

    @mute_logger("odoo.addons.bf_metronome.models.routine")
    def test_cron_isolates_a_failing_routine(self):
        bad = self.routine(preset="daily_focus", name="Bad")
        good = self.routine(user=self.bob, preset="daily_focus", name="Good")
        original = type(self.Routine)._bf_post

        def post(routine, now=None):
            if routine.id == bad.id:
                raise ValueError("boom")
            return original(routine, NIGHT)

        with patch.object(type(self.Routine), "_bf_post", post):
            self.Routine._cron_bf_metronome_post()
        self.assertTrue(self.blocks(good))
        self.assertIn("boom", bad.sudo().last_result)

    def test_meetings_are_read_as_superuser_but_only_the_persons(self):
        routine = self.routine(preset="protected_morning")
        # Bob's own meeting, without Alice, does not end Alice's block.
        self.meeting(mtl(9), 30, [self.bob.partner_id, self.admin.partner_id])
        self.assertEqual(routine._bf_post(NIGHT).stop, mtl(12))

    def test_a_new_routine_starts_with_the_next_posting(self):
        routine = self.Routine.with_user(self.alice).create({"name": "New", "preset": "no_meeting_day"})
        _run, due = routine._bf_due(fields.Datetime.now())
        self.assertEqual(routine.last_target_date, due)
        self.assertFalse(routine._bf_post(fields.Datetime.now()), "the day under way is left alone")

    def test_a_reactivated_routine_starts_with_the_next_posting(self):
        routine = self.routine(preset="daily_focus")
        routine.with_user(self.alice).active = False
        routine.sudo().last_target_date = False
        routine.with_user(self.alice).active = True
        self.assertTrue(routine.last_target_date)

    def test_whole_day_in_the_past_is_not_posted(self):
        routine = self.routine(preset="no_meeting_day", wed=False, thu=True, run_time=6.0, start_time=8.0)
        # 06:00 is before 08:00: the posting of Thursday 06:00 is for Thursday itself. Read
        # on Friday at 05:00 (a cron that was down, a routine created then), that day is over.
        self.assertFalse(routine._bf_post(mtl(5, d=11)))
        self.assertIn("already be over", routine.last_result)

    def test_empty_organization_time_zone_falls_back_on_the_person(self):
        self.alice.company_id.partner_id.tz = False
        self.env["ir.config_parameter"].sudo().set_param("bf_timezone.default_tz", "")
        org = self.routine(preset="daily_focus", tz_mode="organization")
        self.assertEqual(org.tz, "America/Montreal")
        self.assertEqual(org._bf_post(NIGHT).start, mtl(9))

    def test_block_type_must_be_a_work_block(self):
        other = self.env["calendar.event.type"].create({"name": "MT not a block"})
        with self.assertRaises(ValidationError):
            self.routine(block_type_id=other.id)

    def test_nobody_tags_an_event_as_a_routine_block(self):
        mine = self.routine(preset="protected_morning")
        bobs = self.routine(user=self.bob, preset="protected_morning", name="Bob's")
        meeting = self.meeting(mtl(9), 30, [self.alice.partner_id, self.bob.partner_id], organizer=self.alice)
        with self.assertRaises(AccessError):
            meeting.with_user(self.alice).write({"bf_metronome_routine_id": bobs.id})
        with self.assertRaises(AccessError):
            meeting.with_user(self.alice).write({"bf_metronome_date": DAY})
        with self.assertRaises(AccessError):
            mine.with_user(self.alice).write({"event_ids": [(4, meeting.id)]})
        with self.assertRaises(AccessError):
            self.Event.with_user(self.alice).create({
                "name": "Fake", "start": mtl(9), "stop": mtl(10), "bf_metronome_routine_id": mine.id})
        # Bob's first meeting is still seen, and his block still posted.
        self.assertEqual(bobs._bf_post(NIGHT).stop, mtl(9))

    def test_a_team_routine_is_archived_not_deleted(self):
        routine = self.routine(preset="daily_focus")
        routine.sudo().team_key = "daily_focus"
        routine.with_user(self.alice).unlink()
        self.assertTrue(routine.exists())
        self.assertFalse(routine.active)
        plain = self.routine(preset="daily_focus", name="Plain")
        plain.with_user(self.alice).unlink()
        self.assertFalse(plain.exists())
