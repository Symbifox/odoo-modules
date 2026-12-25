"""Landing page of a meeting."""

from datetime import timedelta
from unittest.mock import patch

from odoo import fields
from odoo.tests import HttpCase, TransactionCase, tagged

from ..models.calendar_event import PARAM_ENABLED, ROUTE

ROOM = "https://nextcloud.example.com/call/abcd1234"


def _event(env, **vals):
    start = fields.Datetime.now() + timedelta(days=3)
    base = {
        "name": "Rencontre essai",
        "start": start,
        "stop": start + timedelta(hours=1),
        "videocall_location": ROOM,
    }
    base.update(vals)
    return env["calendar.event"].with_context(
        no_mail_to_attendees=True, mail_notrack=True).create(base)


def _unfold(ics):
    text = ics.decode() if isinstance(ics, bytes) else ics
    return text.replace("\r\n ", "").replace("\n ", "")


@tagged("post_install", "-at_install")
class TestLandingModel(TransactionCase):

    def setUp(self):
        super().setUp()
        self.env["ir.config_parameter"].sudo().set_param(PARAM_ENABLED, "True")

    def test_each_event_gets_its_own_token(self):
        a, b = _event(self.env), _event(self.env)
        copie = a.copy()
        tokens = {a.bf_landing_token, b.bf_landing_token, copie.bf_landing_token}
        self.assertEqual(len(tokens), 3)
        self.assertTrue(all(tokens))

    def test_token_passed_in_vals_is_not_kept(self):
        event = _event(self.env, bf_landing_token="x" * 43)
        self.assertNotEqual(event.bf_landing_token, "x" * 43)

    def test_no_token_shared_in_the_database(self):
        """The install must not have written one default into every old row."""
        self.env.cr.execute(
            "SELECT bf_landing_token FROM calendar_event "
            "WHERE bf_landing_token IS NOT NULL "
            "GROUP BY 1 HAVING count(*) > 1")
        self.assertEqual(self.env.cr.fetchall(), [])

    def test_url_needs_a_room_and_the_switch(self):
        sans_salle = _event(self.env, videocall_location=False)
        self.assertFalse(sans_salle._bf_landing_url())

        event = _event(self.env)
        url = event._bf_landing_url()
        self.assertTrue(url.endswith(ROUTE + event.bf_landing_token), url)

        self.env["ir.config_parameter"].sudo().set_param(PARAM_ENABLED, False)
        self.assertFalse(event._bf_landing_url())

    def test_url_never_carries_core_access_token(self):
        """Core's access_token opens /calendar/join_videocall (a Discuss room)."""
        event = _event(self.env)
        event.access_token = "core0000token1111"
        self.assertNotIn("core0000token1111", event._bf_landing_url())

    def test_old_event_gets_a_token_without_a_write(self):
        event = _event(self.env)
        # Pending recomputations of the create would otherwise be flushed after
        # the staging below, and stamp write_date themselves.
        self.env.flush_all()
        self.env.cr.execute(
            "UPDATE calendar_event SET bf_landing_token = NULL, write_date = %s "
            "WHERE id = %s",
            ("2020-01-01 00:00:00", event.id))
        event.invalidate_recordset()
        url = event._bf_landing_url()
        self.env.flush_all()
        event.invalidate_recordset()
        self.assertTrue(event.bf_landing_token)
        self.assertIn(event.bf_landing_token, url)
        self.assertEqual(
            fields.Datetime.to_string(event.write_date), "2020-01-01 00:00:00")

    def test_invitation_sent_during_create_keeps_its_token(self):
        """Core sends the invitation INSIDE create(), at its very end
        (`attendee_ids._send_invitation_emails()`); its .ics draws the link
        there. That link must still open the page once create() returns."""
        Attendee = type(self.env["calendar.attendee"])
        links = []

        def invitation(attendees):
            for event in attendees.event_id:
                links.append(event._bf_landing_url())

        guest = self.env["res.partner"].create(
            {"name": "Invitée création", "email": "creation@essai.test"})
        with patch.object(Attendee, "_send_invitation_emails", invitation):
            start = fields.Datetime.now() + timedelta(days=3)
            event = self.env["calendar.event"].create({
                "name": "Création avec invitation",
                "start": start, "stop": start + timedelta(hours=1),
                "videocall_location": ROOM,
                "partner_ids": [(6, 0, [guest.id])],
            })
        self.assertEqual(len(links), 1, "the invitation was not sent in create()")
        self.assertTrue(links[0].endswith(ROUTE + event.sudo().bf_landing_token))

    def _weekly(self, count=5):
        start = fields.Datetime.now().replace(hour=15, minute=0, second=0,
                                              microsecond=0)
        start += timedelta(days=(7 - start.weekday()) % 7 + 7)  # a Monday
        event = _event(self.env, start=start, stop=start + timedelta(hours=1),
                       recurrency=True, rrule_type="weekly", interval=1,
                       count=count, mon=True)
        occ = event.recurrence_id.calendar_event_ids.sorted("start")
        self.assertEqual(len(occ), count)
        return occ, [o.sudo().bf_landing_token for o in occ], occ.mapped("start")

    def _opened(self, token):
        return self.env["calendar.event"]._bf_landing_from_token(token)

    def _series(self):
        event = _event(self.env, recurrency=True, rrule_type="daily",
                       count=4, interval=1)
        occ = event.recurrence_id.calendar_event_ids.sorted("start")
        self.assertEqual(len(occ), 4)
        return occ, [o.bf_landing_token for o in occ]

    def _assert_links_open_live_meetings(self, tokens):
        for token in tokens:
            found = self._opened(token)
            self.assertTrue(found, token)
            self.assertTrue(found.active, "an old link leads to an archived occurrence")

    def test_series_new_hour_after_a_deleted_occurrence(self):
        occ, tokens, starts = self._weekly()
        occ[1].with_context(active_test=False).action_mass_archive("self_only")
        occ[2].write({"recurrence_update": "all_events",
                      "start": occ[2].start + timedelta(hours=1),
                      "stop": occ[2].stop + timedelta(hours=1)})
        for i in (0, 2, 3, 4):
            found = self._opened(tokens[i])
            self.assertTrue(found.active, i)
            self.assertEqual(found.start.date(), starts[i].date(),
                             f"link {i} opens another day's meeting")

    def test_series_every_other_week_cancels_the_removed_ones(self):
        occ, tokens, _starts = self._weekly()
        occ[0].write({"recurrence_update": "all_events", "interval": 2})
        live = [self._opened(t).active for t in tokens]
        self.assertEqual(live[:3], [True, False, True], live)

    def test_series_new_weekday_keeps_links(self):
        occ, tokens, starts = self._weekly()
        occ[0].write({"recurrence_update": "all_events",
                      "mon": False, "wed": True})
        for i, token in enumerate(tokens):
            found = self._opened(token)
            self.assertTrue(found.active, f"link {i} says cancelled")
            self.assertEqual((found.start - starts[i]).days, 2)

    def test_moved_series_keeps_its_agenda_on_the_page(self):
        occ, tokens, _starts = self._weekly()
        project = self.env["project.project"].create({"name": "Projet série"})
        agenda = self.env["meeting.agenda"].with_context(skip_auto_refine=True).create({
            "name": "OdJ série", "project_id": project.id, "date": occ[1].start,
            "calendar_event_id": occ[1].id, "objectives": "OBJ-SERIE"})
        agenda.action_mark_sent_manually()
        occ[0].write({"recurrence_update": "all_events",
                      "start": occ[0].start + timedelta(hours=1),
                      "stop": occ[0].stop + timedelta(hours=1)})
        event = self._opened(tokens[1])
        self.assertTrue(event.active)
        self.assertIn(agenda.calendar_event_id, event._bf_landing_lineage())

    def test_series_moved_all_events_keeps_links(self):
        occ, tokens = self._series()
        occ[1].write({"recurrence_update": "all_events",
                      "start": occ[1].start + timedelta(hours=2),
                      "stop": occ[1].stop + timedelta(hours=2)})
        self._assert_links_open_live_meetings(tokens)

    def test_series_moved_future_events_keeps_links(self):
        occ, tokens = self._series()
        occ[2].write({"recurrence_update": "future_events",
                      "start": occ[2].start + timedelta(hours=2),
                      "stop": occ[2].stop + timedelta(hours=2)})
        self._assert_links_open_live_meetings(tokens)

    def test_what_odoo_keeps_gives_the_room(self):
        """Stored .ics, poke link and invitation body: the room, not the page
        (the page goes only into the email that leaves, see test_outgoing)."""
        event = _event(self.env)
        self.assertTrue(event._bf_landing_url())
        ics = _unfold(event._get_ics_file()[event.id])
        self.assertIn(ROOM, ics)
        self.assertNotIn(ROUTE, ics)
        self.assertEqual(event._bf_poke_join_url(), ROOM)
        template = self.env.ref("bf_calendar_invite.mail_template_calendar_invite")
        body = str(template._render_field("body_html", event.ids)[event.id])
        self.assertIn(ROOM, body)
        self.assertNotIn(ROUTE, body)


