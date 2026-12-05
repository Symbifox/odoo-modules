"""Moderators seated on rooms created by the button.

The defect: a room created from a calendar event had a single member, the
service account. The host came in through the public link as a guest, with no
moderation rights and no notification, and the room appeared nowhere in their
Talk list. Such rooms were found on a real database, all created for
meetings an assistant had put in the calendar.

Nextcloud is replaced by a small fake that keeps the room's participant list,
so each test reads what the room would really contain afterwards, not which
URLs were called.
"""

from unittest.mock import patch

import requests

from odoo.exceptions import AccessError
from odoo.tests import TransactionCase, new_test_user, tagged

from ..models.calendar_event import grant_talk_moderation, moderator_accounts

_MOD = "odoo.addons.bf_calendar_nc_talk.models.calendar_event.requests"


class _Resp:
    def __init__(self, status_code, payload=None):
        self.status_code = status_code
        self._payload = payload
        self.text = str(payload)

    def json(self):
        return self._payload


class _BadJson:
    status_code = 200
    text = "<html>maintenance</html>"

    def json(self):
        raise ValueError("Expecting value")


class FakeTalk:
    """Just enough of the Spreed OCS API: create, add, list, promote."""

    def __init__(self, owner="fox-bot", fail=None, canonical=None, extra=None,
                 silent_add=False, bad_list=None):
        self.owner = owner
        self.fail = fail or {}  # step -> status code, or an exception to raise
        self.canonical = canonical or {}  # parameter spelling -> Nextcloud's own id
        self.extra = extra or []  # non-user actors already in every new room
        self.silent_add = silent_add  # answers 200 but adds nobody
        self.bad_list = bad_list  # "html" or "no-data": unparseable participant list
        self.rooms = {}
        self.calls = []

    def _fail(self, step):
        failure = self.fail.get(step)
        if isinstance(failure, Exception):
            raise failure
        return _Resp(failure, {"ocs": {"data": []}}) if failure else None

    def post(self, url, auth=None, headers=None, data=None, timeout=None):
        self.calls.append(("POST", url, dict(data or {})))
        if url.endswith("/api/v4/room"):
            token = "tok%d" % (len(self.rooms) + 1)
            self.rooms[token] = [
                {"attendeeId": 1, "actorType": "users", "actorId": self.owner,
                 "participantType": 1}] + [dict(e) for e in self.extra]
            return _Resp(201, {"ocs": {"data": {"token": token}}})
        token = url.split("/room/")[1].split("/")[0]
        room = self.rooms[token]
        if url.endswith("/participants"):
            failed = self._fail("add")
            if failed:
                return failed
            actor = self.canonical.get(data["newParticipant"], data["newParticipant"])
            if not self.silent_add and not any(
                    p["actorType"] == "users" and p["actorId"] == actor for p in room):
                room.append({"attendeeId": 100 + len(room), "actorType": "users",
                             "actorId": actor, "participantType": 3})
            return _Resp(200, {"ocs": {"data": []}})
        if url.endswith("/moderators"):
            failed = self._fail("promote")
            if failed:
                return failed
            for p in room:
                if p["attendeeId"] == data["attendeeId"]:
                    p["participantType"] = 2
            return _Resp(200, {"ocs": {"data": []}})
        raise AssertionError("unexpected POST %s" % url)

    def get(self, url, auth=None, headers=None, timeout=None):
        self.calls.append(("GET", url, {}))
        failed = self._fail("list")
        if failed:
            return failed
        token = url.split("/room/")[1].split("/")[0]
        if self.bad_list == "html":
            return _BadJson()
        if self.bad_list == "no-data":
            return _Resp(200, {"ocs": {"meta": {"status": "ok"}}})
        # Non-user actors last: an id lookup that ignores actorType then picks
        # them over the account, whatever order a dict would keep.
        room = self.rooms[token]
        ordered = ([p for p in room if p["actorType"] == "users"]
                   + [p for p in room if p["actorType"] != "users"])
        return _Resp(200, {"ocs": {"data": [dict(p) for p in ordered]}})

    def moderators(self, token):
        return sorted(p["actorId"] for p in self.rooms[token]
                      if p["actorType"] == "users" and p["participantType"] in (1, 2)
                      and p["actorId"] != self.owner)

    def members(self, token):
        return sorted(p["actorId"] for p in self.rooms[token])


