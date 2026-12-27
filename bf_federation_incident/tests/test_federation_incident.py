"""The instant ticket, on a database that federates with itself.

Same setup as the federation base: peer A invites, peer B accepts. Here B is
the IT provider as seen from the managed side: a report shared with B travels
through the real signed HTTP door and lands at A as a mirror.
"""
import json
from datetime import timedelta

from odoo import fields
from odoo.exceptions import AccessError, ValidationError
from odoo.tests import tagged

from odoo.addons.bf_federation.tests.test_federation import TestFederation

from ..models import federation_incident as fi

STACK = """Traceback (most recent call last):
  File "/usr/lib/python3/dist-packages/odoo/http.py", line 2375, in __call__
    response = request._serve_db()
  File "/mnt/dev/bf_federation/models/federation_peer.py", line 42, in write
    raise ValueError("boom")
  File "/mnt/dev/bf_federation_incident/models/federation_peer.py", line 7, in write
    res = super().write(vals)
ValueError: Key (email)=(jane.doe@client.example) already exists, call 514-555-0199, H2X 1Y4
"""


@tagged("post_install", "-at_install", "federation", "federation_incident")
class TestFederationIncident(TestFederation):

    def setUp(self):
        super().setUp()
        self.peer_b.sudo().write({"incident_provider": True})
        self.person = self.env["res.users"].create({
            "name": "Jeanne Usagère", "login": "jeanne.usagere", "password": "jeanne.usagere",
            "email": "jeanne@client.example",
            "groups_id": [(6, 0, [self.env.ref("base.group_user").id])],
        })
        self.Incident = self.env["federation.incident"]

    def _payload(self, **kw):
        vals = {
            "kind": "server", "title": "Odoo Server Error", "exception_name": "builtins.ValueError",
            "message": "Key (email)=(jane.doe@client.example) already exists, call 514-555-0199",
            "traceback": STACK, "model": "res.partner", "page": "/odoo/contacts/42",
            "user_agent": "Mozilla/5.0 (X11; Linux x86_64)",
        }
        vals.update(kw)
        return vals

    def _report(self, user=None, deliver_now=True, **kw):
        result = self.Incident.with_user(user or self.person)._report_from_client(
            self._payload(**kw), deliver_now=deliver_now)
        self.env.invalidate_all()
        return result

    def _flush(self):
        """Time passes: a provider's delayed notice (the helpdesk bridge's) is due too.

        Two passes: the notice is born while the first one delivers the share.
        """
        self.Outbox.search([("state", "=", "pending")]).write({"next_attempt": fields.Datetime.now()})
        sent = self.Outbox._cron_send()
        self.env.invalidate_all()
        self.Outbox.search([("state", "=", "pending")]).write({"next_attempt": fields.Datetime.now()})
        return sent + super()._flush()

    def _session(self):
        """What the web client receives at load, through the real route."""
        self.authenticate("jeanne.usagere", "jeanne.usagere")
        resp = self.url_open("/web/session/get_session_info", data=json.dumps({
            "jsonrpc": "2.0", "method": "call", "params": {}}), headers={"Content-Type": "application/json"})
        return resp.json()["result"]

    def _mirror(self, incident):
        link = self.env["federation.link"].with_context(active_test=False).search(
            [("peer_id", "=", self.peer_a.id), ("remote_ref", "=", str(incident.id)),
             ("res_model", "=", "federation.incident")], limit=1)
        self.assertTrue(link, "no mirror for report %s" % incident.id)
        return link._record()

    # --- Redaction and shape ---------------------------------------------------------
    def test_i01_redaction(self):
        text = fi.redact("Key (email)=(a.b@c.ca) exists; call +1 (514) 555-0199, SIN 123 456 789, "
                         "H2X 1Y4, on 2026-09-29, line 2375, v18.0.4.10.0")
        self.assertNotIn("a.b@c.ca", text)
        self.assertIn(")=([value])", text)
        self.assertNotIn("555-0199", text)
        self.assertNotIn("123 456 789", text)
        self.assertNotIn("H2X 1Y4", text)
        self.assertIn("2026-09-29", text, "a date keeps its eight digits")
        self.assertIn("line 2375", text)
        self.assertIn("18.0.4.10.0", text, "a version is not a number to hide")
        self.assertEqual(fi.redact("write to x@y.org"), "write to [email]")

    def test_i02_cap_keeps_both_ends(self):
        text = "A" * 100 + "B" * 100
        capped = fi.cap(text, 50)
        self.assertTrue(capped.startswith("A" * 30))
        self.assertTrue(capped.endswith("B" * 20))
        self.assertIn("[…]", capped)
        self.assertEqual(fi.cap("short", 50), "short")

    def test_i03_fingerprint_ignores_line_numbers_and_values(self):
        fp = self.Incident._fingerprint_of
        a = fp("builtins.ValueError", "Record 12 'Jane' failed", STACK)
        b = fp("builtins.ValueError", "Record 98 'Paul' failed", STACK.replace("line 42", "line 57"))
        c = fp("builtins.KeyError", "Record 12 'Jane' failed", STACK)
        self.assertEqual(a, b, "same error on another record or after a version bump")
        self.assertNotEqual(a, c)

    # --- The designation --------------------------------------------------------------
    def test_i04_the_kind_is_announced(self):
        self.assertTrue(self.peer_a.action_ping())
        self.peer_a.invalidate_recordset()
        kinds = (self.peer_a.accepted_kinds or "").split(",")
        self.assertIn("incident.share", kinds)
        self.assertIn("incident.ticket", kinds)
        self.assertTrue(self.peer_b.incident_ready)

    def test_i05_one_provider_per_company(self):
        with self.assertRaises(ValidationError):
            self.peer_a.sudo().write({"incident_provider": True})

    def test_i06_listed_inbound_policy_keeps_ticket_progress(self):
        model = self.env["ir.model"]._get("federation.incident")
        self.peer_b.sudo().write({"inbound_policy": "listed", "inbound_model_ids": [(6, 0, [])]})
        self.assertIn(model, self.peer_b.inbound_model_ids,
                      "a provider must be able to tell where its ticket stands")

    def test_i07_session_names_the_provider_only_when_designated(self):
        info = self._session()
        self.assertEqual(info.get("bf_federation_incident"), {"provider": "Pair B", "scope": "crash"})
        self.peer_b.sudo().write({"incident_provider": False})
        info = self._session()
        self.assertNotIn("bf_federation_incident", info, "unmanaged: Odoo's dialog stays as it is")

    def test_i08_a_provider_that_cannot_receive_hides_the_button(self):
        self.peer_b.sudo().write({"accepted_kinds": "ping,task.share"})
        info = self._session()
        self.assertNotIn("bf_federation_incident", info)
        self.assertEqual(self._report(), {"ok": False, "reason": "no_provider"})

    # --- The report --------------------------------------------------------------------
    def test_i10_report_reaches_the_provider_on_the_spot(self):
        result = self._report()
        self.assertTrue(result["ok"], result)
        self.assertEqual(result["state"], "received", "delivered within the click")
        self.assertEqual(result["provider"], "Pair B")
        incident = self.Incident.browse(result["incident_id"])
        self.assertEqual(incident.direction, "sent")
        self.assertEqual(incident.reporter_id, self.person)
        self.assertEqual(incident.delivery_state, "received")
        self.assertNotIn("jane.doe@client.example", incident.message)
        self.assertNotIn("514-555-0199", incident.message)
        self.assertNotIn("jane.doe@client.example", incident.traceback)
        self.assertNotIn("H2X 1Y4", incident.traceback)
        self.assertIn("bf_federation ", incident.modules)
        self.assertIn("bf_federation_incident ", incident.modules)
        self.assertEqual(incident.name.split(":")[0], "ValueError")
        self.assertFalse(self.Outbox.search([("state", "=", "pending"), ("kind", "=", "incident.share")]))
        mirror = self._mirror(incident)
        self.assertEqual(mirror.direction, "received")
        self.assertEqual(mirror.federation_peer_id, self.peer_a)
        self.assertEqual(mirror.reporter_name, "Jeanne Usagère")
        self.assertEqual(mirror.reporter_email, "jeanne@client.example")
        self.assertEqual(mirror.fingerprint, incident.fingerprint)
        self.assertEqual(mirror.page, "/odoo/contacts/42")
        self.assertEqual(mirror.traceback, incident.traceback)
        self.assertNotIn("jane.doe@client.example", mirror.message)

    def test_i11_same_error_again_is_the_same_ticket(self):
        first = self._report()
        again = self._report(message="Key (email)=(other@client.example) already exists, call 514-555-0100")
        self.assertEqual(again["incident_id"], first["incident_id"])
        self.assertTrue(again["repeated"])
        self.assertEqual(self.Incident.search_count([("direction", "=", "sent")]), 1)
        # Past the delay, it is a new report.
        self.env.flush_all()
        self.env.cr.execute("UPDATE federation_incident SET create_date = create_date - interval '11 minutes'")
        self.env.invalidate_all()
        later = self._report()
        self.assertNotEqual(later["incident_id"], first["incident_id"])

    def test_i12_rate_limit(self):
        for n in range(fi.RATE_PER_HOUR):
            self.assertTrue(self._report(deliver_now=False, exception_name=f"builtins.E{n}")["ok"])
        self.assertEqual(self._report(deliver_now=False, exception_name="builtins.Last"),
                         {"ok": False, "reason": "rate", "provider": "Pair B"})

    def test_i13_warnings_only_when_opened(self):
        self.assertEqual(self._report(kind="warning")["reason"], "scope")
        self.peer_b.sudo().write({"incident_scope": "all"})
        self.assertTrue(self._report(kind="warning")["ok"])

    def test_i14_portal_user_cannot_report(self):
        portal = self.env["res.users"].create({
            "name": "Portail", "login": "portail.incident", "email": "portail@client.example",
            "groups_id": [(6, 0, [self.env.ref("base.group_portal").id])]})
        self.assertEqual(self._report(user=portal), {"ok": False, "reason": "not_allowed"})

    def test_i15_provider_down_waits_in_the_outbox(self):
        url = self.peer_b.base_url
        self.peer_b.sudo().write({"base_url": "http://127.0.0.1:9"})
        result = self._report()
        self.assertEqual(result["state"], "pending", "the person is told it will leave")
        incident = self.Incident.browse(result["incident_id"])
        self.peer_b.sudo().write({"base_url": url})
        self.Outbox.search([("state", "=", "pending")]).write({"next_attempt": fields.Datetime.now()})
        self._flush()
        self.assertEqual(incident.delivery_state, "received")
        self._mirror(incident)

    def test_i16_http_route(self):
        self.authenticate("jeanne.usagere", "jeanne.usagere")
        resp = self.url_open("/bf_federation_incident/report", data=json.dumps({
            "jsonrpc": "2.0", "method": "call", "params": self._payload()}),
            headers={"Content-Type": "application/json"})
        result = resp.json()["result"]
        self.assertTrue(result["ok"], result)
        self.assertEqual(result["state"], "pending", "under the test server the outbox delivers")
        self._flush()
        incident = self.Incident.browse(result["incident_id"])
        self.assertEqual(incident.delivery_state, "received")

    # --- What comes back -----------------------------------------------------------------
    def test_i20_ticket_progress_reaches_the_reporter(self):
        incident = self.Incident.browse(self._report()["incident_id"])
        mirror = self._mirror(incident)
        link = mirror._federation_link()
        self.peer_a._enqueue("incident.ticket", {"number": "HD-0042", "stage": "New", "closed": False}, link)
        self._flush()
        self.assertEqual((incident.ticket_ref, incident.ticket_stage, incident.ticket_closed),
                         ("HD-0042", "New", False))
        notes = incident.message_ids.mapped("body")
        self.assertTrue(any("HD-0042" in (b or "") for b in notes))
        inbox = self.env["mail.notification"].search([
            ("res_partner_id", "=", self.person.partner_id.id), ("notification_type", "=", "inbox"),
            ("mail_message_id.model", "=", "federation.incident")])
        self.assertTrue(inbox, "the reporter hears about it in their inbox")
        self.peer_a._enqueue("incident.ticket", {"number": "HD-0042", "stage": "Done", "closed": True}, link)
        self._flush()
        self.assertTrue(incident.ticket_closed)
        self.assertTrue(any("is closed" in (b or "") for b in incident.message_ids.mapped("body")))

    def test_i21_reporter_writes_and_provider_reads(self):
        incident = self.Incident.browse(self._report()["incident_id"])
        incident.with_user(self.person).message_post(
            body="I was saving a contact.", message_type="comment", subtype_xmlid="mail.mt_comment")
        self._flush()
        mirror = self._mirror(incident)
        self.assertTrue(any("saving a contact" in (b or "") for b in mirror.message_ids.mapped("body")))

    def test_i22_others_do_not_read_my_report(self):
        incident = self.Incident.browse(self._report()["incident_id"])
        colleague = self.env["res.users"].create({
            "name": "Collègue", "login": "collegue.incident", "email": "collegue@client.example",
            "groups_id": [(6, 0, [self.env.ref("base.group_user").id])]})
        self.assertFalse(self.Incident.with_user(colleague).search([("id", "=", incident.id)]))
        self.assertTrue(self.Incident.with_user(self.person).search([("id", "=", incident.id)]))
        self.assertTrue(self.Incident.with_user(self.receveur).search([("id", "=", incident.id)]),
                        "a project manager reads them all")

    def test_i23_a_forged_share_is_bounded(self):
        """What the peer sends is cleaned and capped, whatever it claims."""
        card = {"name": "x" * 5000, "kind": "nonsense", "message": "\x00" + "m" * 50000,
                "traceback": 12, "reporter": "not a dict", "occurred_at": "2099-01-01 00:00:00",
                "fingerprint": "f" * 500}
        vals = self.Incident._federation_mirror_vals(self.peer_a, card)
        self.assertLessEqual(len(vals["name"]), fi.MAX_TITLE)
        self.assertEqual(vals["kind"], "server")
        self.assertNotIn("\x00", vals["message"])
        self.assertLessEqual(len(vals["message"]), fi.MAX_MESSAGE + 10)
        self.assertEqual(vals["traceback"], "")
        self.assertEqual(vals["reporter_name"], "")
        self.assertLess(vals["occurred_at"], fields.Datetime.now() + timedelta(minutes=1),
                        "a peer does not date its report in the future")
        self.assertLessEqual(len(vals["fingerprint"]), 40)

    # --- Each side writes only what is its own --------------------------------------
    def test_i24_the_provider_cannot_rewrite_the_report(self):
        """A card only refreshes a mirror received from the client, never the report sent from here."""
        incident = self.Incident.browse(self._report()["incident_id"])
        link = incident._federation_link()
        self.assertEqual(link.origin, "local")
        before = (incident.name, incident.message, incident.reporter_email, incident.fingerprint)
        card = dict(incident._federation_card(), name="Rewritten by the provider", message="rewritten",
                    reporter={"name": "Mallory", "email": "mallory@evil.example"}, fingerprint="0000")
        self.assertFalse(incident._federation_apply_card(link, card))
        self.env.invalidate_all()
        self.assertEqual((incident.name, incident.message, incident.reporter_email, incident.fingerprint), before)

    def test_i25_the_client_cannot_write_the_providers_ticket(self):
        """The ticket's number and stage come from the provider, on the client's report only."""
        incident = self.Incident.browse(self._report()["incident_id"])
        mirror = self._mirror(incident)
        link = incident._federation_link()
        link.peer_id._enqueue("incident.ticket", {"number": "FAKE-1", "stage": "Forged", "closed": True}, link)
        self._flush()
        self.env.invalidate_all()
        self.assertEqual((mirror.ticket_ref or "", mirror.ticket_closed), ("", False))

    def test_i26_the_page_travels_without_its_query_or_anchor(self):
        incident = self.Incident.browse(
            self._report(page="/odoo/contacts/42?token=secret-123#name=Jane")["incident_id"])
        self.assertEqual(incident.page, "/odoo/contacts/42")
        self.assertNotIn("secret-123", self._mirror(incident).page or "")

    def test_i27_the_mirror_does_not_point_at_the_clients_page_here(self):
        incident = self.Incident.browse(self._report()["incident_id"])
        self.assertTrue(incident._federation_card()["url"])
        self.assertFalse(self._mirror(incident)._federation_card()["url"],
                         "the provider's address followed by the client's path leads nowhere")

    def test_i28_a_project_manager_does_not_forge_a_report(self):
        """Reports are born from the dialog (in sudo) or from the peer, never by hand."""
        with self.assertRaises(AccessError):
            self.Incident.with_user(self.receveur).create({
                "name": "Forged", "kind": "server", "reporter_id": self.person.id})

    def test_i29_the_report_goes_to_the_provider_of_the_company_at_work(self):
        """Working in a company that designated no provider, the report goes nowhere,
        even when another company of the same person has one."""
        c1 = self.env.company
        c2 = self.env["res.company"].create({"name": "Second company"})
        self.peer_b.sudo().write({"company_id": c2.id})
        self.person.sudo().write({"company_ids": [(6, 0, [c1.id, c2.id])], "company_id": c1.id})
        result = self.Incident.with_user(self.person)._report_from_client(self._payload(), deliver_now=False)
        self.assertEqual(result, {"ok": False, "reason": "no_provider"})
