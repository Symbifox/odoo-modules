from datetime import timedelta
from unittest.mock import patch

from odoo import fields
from odoo.tests import TransactionCase, new_test_user, tagged


@tagged("post_install", "-at_install")
class TestFocusDnd(TransactionCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.env["ir.config_parameter"].sudo().set_param("bf_email.dnd_enabled", "1")
        cls.alice = new_test_user(cls.env, "mtd_alice", groups="base.group_user", tz="America/Montreal")
        cls.Dnd = cls.env["bf.dnd"]
        cls.Pomodoro = cls.env["bf.metronome.pomodoro"].with_user(cls.alice)
        cls.focus = cls.env.ref("bf_calendar_block.block_focus")

    def state(self):
        return self.Dnd._state_for(self.alice)

    def test_focus_pomodoro_silences(self):
        self.assertFalse(self.state()["active"])
        self.Pomodoro.bf_pomodoro_start("focus")
        state = self.state()
        self.assertEqual((state["active"], state["reason"]), (True, "focus"))
        self.assertTrue(self.alice.bf_dnd_last_state, "announced at once")
        self.assertEqual(self.alice.with_user(self.alice).bf_dnd_state()["reason"], "concentration")
        self.Pomodoro.bf_pomodoro_stop()
        self.assertFalse(self.state()["active"])
        self.assertFalse(self.alice.bf_dnd_last_state)

    def test_breaks_do_not(self):
        self.Pomodoro.bf_pomodoro_start("short_break")
        self.assertFalse(self.state()["active"])

    def test_the_person_can_say_no(self):
        self.alice.with_user(self.alice).write({"bf_metronome_dnd_pomodoro": False})
        self.Pomodoro.bf_pomodoro_start("focus")
        self.assertFalse(self.state()["active"])

    def test_instance_switch_off(self):
        self.env["ir.config_parameter"].sudo().set_param("bf_email.dnd_enabled", "0")
        self.Pomodoro.bf_pomodoro_start("focus")
        self.assertFalse(self.state()["active"])

    def test_disturb_me_anyway_wins(self):
        self.Pomodoro.bf_pomodoro_start("focus")
        self.alice.with_user(self.alice).action_bf_dnd_off()
        self.assertFalse(self.state()["active"])
        self.assertTrue(self.alice.bf_dnd_manual_off_until)

    def block(self, minutes_left, type_=None):
        now = fields.Datetime.now()
        return self.env["calendar.event"].sudo().create({
            "name": "Focus", "user_id": self.alice.id, "start": now - timedelta(minutes=30),
            "stop": now + timedelta(minutes=minutes_left),
            "partner_ids": [(6, 0, [self.alice.partner_id.id])],
            "bf_block_type_id": (type_ or self.focus).id})

    def test_focus_blocks_only_when_chosen(self):
        block = self.block(60)
        self.assertFalse(self.state()["active"], "off by default")
        self.alice.with_user(self.alice).write({"bf_metronome_dnd_blocks": True})
        state = self.state()
        self.assertEqual(state["reason"], "focus")
        self.assertEqual(state["until"], block.stop - timedelta(minutes=15))
        self.assertTrue(self.alice.bf_dnd_last_state, "turning the preference on switches at once")

    def test_last_quarter_hour_of_a_block_is_audible(self):
        self.alice.with_user(self.alice).write({"bf_metronome_dnd_blocks": True})
        self.block(10)
        self.assertFalse(self.state()["active"])

    def test_other_block_types_do_not(self):
        self.alice.with_user(self.alice).write({"bf_metronome_dnd_blocks": True})
        self.block(60, self.env.ref("bf_calendar_block.block_catch_up"))
        self.assertFalse(self.state()["active"])

    def test_tick_sees_a_block_that_begins(self):
        self.alice.sudo().write({"bf_metronome_dnd_blocks": True})
        self.alice.sudo().bf_dnd_last_state = False
        self.block(60)
        with patch.object(type(self.Dnd), "_push_state") as push:
            self.Dnd._cron_bf_dnd_tick()
        self.assertTrue(self.alice.bf_dnd_last_state)
        self.assertTrue(any(call.args[0] == self.alice for call in push.call_args_list))