class TestModeratorAccounts(TransactionCase):
    """The parameter syntax, shared with bf_appointment.nc_talk_moderators."""

    def test_plain_entry_applies_to_every_organizer(self):
        self.assertEqual(moderator_accounts("Alex", "anyone@example.com"), ["Alex"])
        self.assertEqual(moderator_accounts("Alex", ""), ["Alex"])

    def test_paired_entry_applies_only_to_its_organizer(self):
        raw = "host@example.com=Host, other@example.com=Other"
        self.assertEqual(moderator_accounts(raw, "host@example.com"), ["Host"])
        self.assertEqual(moderator_accounts(raw, "other@example.com"), ["Other"])
        self.assertEqual(moderator_accounts(raw, "nobody@example.com"), [])

    def test_paired_entry_never_applies_without_an_organizer(self):
        self.assertEqual(moderator_accounts("host@example.com=Host", ""), [])

    def test_login_match_ignores_case_and_padding(self):
        self.assertEqual(
            moderator_accounts("  Host@Example.com = Host ", "host@example.COM"), ["Host"])

    def test_separators_and_duplicates(self):
        raw = "A;B\nC, A ,, host@example.com=B"
        self.assertEqual(moderator_accounts(raw, "host@example.com"), ["A", "B", "C"])

    def test_a_space_inside_an_account_is_kept(self):
        self.assertEqual(moderator_accounts("Jane Doe", "x"), ["Jane Doe"])

    def test_empty_parameter(self):
        self.assertEqual(moderator_accounts("", "x"), [])
        self.assertEqual(moderator_accounts(False, "x"), [])


