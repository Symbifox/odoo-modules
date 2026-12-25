from datetime import datetime, timedelta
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

    def test_a_chosen_time_zone_keeps_its_hours(self):
        # A person living in Auckland who keeps the hours of Montreal.
        self.alice.tz = "Pacific/Auckland"
        self.alice.company_id.partner_id.tz = "Pacific/Auckland"
        mine = self.routine(preset="protected_morning", name="Mine")
        self.assertEqual(mine.tz, "Pacific/Auckland")
        routine = self.routine(preset="protected_morning", tz_mode="chosen",
                               tz_chosen="America/Toronto", run_time=23 + 59 / 60.0)
        self.assertEqual(routine.tz, "America/Toronto")
        self.meeting(mtl(10), 60, [self.alice.partner_id, self.bob.partner_id])
        # At 23:58 in Montreal (17:58 the next day in Auckland), Thursday is not due yet.
        self.assertFalse(routine._bf_post(mtl(23, 58, d=9)))
        self.assertEqual(routine.last_target_date, DAY - timedelta(days=1))
        block = routine._bf_post(NIGHT)
        self.assertEqual((block.start, block.stop), (mtl(8), mtl(10)))
        self.assertEqual(block.bf_metronome_date, DAY)
        self.assertIn("08:00 to 10:00", routine.last_result)

    def test_a_chosen_time_zone_follows_the_change_of_hour(self):
        self.alice.tz = "Pacific/Auckland"
        routine = self.routine(preset="daily_focus", tz_mode="chosen", tz_chosen="America/Toronto")
        # Monday 13 July 2026: Montreal is UTC-4 in summer, 9:00 there is 13:00 UTC.
        block = routine._bf_post(datetime(2026, 7, 13, 4, 0))
        self.assertEqual(block.start, datetime(2026, 7, 13, 13, 0))

    def test_a_chosen_time_zone_is_required(self):
        with self.assertRaises(ValidationError):
            self.routine(preset="daily_focus", tz_mode="chosen")

    def test_an_unknown_chosen_time_zone_falls_back_on_the_person(self):
        routine = self.routine(preset="daily_focus", tz_mode="chosen", tz_chosen="America/Toronto")
        self.env.cr.execute("UPDATE bf_metronome_routine SET tz_chosen = 'Mars/Olympus' WHERE id = %s",
                            [routine.id])
        routine.invalidate_recordset()
        self.assertEqual(routine._bf_tz_name(), "America/Montreal")
        self.assertEqual(routine._bf_post(NIGHT).start, mtl(9))

    def test_a_change_skips_a_day_under_way(self):
        routine = self.routine(preset="daily_focus")  # 9:00 to 11:00
        now = mtl(10, d=9)  # Wednesday, 10:00 in Montreal: Wednesday's block has begun
        with patch.object(fields.Datetime, "now", return_value=now):
            routine.with_user(self.alice).write({"end_time": 11.5})
        self.assertEqual(routine.last_target_date, DAY - timedelta(days=1))
        self.assertFalse(routine._bf_post(now), "the day under way is left alone")

    def test_a_change_of_time_zone_skips_a_day_under_way(self):
        routine = self.routine(preset="daily_focus")
        # Wednesday 21:00 UTC is Thursday 10:00 in Auckland: the 9:00-11:00 block is under way.
        now = mtl(16, d=9)
        with patch.object(fields.Datetime, "now", return_value=now):
            routine.with_user(self.alice).write({"tz_mode": "chosen", "tz_chosen": "Pacific/Auckland"})
        self.assertFalse(routine._bf_post(now))
        self.assertFalse(self.blocks(routine))

    def test_a_change_keeps_a_day_not_begun(self):
        routine = self.routine(preset="daily_focus")
        routine.sudo().last_target_date = DAY - timedelta(days=1)  # Wednesday's block was posted
        now = mtl(21, d=9)  # Wednesday 21:00: the posting moves to 20:00, for Thursday
        with patch.object(fields.Datetime, "now", return_value=now):
            routine.with_user(self.alice).write({"run_time": 20.0})
        self.assertEqual(routine.last_target_date, DAY - timedelta(days=1))
        self.assertEqual(routine._bf_post(now).start, mtl(9))

    def test_a_change_of_day_skips_a_whole_day_under_way(self):
        routine = self.routine(preset="no_meeting_day", wed=False, fri=True)
        now = mtl(10, d=10)  # Thursday, 10:00
        with patch.object(fields.Datetime, "now", return_value=now):
            routine.with_user(self.alice).write({"thu": True})
        self.assertFalse(routine._bf_post(now))
        self.assertFalse(self.blocks(routine))
        self.assertIn("had begun", routine.last_result)

    def test_a_change_of_day_keeps_a_whole_day_not_begun(self):
        routine = self.routine(preset="no_meeting_day", wed=False, fri=True)
        now = mtl(23, 57, d=9)  # Wednesday 23:57: Thursday has not begun
        with patch.object(fields.Datetime, "now", return_value=now):
            routine.with_user(self.alice).write({"thu": True})
        self.assertFalse(routine.last_target_date)
        self.assertEqual(routine._bf_post(now).start_date, DAY)

    def test_a_change_of_name_skips_nothing(self):
        routine = self.routine(preset="daily_focus")
        with patch.object(fields.Datetime, "now", return_value=mtl(10, d=9)):
            routine.with_user(self.alice).write({"name": "Renamed"})
        self.assertFalse(routine.last_target_date)

    def test_an_empty_chosen_time_zone_is_refused(self):
        routine = self.routine(preset="daily_focus")
        with self.assertRaises(ValidationError):
            routine.with_user(self.alice).write({"tz_mode": "chosen"})