@tagged("post_install", "-at_install")
class TestLandingPage(HttpCase):

    def setUp(self):
        super().setUp()
        self.env["ir.config_parameter"].sudo().set_param(PARAM_ENABLED, "True")
        self.event = _event(self.env)
        self.project = self.env["project.project"].create(
            {"name": "Projet essai"})
        self.client_co = self.env["res.partner"].create(
            {"name": "Client inc.", "is_company": True})
        self.guest = self.env["res.partner"].create(
            {"name": "Invitée", "email": "invitee@essai.test",
             "parent_id": self.client_co.id})

    def _get(self, token=None):
        return self.url_open(ROUTE + (token or self.event.bf_landing_token))

    def test_unknown_or_malformed_token_is_404(self):
        self.assertEqual(self._get("A" * 43).status_code, 404)
        self.assertEqual(self._get("court").status_code, 404)

    def test_switched_off_is_404(self):
        self.env["ir.config_parameter"].sudo().set_param(PARAM_ENABLED, False)
        self.assertEqual(self._get().status_code, 404)

    def test_page_offers_the_room(self):
        res = self._get()
        self.assertEqual(res.status_code, 200)
        self.assertIn(ROOM, res.text)
        self.assertIn("Rencontre essai", res.text)
        self.assertIn("noindex", res.headers.get("X-Robots-Tag", ""))
        self.assertEqual(res.headers.get("Cache-Control"), "no-store")

    def test_a_room_that_is_a_meeting_page_offers_nothing_to_join(self):
        """A room that is the page itself: Join led back to the page."""
        own = "https://www.example.com" + ROUTE + self.event.bf_landing_token
        self.event.write({"videocall_location": own})
        text = self._get().text
        self.assertNotIn(f'href="{own}"', text)
        self.assertNotIn("bf-join", text.split("</style>")[-1])

    def test_cancelled_meeting_offers_nothing_to_join(self):
        self.env.cr.execute(
            "UPDATE calendar_event SET bf_event_status = 'cancelled' WHERE id = %s",
            (self.event.id,))
        self.event.invalidate_recordset()
        res = self._get()
        self.assertEqual(res.status_code, 200)
        self.assertNotIn(ROOM, res.text)

    def _agenda(self):
        return self.env["meeting.agenda"].with_context(skip_auto_refine=True).create({
            "name": "OdJ essai",
            "project_id": self.project.id,
            "date": self.event.start,
            "calendar_event_id": self.event.id,
            "objectives": "OBJECTIF-ESSAI",
        })

    def test_agenda_needs_a_proven_sending(self):
        agenda = self._agenda()
        # Composer opened, nothing sent: `sent_date` proves nothing.
        agenda.write({"sent_date": fields.Datetime.now()})
        self.assertNotIn("OBJECTIF-ESSAI", self._get().text)
        # A stamp left by an internal note with an @mention (before bf_meeting
        # 18.0.3.78.1): the stamp is there, the proof is not.
        agenda.write({"email_sent_date": fields.Datetime.now()})
        agenda.message_post(body="@Bruno relis", message_type="comment",
                            subtype_xmlid="mail.mt_note",
                            partner_ids=[self.guest.id])
        self.assertNotIn("OBJECTIF-ESSAI", self._get().text)
        # The real thing: a public message with a recipient.
        agenda.message_post(body="Voici l'ordre du jour", message_type="comment",
                            subtype_xmlid="mail.mt_comment",
                            partner_ids=[self.guest.id])
        self.assertIn("OBJECTIF-ESSAI", self._get().text)

    def test_agenda_sent_directly_counts(self):
        """The « Send » button: template.send_mail, no partner_ids on the message."""
        agenda = self._agenda()
        # The trace a direct send leaves:
        # an `email_outgoing` message without partner_ids, and its kept
        # mail.mail. Staged rather than sent: the real send attaches the agenda
        # PDF, and a test database may have no attachment storage.
        self.env["mail.mail"].create({
            "model": "meeting.agenda",
            "res_id": agenda.id,
            "message_type": "email_outgoing",
            "subject": "Ordre du jour",
            "body_html": "<p>Ordre du jour</p>",
            "recipient_ids": [(6, 0, [self.guest.id])],
            "state": "sent",
        })
        agenda.write({"email_sent_date": fields.Datetime.now()})
        self.assertIn("OBJECTIF-ESSAI", self._get().text)

    def test_agenda_follower_notice_is_not_a_sending(self):
        """A public message with no recipient, whose follower notice sits in
        the mail queue: it has a mail.mail, and still proves nothing."""
        agenda = self._agenda()
        agenda.write({"email_sent_date": fields.Datetime.now()})
        message = agenda.message_post(body="Mise à jour", message_type="comment",
                                      subtype_xmlid="mail.mt_comment")
        self.env["mail.mail"].create({
            "mail_message_id": message.id,
            "recipient_ids": [(6, 0, [self.guest.id])],
            "state": "outgoing",
        })
        self.assertNotIn("OBJECTIF-ESSAI", self._get().text)

    def test_agenda_declared_sent_by_hand_counts(self):
        agenda = self._agenda()
        agenda.action_mark_sent_manually()
        self.assertIn("OBJECTIF-ESSAI", self._get().text)

    def test_agenda_changed_since_sent_is_not_shown(self):
        agenda = self._agenda()
        agenda.action_mark_sent_manually()
        agenda.write({"objectives": "OBJECTIF-RETOUCHE-INTERNE"})
        self.assertTrue(agenda.has_changes_since_sent)
        text = self._get().text
        self.assertNotIn("OBJECTIF-RETOUCHE-INTERNE", text)
        self.assertNotIn("OBJECTIF-ESSAI", text)
        self.assertRegex(text, "depuis son envoi|changed since it was sent")

    def _settle(self):
        """End of « the transaction that created it »: Odoo does not track a
        change made in the same transaction as the creation, and a real
        agenda is always confirmed later than it is created."""
        self.env.flush_all()
        self.env.cr.precommit.run()

    def _confirm(self, agenda):
        self._settle()
        agenda.write({"state": "confirmed"})
        self.env.flush_all()
        self.env.cr.precommit.run()
        self.assertTrue(self.env["mail.tracking.value"].sudo().search_count([
            ("mail_message_id.model", "=", "meeting.agenda"),
            ("mail_message_id.res_id", "=", agenda.id),
            ("field_id.name", "=", "state")]), "the confirmation must be tracked")

    def test_confirmed_agenda_is_shown_without_sending(self):
        """Confirming is saying « this is the agenda »."""
        agenda = self._agenda()
        self.assertNotIn("OBJECTIF-ESSAI", self._get().text)
        self._confirm(agenda)
        text = self._get().text
        self.assertIn("OBJECTIF-ESSAI", text)
        # Shown, but its PDF still needs a proven, unchanged sending.
        self.assertNotIn("ordre-du-jour.pdf", text)
        token = self.event.bf_landing_token
        self.assertEqual(
            self.url_open(f"{ROUTE}{token}/ordre-du-jour.pdf").status_code, 404)

    def test_confirmed_agenda_changed_since_sent_shows_its_current_text(self):
        agenda = self._agenda()
        agenda.action_mark_sent_manually()
        agenda.write({"objectives": "OBJECTIF-RETOUCHE"})
        self.assertTrue(agenda.has_changes_since_sent)
        self.assertRegex(self._get().text, "depuis son envoi|changed since it was sent")
        self._confirm(agenda)
        text = self._get().text
        self.assertIn("OBJECTIF-RETOUCHE", text)
        self.assertNotRegex(text, "depuis son envoi|changed since it was sent")
        self.assertNotIn("ordre-du-jour.pdf", text)

    def test_confirmed_agenda_stays_behind_the_code_of_a_sensitive_meeting(self):
        agenda = self._agenda()
        self._confirm(agenda)
        self.event.sudo().write({"bf_sensitive": True})
        self.assertNotIn("OBJECTIF-ESSAI", self._get().text)

    def test_agenda_done_without_confirmation_is_not_shown(self):
        """A draft becomes « done » when its report is created: not a confirmation."""
        agenda = self._agenda()
        self._settle()
        agenda.write({"state": "done"})
        self.env.flush_all()
        self.env.cr.precommit.run()
        self.assertNotIn("OBJECTIF-ESSAI", self._get().text)

    def test_sent_agenda_edited_then_done_shows_its_current_text(self):
        """Once the meeting is held, the agenda shows as it is now. A sent
        agenda edited, then « done » by its report, no longer shows the
        notice in place of the agenda."""
        agenda = self._agenda()
        agenda.action_mark_sent_manually()
        agenda.write({"objectives": "OBJECTIF-RETOUCHE"})
        self._settle()
        agenda.write({"state": "done"})
        self._settle()
        self.assertTrue(agenda.has_changes_since_sent)
        text = self._get().text
        self.assertIn("OBJECTIF-RETOUCHE", text)
        self.assertNotRegex(text, "depuis son envoi|changed since it was sent")
        # Its PDF still follows the proven, unchanged sending.
        self.assertNotIn("ordre-du-jour.pdf", text)

    def test_sent_agenda_edited_shows_under_its_sent_report(self):
        """A draft agenda (never confirmed nor « done ») of a meeting whose
        report is on the page: shown as it is now, under the report."""
        agenda = self._agenda()
        agenda.action_mark_sent_manually()
        agenda.write({"objectives": "OBJECTIF-APRES-CR"})
        self.assertRegex(self._get().text, "depuis son envoi|changed since it was sent")
        record = self._record("RESUME-AVANT-ODJ")
        record.write({"report_state": "sent", "report_sent_date": fields.Datetime.now()})
        text = self._get().text
        self.assertIn("OBJECTIF-APRES-CR", text)
        self.assertNotRegex(text, "depuis son envoi|changed since it was sent")
        self.assertLess(text.index('id="compte-rendu"'), text.index('id="ordre-du-jour"'))

    def test_agenda_leads_before_the_meeting(self):
        agenda = self._agenda()
        agenda.action_mark_sent_manually()
        text = self._get().text
        self.assertIn('id="ordre-du-jour"', text)
        self.assertNotIn('id="compte-rendu"', text)
        self.assertNotRegex(text, "Préparé avant la rencontre|Prepared before the meeting")

    def test_loops_never_open_the_topic_form(self):
        """Every page with agenda or report topics once showed
        « Propose a topic » to an anonymous visitor: the template's loops were
        named `topic`, like the form's value."""
        agenda = self._agenda()
        agenda.write({"allow_contributions": True, "sent_date": fields.Datetime.now()})
        self.env["meeting.agenda.topic"].create({"agenda_id": agenda.id, "name": "SUJET-ODJ"})
        agenda.action_mark_sent_manually()
        self.assertTrue(agenda.contributions_open)
        text = self._get().text
        self.assertIn("SUJET-ODJ", text)
        self.assertNotIn('id="sujet"', text)
        record = self._record("RESUME-BOUCLE")
        record.write({"report_state": "sent", "report_sent_date": fields.Datetime.now(),
                      "structured_notes_json": '{"topics": [{"title": "SUJET-CR", "points": ["p"]}]}'})
        text = self._get().text
        self.assertIn("SUJET-CR", text)
        self.assertNotIn('id="sujet"', text)

    def test_newer_sent_agenda_wins_over_an_older_confirmed_one(self):
        old = self._agenda()
        self._confirm(old)
        new = self._agenda()
        new.write({"objectives": "OBJECTIF-NOUVEAU",
                   "date": old.date + timedelta(minutes=5)})
        new.action_mark_sent_manually()
        text = self._get().text
        self.assertIn("OBJECTIF-NOUVEAU", text)
        self.assertNotIn("OBJECTIF-ESSAI", text)

    def test_agenda_done_after_confirmation_is_shown(self):
        agenda = self._agenda()
        self._confirm(agenda)
        agenda.write({"state": "done", "objectives": "OBJECTIF-APRES"})
        self.env.flush_all()
        self.env.cr.precommit.run()
        self.assertIn("OBJECTIF-APRES", self._get().text)

    def test_duplicated_agenda_is_not_shown_before_its_own_confirmation(self):
        agenda = self._agenda()
        self._confirm(agenda)
        # A copy starts as a draft; one put « confirmed » without a trace (by
        # SQL, an import, or a module writing without tracking) is not shown.
        copy = agenda.copy({"objectives": "OBJECTIF-COPIE"})
        self._settle()
        copy.with_context(mail_notrack=True).write({"state": "confirmed"})
        self._settle()
        text = self._get().text
        self.assertIn("OBJECTIF-ESSAI", text)
        self.assertNotIn("OBJECTIF-COPIE", text)

    def test_cancelled_agenda_is_not_shown(self):
        agenda = self._agenda()
        self._confirm(agenda)
        agenda.write({"state": "cancelled"})
        self.assertNotIn("OBJECTIF-ESSAI", self._get().text)

    def _record(self, summary):
        return self.env["meeting.record"].create({
            "name": "CR essai",
            "room_name": "Essai",
            "date": self.event.start,
            "project_id": self.project.id,
            "calendar_event_id": self.event.id,
            "summary": summary,
        })

    def test_report_only_once_really_sent(self):
        record = self._record("RESUME-ESSAI")
        # Dragged to « Envoyé » in the kanban: state without a sending date.
        record.write({"report_state": "sent"})
        self.assertNotIn("RESUME-ESSAI", self._get().text)
        record.write({"report_sent_date": fields.Datetime.now()})
        self.assertIn("RESUME-ESSAI", self._get().text)

    def test_report_left_out_an_outside_guest(self):
        self.event.partner_ids = [(4, self.guest.id)]
        record = self._record("RESUME-DESTINATAIRES")
        other = self.env["res.partner"].create({"name": "Autre", "email": "a@e.test"})
        record.write({"report_state": "sent",
                      "report_sent_date": fields.Datetime.now(),
                      "report_recipient_ids": [(6, 0, [other.id])]})
        self.assertNotIn("RESUME-DESTINATAIRES", self._get().text)
        # Sent to the guest's company: its contacts were reached (portal rule).
        record.report_recipient_ids = [(4, self.client_co.id)]
        self.assertIn("RESUME-DESTINATAIRES", self._get().text)

    def test_page_never_shows_the_verbatim(self):
        record = self.env["meeting.record"].create({
            "name": "CR verbatim",
            "room_name": "Essai",
            "date": self.event.start,
            "project_id": self.project.id,
            "calendar_event_id": self.event.id,
            "summary": "RESUME-VERBATIM",
            "verbatim": "VERBATIM-SECRET-ESSAI",
        })
        record.write({"report_state": "sent",
                      "report_sent_date": fields.Datetime.now()})
        text = self._get().text
        self.assertIn("RESUME-VERBATIM", text)
        self.assertNotIn("VERBATIM-SECRET-ESSAI", text)