@tagged("post_install", "-at_install")
class TestModerationOnRoomCreation(TransactionCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.params = cls.env["ir.config_parameter"].sudo()
        cls.params.set_param("bf_calendar_nc_talk.url", "https://nc.example.com")
        cls.params.set_param("bf_calendar_nc_talk.user", "fox-bot")
        cls.params.set_param("bf_calendar_nc_talk.password", "aaaaa-bbbbb-ccccc-ddddd-eeeee")
        cls.host = new_test_user(cls.env, login="host@example.com", groups="base.group_user")
        cls.colleague = new_test_user(
            cls.env, login="colleague@example.com", groups="base.group_user")

    def _create(self, talk, user, name="Session", *args):
        with patch(_MOD + ".post", side_effect=talk.post), \
                patch(_MOD + ".get", side_effect=talk.get):
            url = self.env["calendar.event"].with_user(user).create_nc_talk_room(name, *args)
        return url.rsplit("/", 1)[1]

    def test_the_clicking_host_becomes_moderator(self):
        """The defect itself: the host is in the room, as moderator."""
        self.params.set_param(
            "bf_calendar_nc_talk.moderators",
            "host@example.com=Host, colleague@example.com=Colleague")
        talk = FakeTalk()
        token = self._create(talk, self.host)
        self.assertEqual(talk.moderators(token), ["Host"])
        self.assertNotIn("Colleague", talk.members(token),
                         "a paired entry must not seat another host's account")

    def test_plain_entry_is_seated_for_any_organizer(self):
        self.params.set_param("bf_calendar_nc_talk.moderators", "Assistant")
        talk = FakeTalk()
        self.assertEqual(talk.moderators(self._create(talk, self.colleague)), ["Assistant"])

    def test_empty_parameter_keeps_the_old_behaviour(self):
        """Databases that set nothing see no change at all."""
        self.params.set_param("bf_calendar_nc_talk.moderators", "")
        talk = FakeTalk()
        token = self._create(talk, self.host)
        self.assertEqual(talk.members(token), ["fox-bot"])
        self.assertEqual(len(talk.calls), 1, "only the room creation may be called")

    def test_the_service_account_is_not_added_to_its_own_room(self):
        self.params.set_param("bf_calendar_nc_talk.moderators", "FOX-BOT, Host")
        talk = FakeTalk()
        token = self._create(talk, self.host)
        self.assertEqual(talk.moderators(token), ["Host"])
        added = [c for c in talk.calls if c[1].endswith("/participants") and c[0] == "POST"]
        self.assertEqual([c[2]["newParticipant"] for c in added], ["Host"])

    def test_promotion_targets_the_right_attendee(self):
        """Several members: the promoted attendeeId must be the account's own."""
        self.params.set_param("bf_calendar_nc_talk.moderators", "Alpha, Bravo, Charlie")
        talk = FakeTalk()
        token = self._create(talk, self.host)
        self.assertEqual(talk.moderators(token), ["Alpha", "Bravo", "Charlie"])
        regular = [p["actorId"] for p in talk.rooms[token] if p["participantType"] == 3]
        self.assertEqual(regular, [])

    def test_a_nextcloud_failure_never_costs_the_room(self):
        self.params.set_param("bf_calendar_nc_talk.moderators", "Host")
        for step, failure in (("add", 500), ("list", 503), ("promote", 403),
                              ("add", requests.ConnectionError("down")),
                              ("promote", requests.Timeout("slow"))):
            with self.subTest(step=step, failure=failure):
                talk = FakeTalk(fail={step: failure})
                with self.assertLogs("odoo.addons.bf_calendar_nc_talk", "WARNING"):
                    token = self._create(talk, self.host)
                self.assertIn(token, talk.rooms, "the room URL must still come back")
                self.assertEqual(talk.moderators(token), [])

    def test_server_button_uses_the_events_organizer(self):
        """Not the person clicking: the event belongs to its organizer."""
        self.params.set_param(
            "bf_calendar_nc_talk.moderators",
            "host@example.com=Host, colleague@example.com=Colleague")
        event = self.env["calendar.event"].create({
            "name": "Rencontre", "user_id": self.host.id,
            "start": "2026-12-10 15:00:00", "stop": "2026-12-10 16:00:00",
        })
        talk = FakeTalk()
        with patch(_MOD + ".post", side_effect=talk.post), \
                patch(_MOD + ".get", side_effect=talk.get):
            event.with_user(self.colleague).action_set_nc_talk_videocall_location()
        token = event.videocall_location.rsplit("/", 1)[1]
        self.assertEqual(talk.moderators(token), ["Host"])

    def test_portal_user_cannot_use_the_server_button(self):
        portal = new_test_user(self.env, login="portal@example.com", groups="base.group_portal")
        event = self.env["calendar.event"].create({
            "name": "Rencontre", "start": "2026-12-10 15:00:00",
            "stop": "2026-12-10 16:00:00", "partner_ids": [(4, portal.partner_id.id)],
        })
        # Superuser mode as the portal user: record rules and ACLs no longer
        # stop the call, so only the method's own guard can.
        as_portal = event.with_env(event.env(user=portal.id, su=True))
        talk = FakeTalk()
        with patch(_MOD + ".post", side_effect=talk.post), \
                patch(_MOD + ".get", side_effect=talk.get), \
                self.assertRaises(AccessError):
            as_portal.action_set_nc_talk_videocall_location()
        self.assertEqual(talk.calls, [])

    def test_grant_returns_only_the_accounts_really_promoted(self):
        talk = FakeTalk(fail={"promote": 403})
        talk.rooms["t"] = [{"attendeeId": 1, "actorType": "users",
                            "actorId": "fox-bot", "participantType": 1}]
        with patch(_MOD + ".post", side_effect=talk.post), \
                patch(_MOD + ".get", side_effect=talk.get), \
                self.assertLogs("odoo.addons.bf_calendar_nc_talk", "WARNING"):
            self.assertEqual(grant_talk_moderation(
                "https://nc.example.com", "fox-bot", "x", "t", ["Host"]), [])

    # --- durcissements --------------------------------------------------

    def test_form_sends_the_organizer_and_it_wins_over_the_clicker(self):
        """D1: a colleague clicking on the host's event seats the host's account."""
        self.params.set_param(
            "bf_calendar_nc_talk.moderators",
            "host@example.com=Host, colleague@example.com=Colleague")
        talk = FakeTalk()
        token = self._create(talk, self.colleague, "Session", self.host.id)
        self.assertEqual(talk.moderators(token), ["Host"])

    def test_an_unusable_organizer_falls_back_to_the_clicker(self):
        self.params.set_param(
            "bf_calendar_nc_talk.moderators",
            "host@example.com=Host, colleague@example.com=Colleague, "
            "portal2@example.com=Portal, gone@example.com=Gone")
        portal = new_test_user(self.env, login="portal2@example.com", groups="base.group_portal")
        gone = new_test_user(self.env, login="gone@example.com", groups="base.group_user")
        gone.active = False
        for organizer_id in (portal.id, gone.id, 999999999, "1", True, None, False):
            with self.subTest(organizer_id=organizer_id):
                talk = FakeTalk()
                token = self._create(talk, self.colleague, "Session", organizer_id)
                self.assertEqual(talk.moderators(token), ["Colleague"])

    def test_an_unparseable_participant_list_never_costs_the_room(self):
        """D2: HTML maintenance page, or an OCS answer without `data`."""
        self.params.set_param("bf_calendar_nc_talk.moderators", "Host")
        for bad in ("html", "no-data"):
            with self.subTest(bad=bad):
                talk = FakeTalk(bad_list=bad)
                with self.assertLogs("odoo.addons.bf_calendar_nc_talk", "WARNING"):
                    token = self._create(talk, self.host)
                self.assertIn(token, talk.rooms)
                self.assertEqual(talk.moderators(token), [])

    def test_nextcloud_spells_the_account_its_own_way(self):
        """D3: the parameter says Alex, Nextcloud answers alex."""
        self.params.set_param("bf_calendar_nc_talk.moderators", "Alex")
        talk = FakeTalk(canonical={"Alex": "alex"})
        self.assertEqual(talk.moderators(self._create(talk, self.host)), ["alex"])

    def test_a_group_or_guest_with_the_same_id_is_not_promoted(self):
        """D3: only a `users` actor is the account."""
        self.params.set_param("bf_calendar_nc_talk.moderators", "Host")
        talk = FakeTalk(extra=[
            {"attendeeId": 7, "actorType": "groups", "actorId": "Host", "participantType": 3},
            {"attendeeId": 8, "actorType": "guests", "actorId": "host", "participantType": 4},
        ])
        token = self._create(talk, self.host)
        self.assertEqual(talk.moderators(token), ["Host"])
        others = {p["attendeeId"]: p["participantType"] for p in talk.rooms[token]
                  if p["actorType"] != "users"}
        self.assertEqual(others, {7: 3, 8: 4})

    def test_the_first_network_failure_ends_the_pass(self):
        """D4: a Nextcloud that hangs costs one timeout, not three per account."""
        self.params.set_param("bf_calendar_nc_talk.moderators", "Alpha, Bravo, Charlie")
        for failure in (requests.Timeout("slow"), requests.ConnectionError("down")):
            with self.subTest(failure=type(failure).__name__):
                talk = FakeTalk(fail={"add": failure})
                with self.assertLogs("odoo.addons.bf_calendar_nc_talk", "WARNING"):
                    token = self._create(talk, self.host)
                self.assertIn(token, talk.rooms)
                self.assertEqual(len(talk.calls), 2, "room creation, then one add only")

    def test_one_participant_listing_for_all_accounts(self):
        self.params.set_param("bf_calendar_nc_talk.moderators", "Alpha, Bravo, Charlie")
        talk = FakeTalk()
        self._create(talk, self.host)
        self.assertEqual(sum(1 for c in talk.calls if c[0] == "GET"), 1)

    def test_no_failure_writes_the_password_to_the_log(self):
        """D5: whatever goes wrong, the app password stays out of the log."""
        self.params.set_param("bf_calendar_nc_talk.moderators", "Host")
        secret = "aaaaa-bbbbb-ccccc-ddddd-eeeee"
        cases = [{"fail": {"add": 500}}, {"fail": {"list": 503}}, {"fail": {"promote": 403}},
                 {"fail": {"add": requests.ConnectionError("down")}},
                 {"bad_list": "html"}, {"bad_list": "no-data"}, {"silent_add": True}]
        for kwargs in cases:
            with self.subTest(**{k: str(v) for k, v in kwargs.items()}):
                with self.assertLogs("odoo.addons.bf_calendar_nc_talk", "DEBUG") as logs:
                    self._create(FakeTalk(**kwargs), self.host)
                text = "\n".join(logs.output) + "".join(
                    str(r.exc_info) for r in logs.records if r.exc_info)
                self.assertNotIn(secret, text)

    def test_added_but_missing_from_the_list_is_not_promoted(self):
        """F3: Nextcloud said 200 to the add, yet the account is not there."""
        self.params.set_param("bf_calendar_nc_talk.moderators", "Host")
        talk = FakeTalk(silent_add=True)
        with self.assertLogs("odoo.addons.bf_calendar_nc_talk", "WARNING") as logs:
            token = self._create(talk, self.host)
        self.assertEqual(talk.moderators(token), [])
        self.assertTrue(any("not found among" in line for line in logs.output))
        self.assertFalse(any(c[1].endswith("/moderators") for c in talk.calls))
