"""The provider's side: a report becomes a helpdesk ticket, and the ticket answers back.

Inherits the instant ticket's own tests, which therefore also run with the
bridge installed. Peer A is the client as the provider sees it.
"""
from odoo import fields

from odoo.addons.bf_federation_incident.tests.test_federation_incident import TestFederationIncident
from odoo.tests import tagged


@tagged("post_install", "-at_install", "federation", "federation_incident", "federation_incident_helpdesk")
class TestIncidentHelpdesk(TestFederationIncident):

    def setUp(self):
        super().setUp()
        self.team = self.env["helpdesk.ticket.team"].create({"name": "Soutien des clients gérés"})
        self.peer_a.sudo().write({"incident_team_id": self.team.id})
        self.Ticket = self.env["helpdesk.ticket"]

    def _ticket_of(self, result):
        incident = self.Incident.browse(result["incident_id"])
        mirror = self._mirror(incident)
        self.assertTrue(mirror.ticket_id, "no ticket for the report")
        return incident, mirror, mirror.ticket_id

    def _deliver_notices(self):
        self.Outbox.search([("state", "=", "pending")]).write({"next_attempt": fields.Datetime.now()})
        self._flush()

    def test_h01_report_opens_a_ticket(self):
        _incident, mirror, ticket = self._ticket_of(self._report())
        self.assertEqual(ticket.team_id, self.team)
        self.assertTrue(ticket.number and ticket.number != "/")
        self.assertTrue(ticket.name.startswith("⚡ Pair A · ValueError"))
        self.assertEqual(ticket.channel_id, self.env.ref(
            "bf_federation_incident_helpdesk.helpdesk_ticket_channel_instant"))
        self.assertEqual(ticket.partner_id.email, "jeanne@client.example")
        self.assertEqual(ticket.partner_id.parent_id, self.peer_a.partner_id,
                         "the person sits inside the client's organisation")
        self.assertIn("builtins.ValueError", ticket.description)
        self.assertIn("bf_federation_incident", ticket.description)
        self.assertNotIn("jane.doe@client.example", ticket.description)
        self.assertEqual(mirror.ticket_id.federation_incident_count, 1)

    def test_h02_same_error_from_someone_else_joins_the_ticket(self):
        _i, _m, ticket = self._ticket_of(self._report())
        other = self.env["res.users"].create({
            "name": "Paul Usager", "login": "paul.usager", "email": "paul@client.example",
            "groups_id": [(6, 0, [self.env.ref("base.group_user").id])]})
        _i2, mirror2, ticket2 = self._ticket_of(self._report(user=other))
        self.assertEqual(ticket2, ticket)
        self.assertEqual(ticket.federation_incident_count, 2)
        self.assertTrue(any("Same error again" in (b or "") for b in ticket.message_ids.mapped("body")))
        self.assertEqual(self.Ticket.search_count([("team_id", "=", self.team.id)]), 1)

    def test_h03_a_closed_ticket_is_not_reopened_by_a_new_report(self):
        _i, _m, ticket = self._ticket_of(self._report())
        closed = self.team._get_applicable_stages().filtered("closed")[:1] or \
            self.env["helpdesk.ticket.stage"].search([("closed", "=", True)], limit=1)
        ticket.write({"stage_id": closed.id})
        other = self.env["res.users"].create({
            "name": "Paul Usager", "login": "paul.usager", "email": "paul@client.example",
            "groups_id": [(6, 0, [self.env.ref("base.group_user").id])]})
        _i2, _m2, ticket2 = self._ticket_of(self._report(user=other))
        self.assertNotEqual(ticket2, ticket)

    def test_h04_ticket_number_and_stages_go_back(self):
        incident, _m, ticket = self._ticket_of(self._report())
        self.assertFalse(incident.ticket_ref, "the notice waits a minute, not a click")
        self._deliver_notices()
        self.assertEqual(incident.ticket_ref, ticket.number)
        self.assertEqual(incident.ticket_stage, ticket.stage_id.name)
        stages = self.team._get_applicable_stages() or self.env["helpdesk.ticket.stage"].search([])
        closed = stages.filtered("closed")[:1]
        ticket.write({"stage_id": closed.id})
        self._flush()
        self.assertTrue(incident.ticket_closed)
        self.assertEqual(incident.ticket_stage, closed.name)

    def test_h05_what_the_reporter_writes_lands_on_the_ticket(self):
        incident, _m, ticket = self._ticket_of(self._report())
        incident.with_user(self.person).message_post(
            body="I was merging two contacts.", message_type="comment", subtype_xmlid="mail.mt_comment")
        self._flush()
        self.assertTrue(any("merging two contacts" in (b or "") for b in ticket.message_ids.mapped("body")))

    def test_h06_a_contact_of_another_client_is_never_matched(self):
        elsewhere = self.env["res.partner"].create({"name": "Autre client", "is_company": True})
        stranger = self.env["res.partner"].create({
            "name": "Homonyme", "email": "jeanne@client.example", "parent_id": elsewhere.id})
        _i, _m, ticket = self._ticket_of(self._report())
        self.assertNotEqual(ticket.partner_id, stranger)
        self.assertEqual(ticket.partner_id.parent_id, self.peer_a.partner_id)

    def test_h07_automatic_triage_queues_it(self):
        if "triage_auto" not in self.team._fields:
            self.skipTest("no triage on this helpdesk")
        self.team.write({"triage_auto": True})
        _i, _m, ticket = self._ticket_of(self._report())
        self.assertEqual(ticket.triage_state, "queued", "automatic triage takes it like any ticket")

    def test_h08_without_a_team_the_ticket_still_opens(self):
        self.peer_a.sudo().write({"incident_team_id": False})
        _i, _m, ticket = self._ticket_of(self._report())
        self.assertFalse(ticket.team_id)

    def test_h09_the_same_person_is_found_again_despite_a_stale_company_record(self):
        """In production, the client's company record had `commercial_partner_id` empty."""
        org = self.peer_a.partner_id
        org.flush_recordset()
        self.env.cr.execute("UPDATE res_partner SET commercial_partner_id = NULL WHERE id = %s", [org.id])
        self.env.invalidate_all()
        _i, _m, first = self._ticket_of(self._report())
        _i2, _m2, second = self._ticket_of(self._report(exception_name="builtins.OtherError"))
        self.assertNotEqual(first, second, "two distinct errors")
        self.assertEqual(second.partner_id, first.partner_id, "one contact per person, not one per report")
        self.assertEqual(self.env["res.partner"].search_count(
            [("email", "=", "jeanne@client.example"), ("parent_id", "=", org.id)]), 1)

    def test_h10_the_reporter_is_matched_on_the_normalised_address_only(self):
        """The address comes from the peer: matched once normalised, and never as a pattern."""
        _i, mirror, ticket = self._ticket_of(self._report())
        jeanne = ticket.partner_id
        mirror._federation_silent().write({"reporter_email": "Jeanne <JEANNE@Client.example>"})
        self.assertEqual(mirror._incident_partner(self.peer_a), jeanne)
        mirror._federation_silent().write({"reporter_email": "%@client.example"})
        self.assertNotEqual(mirror._incident_partner(self.peer_a), jeanne, "a wildcard is not a person")

    def test_h11_a_replayed_message_is_noted_once_on_the_ticket(self):
        _i, mirror, ticket = self._ticket_of(self._report())
        link = mirror._federation_link()
        data = {"body_text": "replay-me", "subtype": "comment", "author": {"name": "X", "email": ""},
                "sender_message_ref": "999999"}
        link.sudo()._apply_message(data)
        link.sudo()._apply_message(data)
        self.assertEqual(len([b for b in ticket.message_ids.mapped("body") if "replay-me" in (b or "")]), 1)
