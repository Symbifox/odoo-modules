from datetime import date, datetime, timedelta

from odoo.tests import TransactionCase, new_test_user

# Thursday 10 December 2026; Montreal is UTC-5 in December.
DAY = date(2026, 12, 10)


def mtl(h, m=0, d=10):
    """Naive UTC for a Montreal wall-clock time on 2026-12-<d>."""
    return datetime(2026, 12, d, h, m) + timedelta(hours=5)


# The night before DAY, just after a 23:55 posting (Montreal).
NIGHT = mtl(0, 0, d=10)


class MetronomeCase(TransactionCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        # The assertions read English messages; a tenant may default to another language.
        cls.env["res.lang"]._activate_lang("en_US")
        cls.alice = new_test_user(cls.env, "mt_alice", groups="base.group_user", tz="America/Montreal",
                                  lang="en_US")
        cls.bob = new_test_user(cls.env, "mt_bob", groups="base.group_user", tz="America/Montreal",
                                lang="en_US")
        cls.admin = new_test_user(cls.env, "mt_admin", groups="base.group_user,base.group_system",
                                  tz="America/Montreal", lang="en_US")
        cls.Routine = cls.env["bf.metronome.routine"]
        cls.Event = cls.env["calendar.event"]
        cls.focus = cls.env.ref("bf_calendar_block.block_focus")

    def routine(self, user=None, **vals):
        user = user or self.alice
        vals.setdefault("name", "MT routine")
        routine = self.Routine.with_user(user).create(vals)
        # A new routine starts with the posting due NOW (real time); the essays post at
        # fixed moments, so they start from a blank slate.
        routine.sudo().last_target_date = False
        return routine

    def meeting(self, start, minutes, partners, state="accepted", show_as="busy", organizer=None):
        event = self.Event.sudo().create({
            "name": "MT meeting", "start": start, "stop": start + timedelta(minutes=minutes),
            "user_id": (organizer or self.bob).id,
            "partner_ids": [(6, 0, [p.id for p in partners])], "show_as": show_as,
        })
        event.attendee_ids.write({"state": state})
        return event

    def blocks(self, routine):
        return self.Event.sudo().with_context(active_test=False).search(
            [("bf_metronome_routine_id", "=", routine.id)])