@tagged("post_install", "-at_install")
class TestArchiveOver(MetronomeCase):
    """A block leaves the calendar once over, and stays in the reading."""

    def test_a_block_over_is_archived_and_marked_done(self):
        routine = self.routine(preset="daily_focus")
        block = routine._bf_post(NIGHT)
        self.assertEqual(block.stop, mtl(11))
        self.assertFalse(self.Routine._bf_archive_over(mtl(10, 59)))
        self.assertTrue(block.active)
        self.assertEqual(self.Routine._bf_archive_over(mtl(11)), block)
        self.assertFalse(block.active)
        self.assertTrue(block.bf_metronome_done)
        self.assertEqual(routine.event_count, 1, "an archived block was still posted")

    def test_a_block_archived_by_the_person_is_not_done(self):
        routine = self.routine(preset="daily_focus")
        block = routine._bf_post(NIGHT)
        block.with_user(self.alice).write({"active": False})
        self.assertFalse(self.Routine._bf_archive_over(mtl(12)))
        self.assertFalse(block.bf_metronome_done)

    def test_an_archived_block_is_not_posted_again(self):
        routine = self.routine(preset="daily_focus")
        routine._bf_post(NIGHT)
        self.Routine._bf_archive_over(mtl(12))
        routine.sudo().last_target_date = False
        self.assertFalse(routine._bf_post(mtl(12)))
        self.assertEqual(len(self.blocks(routine)), 1)

    def test_a_whole_day_is_over_at_the_end_of_its_day_in_the_routine_zone(self):
        routine = self.routine(preset="no_meeting_day")
        block = self.Event.sudo().create({
            "name": "MT day", "allday": True, "start_date": DAY, "stop_date": DAY,
            "user_id": self.alice.id, "partner_ids": [(6, 0, [self.alice.partner_id.id])],
            "bf_block_type_id": self.focus.id,
            "bf_metronome_routine_id": routine.id, "bf_metronome_date": DAY})
        # 23:30 in Montreal on DAY is already the next day in UTC: not over yet.
        self.assertFalse(self.Routine._bf_archive_over(mtl(23, 30)))
        self.assertEqual(self.Routine._bf_archive_over(mtl(0, 1, d=11)), block)

    def test_only_the_routine_marks_a_block_done(self):
        routine = self.routine(preset="daily_focus")
        block = routine._bf_post(NIGHT)
        with self.assertRaises(AccessError):
            block.with_user(self.alice).write({"bf_metronome_done": True})

    def test_the_cron_archives_after_posting(self):
        routine = self.routine(preset="daily_focus")
        block = routine._bf_post(NIGHT)
        with patch.object(fields.Datetime, "now", return_value=mtl(12)):
            self.Routine._cron_bf_metronome_post()
        self.assertFalse(block.active)
        self.assertTrue(block.bf_metronome_done)

    def test_a_failure_to_archive_keeps_the_postings(self):
        routine = self.routine(preset="daily_focus")

        def boom(model, now):
            raise ValueError("boom")

        with patch.object(type(self.Routine), "_bf_archive_over", boom), \
                patch.object(fields.Datetime, "now", return_value=NIGHT), \
                mute_logger("odoo.addons.bf_metronome.models.routine"):
            self.Routine._cron_bf_metronome_post()
        self.assertTrue(self.blocks(routine).active, "the block posted before the failure is kept")
