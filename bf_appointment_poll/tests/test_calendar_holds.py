# -*- coding: utf-8 -*-
"""Les retenues provisoires dans l'agenda du répondant.

Ce que la demande exige, et que chaque essai tient :
* rien ne part sans le bouton ;
* une invitation par plage « Oui » ou « Si nécessaire », aucune pour « Non » ;
* les retenues suivent les réponses ;
* la fixation de la date retire TOUT, et seulement chez ceux qui ont cliqué.
"""

import base64
import pathlib
import re
from datetime import timedelta

from odoo import Command, fields
from odoo.tests import HttpCase, TransactionCase, tagged

HOLD = "appointment.poll.calendar.hold"


class _Fixture:

    @classmethod
    def _monter(cls):
        cls.env = cls.env(context=dict(cls.env.context, tracking_disable=True, tz="UTC"))
        calendar = cls.env["resource.calendar"].create({
            "name": "24/7 Poll Essai",
            "tz": "UTC",
            "attendance_ids": [
                Command.create({
                    "name": f"All day {d}", "dayofweek": str(d),
                    "hour_from": 0.0, "hour_to": 24.0, "day_period": "morning",
                })
                for d in range(7)
            ],
        })
        resource = cls.env["resource.resource"].create({
            "name": "Poll material Essai", "calendar_id": calendar.id,
            "resource_type": "material", "tz": "UTC",
        })
        combination = cls.env["resource.booking.combination"].create({
            "resource_ids": [Command.set([resource.id])],
        })
        cls.booking_type = cls.env["resource.booking.type"].create({
            "name": "Poll Type Essai",
            "duration": 1.0, "slot_duration": 1.0, "modifications_deadline": 0.0,
            "combination_assignment": "sorted",
            "resource_calendar_id": calendar.id,
            "combination_rel_ids": [
                Command.create({"sequence": 0, "combination_id": combination.id}),
            ],
        })
        cls.poll = cls.env["appointment.poll"].create({
            "name": "Rencontre Essai", "type_id": cls.booking_type.id,
            "max_slots": 4, "hold_mode": "none",
        })
        cls.alice = cls.env["appointment.poll.participant"].create({
            "poll_id": cls.poll.id, "email": "alice@test.invalid",
            "name": "Alice", "required": True,
        })
        cls.bruno = cls.env["appointment.poll.participant"].create({
            "poll_id": cls.poll.id, "email": "bruno@test.invalid",
            "name": "Bruno", "required": False,
        })
        base = (fields.Datetime.now() + timedelta(days=3)).replace(
            minute=0, second=0, microsecond=0)
        cls.slots = cls.env["appointment.poll.slot"].create([
            {"poll_id": cls.poll.id,
             "start": base + timedelta(hours=i),
             "stop": base + timedelta(hours=i + 1)}
            for i in range(3)
        ])
        cls.poll.state = "open"

    def _vote(self, participant, answers):
        Vote = self.env["appointment.poll.vote"]
        for slot, answer in zip(self.slots, answers, strict=True):
            vote = Vote.search([("participant_id", "=", participant.id),
                                ("slot_id", "=", slot.id)])
            if vote:
                vote.answer = answer
            else:
                Vote.create({"participant_id": participant.id,
                             "slot_id": slot.id, "answer": answer})

    def _envois(self, participant=None):
        holds = self.env[HOLD].search(
            [("participant_id", "=", participant.id)] if participant else [])
        return self.env["mail.mail"].search(
            [("model", "=", HOLD), ("res_id", "in", holds.ids)], order="id")

    def _ics(self, envoi):
        self.assertEqual(len(envoi.attachment_ids), 1,
                         "chaque avis porte UN fichier d'agenda")
        # Déplié (RFC 5545 §3.1) : une ligne longue continue après CRLF + espace.
        return base64.b64decode(envoi.attachment_ids.datas).decode().replace(
            "\r\n ", "")


@tagged("bf_appointment_poll", "post_install", "-at_install")
class TestCalendarHolds(_Fixture, TransactionCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls._monter()

    def test_every_accent_button_carries_its_own_background(self):
        """`bf-btn-accent` du parent ne pose que la couleur du TEXTE, en blanc.

        Un bouton qui la porte sans `bf-poll-submit`, qui pose le fond, est
        blanc sur la page : le bouton des retenues et celui du code l'ont été.
        """
        gabarit = pathlib.Path(__file__).parent.parent / "templates" / "poll_public.xml"
        classes = re.findall(r'<button[^>]*class="([^"]*bf-btn-accent[^"]*)"',
                             gabarit.read_text())
        self.assertGreaterEqual(len(classes), 5)
        for c in classes:
            self.assertIn("bf-poll-submit", c.split(), c)

    def test_nothing_leaves_without_the_button(self):
        self._vote(self.alice, ["yes", "ifneedbe", "no"])
        self.assertFalse(self.env[HOLD].search([]).filtered(
            lambda h: h.poll_id == self.poll))
        self.assertFalse(self._envois(self.alice))

    def test_one_invitation_per_yes_or_ifneedbe_slot(self):
        self._vote(self.alice, ["yes", "ifneedbe", "no"])
        self.alice._set_calendar_holds(True)
        envois = self._envois(self.alice)
        self.assertEqual(len(envois), 2, "Oui et Si nécessaire, pas Non")
        holds = self.alice.calendar_hold_ids
        self.assertEqual(holds.mapped("slot_id"), self.slots[:2])
        uids = set()
        for envoi in envois:
            ics = self._ics(envoi)
            self.assertIn("METHOD:REQUEST", ics)
            self.assertIn("STATUS:TENTATIVE", ics)
            self.assertIn("TRANSP:OPAQUE", ics)
            self.assertIn("mailto:alice@test.invalid", ics)
            uids.add(re.search(r"UID:(\S+)", ics).group(1))
            self.assertEqual(envoi.email_to, "alice@test.invalid")
        self.assertEqual(len(uids), 2, "un UID par plage")

    def test_holds_follow_the_answers(self):
        self._vote(self.alice, ["yes", "yes", "no"])
        self.alice._set_calendar_holds(True)
        premiere = self.alice.calendar_hold_ids.filtered(
            lambda h: h.slot_id == self.slots[0])
        uid = premiere.ics_uid
        avant = self._envois(self.alice)
        # Même réponse réenregistrée : rien ne part.
        self._vote(self.alice, ["yes", "yes", "no"])
        self.assertEqual(self._envois(self.alice), avant)
        # Oui → Non : avis de retrait, même UID, SEQUENCE plus grand.
        # Non → Si nécessaire : nouvelle invitation.
        self._vote(self.alice, ["no", "yes", "ifneedbe"])
        nouveaux = self._envois(self.alice) - avant
        self.assertEqual(len(nouveaux), 2)
        retrait = nouveaux.filtered(lambda m: "METHOD:CANCEL" in self._ics(m))
        self.assertEqual(len(retrait), 1)
        ics = self._ics(retrait)
        self.assertIn("UID:%s" % uid, ics)
        self.assertIn("SEQUENCE:1", ics)
        self.assertIn("STATUS:CANCELLED", ics)
        self.assertIn("X-MICROSOFT-CDO-BUSYSTATUS:FREE", ics)
        self.assertEqual(premiere.state, "cancelled")
        actives = self.alice.calendar_hold_ids.filtered(lambda h: h.state == "active")
        self.assertEqual(actives.mapped("slot_id"), self.slots[1:])

    def test_scheduling_withdraws_every_hold_only_for_those_who_clicked(self):
        self._vote(self.alice, ["yes", "ifneedbe", "yes"])
        self._vote(self.bruno, ["yes", "yes", "yes"])
        self.alice._set_calendar_holds(True)
        avant = self._envois()
        self.poll.state = "closed"
        self.poll.action_schedule(self.slots[0])
        nouveaux = self._envois() - avant
        self.assertEqual(len(nouveaux), 3,
                         "les trois retenues d'Alice, celle de la plage choisie comprise")
        for envoi in nouveaux:
            self.assertIn("METHOD:CANCEL", self._ics(envoi))
            self.assertEqual(envoi.email_to, "alice@test.invalid")
        self.assertFalse(self._envois(self.bruno), "Bruno n'a pas cliqué")
        self.assertFalse(self.alice.calendar_hold_ids.filtered(
            lambda h: h.state == "active"))

    def test_a_closed_poll_keeps_the_holds_until_the_date_is_set(self):
        self._vote(self.alice, ["yes", "yes", "no"])
        self.alice._set_calendar_holds(True)
        avant = self._envois(self.alice)
        self.poll.action_close()
        # L'organisateur corrige une réponse après la clôture : rien ne bouge.
        self._vote(self.alice, ["no", "yes", "no"])
        self.assertEqual(self._envois(self.alice), avant)
        self.assertEqual(len(self.alice.calendar_hold_ids.filtered(
            lambda h: h.state == "active")), 2)

    def test_cancelling_the_poll_withdraws_the_holds(self):
        self._vote(self.alice, ["yes", "no", "no"])
        self.alice._set_calendar_holds(True)
        self.poll.action_cancel()
        hold = self.alice.calendar_hold_ids
        self.assertEqual(hold.state, "cancelled")
        self.assertIn("METHOD:CANCEL", self._ics(self._envois(self.alice)[-1]))

    def test_opting_out_withdraws_the_holds(self):
        self._vote(self.alice, ["yes", "yes", "no"])
        self.alice._set_calendar_holds(True)
        avant = self._envois(self.alice)
        self.alice._set_calendar_holds(False)
        nouveaux = self._envois(self.alice) - avant
        self.assertEqual(len(nouveaux), 2)
        self.assertTrue(all("METHOD:CANCEL" in self._ics(m) for m in nouveaux))
        # Retiré, il ne revient pas au vote suivant.
        self._vote(self.alice, ["yes", "yes", "yes"])
        self.assertEqual(self._envois(self.alice), avant | nouveaux)

    def test_a_removed_slot_sends_its_withdrawal(self):
        self._vote(self.alice, ["yes", "yes", "no"])
        self.alice._set_calendar_holds(True)
        hold = self.alice.calendar_hold_ids.filtered(
            lambda h: h.slot_id == self.slots[1])
        self.slots[1].unlink()
        self.assertEqual(hold.state, "cancelled")
        self.assertFalse(hold.slot_id)
        self.assertIn("METHOD:CANCEL", self._ics(self._envois(self.alice)[-1]))

    def test_a_moved_slot_moves_the_hold(self):
        self._vote(self.alice, ["yes", "no", "no"])
        self.alice._set_calendar_holds(True)
        hold = self.alice.calendar_hold_ids
        nouvelle = self.slots[0].start + timedelta(days=1)
        self.slots[0].write({"start": nouvelle,
                             "stop": nouvelle + timedelta(hours=1)})
        self.assertEqual(hold.start, nouvelle)
        ics = self._ics(self._envois(self.alice)[-1])
        self.assertIn("METHOD:REQUEST", ics)
        self.assertIn("UID:%s" % hold.ics_uid, ics)
        self.assertIn("SEQUENCE:1", ics)
        self.assertIn("DTSTART:%sZ" % nouvelle.strftime("%Y%m%dT%H%M%S"), ics)

    def test_a_past_hold_is_withdrawn_silently(self):
        self._vote(self.alice, ["yes", "no", "no"])
        self.alice._set_calendar_holds(True)
        hold = self.alice.calendar_hold_ids
        passe = fields.Datetime.now() - timedelta(days=1)
        hold.write({"start": passe, "stop": passe + timedelta(hours=1)})
        avant = self._envois(self.alice)
        self.poll.action_cancel()
        self.assertEqual(hold.state, "cancelled")
        self.assertEqual(self._envois(self.alice), avant,
                         "aucun avis pour une heure révolue")

    # -- Cas limites -----------------------------------------------------

    def test_a_poll_with_holds_can_still_be_deleted(self):
        """🔴 ForeignKeyViolation : deux cascades contradictoires."""
        self._vote(self.alice, ["yes", "no", "no"])
        self.alice._set_calendar_holds(True)
        self.alice._set_calendar_holds(False)
        hold = self.alice.calendar_hold_ids
        self.poll.unlink()
        self.env.flush_all()
        self.assertFalse(hold.exists())
        self.assertFalse(self.env["ir.attachment"].search([
            ("res_model", "=", HOLD), ("res_id", "in", hold.ids)]),
            "aucun .ics orphelin")

    def test_anonymisation_leaves_no_hold_behind(self):
        self._vote(self.alice, ["yes", "yes", "no"])
        self.alice._set_calendar_holds(True)
        holds = self.alice.calendar_hold_ids
        self.poll.state = "closed"
        booking = self.poll.action_schedule(self.slots[0])
        booking._bf_privacy_anonymize_extra()
        self.env.flush_all()
        self.assertFalse(self.poll.exists())
        self.assertFalse(self.env["mail.message"].search([
            ("model", "=", HOLD), ("res_id", "in", holds.ids)]))
        self.assertFalse(self.env["ir.attachment"].search([
            ("res_model", "=", HOLD), ("res_id", "in", holds.ids)]))

    def test_a_new_address_withdraws_from_the_old_calendar(self):
        self._vote(self.alice, ["yes", "no", "no"])
        self.alice._set_calendar_holds(True)
        ancienne = self.alice.calendar_hold_ids
        avant = self._envois(self.alice)
        self.alice.email = "alice.nouvelle@test.invalid"
        nouveaux = self._envois(self.alice) - avant
        self.assertEqual(len(nouveaux), 1, "un retrait, et rien vers la nouvelle")
        self.assertIn("METHOD:CANCEL", self._ics(nouveaux))
        self.assertEqual(nouveaux.email_to, "alice@test.invalid")
        self.assertIn("UID:%s" % ancienne.ics_uid, self._ics(nouveaux))
        self.assertFalse(self.alice.calendar_holds,
                         "la nouvelle adresse n'a rien demandé : elle reclique")

    def test_a_case_change_is_not_a_new_address(self):
        self._vote(self.alice, ["yes", "no", "no"])
        self.alice._set_calendar_holds(True)
        avant = self._envois(self.alice)
        self.alice.email = "Alice@Test.invalid"
        self.assertEqual(self._envois(self.alice), avant)
        self.assertTrue(self.alice.calendar_holds)

    def test_a_required_no_withdraws_the_slot_from_the_others(self):
        self._vote(self.bruno, ["yes", "yes", "no"])
        self.bruno._set_calendar_holds(True)
        avant = self._envois(self.bruno)
        # Alice est obligatoire : son Non rend la plage 1 impossible.
        self._vote(self.alice, ["no", "yes", "yes"])
        nouveaux = self._envois(self.bruno) - avant
        self.assertEqual(len(nouveaux), 1)
        self.assertIn("METHOD:CANCEL", self._ics(nouveaux))
        actives = self.bruno.calendar_hold_ids.filtered(lambda h: h.state == "active")
        self.assertEqual(actives.mapped("slot_id"), self.slots[1])

    def test_a_slot_moved_into_the_past_is_withdrawn_silently(self):
        self._vote(self.alice, ["yes", "no", "no"])
        self.alice._set_calendar_holds(True)
        hold = self.alice.calendar_hold_ids
        avant = self._envois(self.alice)
        passe = fields.Datetime.now() - timedelta(hours=2)
        self.slots[0].write({"start": passe, "stop": passe + timedelta(hours=1)})
        self.assertEqual(hold.state, "cancelled")
        self.assertEqual(self._envois(self.alice), avant)

    def test_back_to_draft_resets_the_button(self):
        self._vote(self.alice, ["yes", "no", "no"])
        self.alice._set_calendar_holds(True)
        self.poll.action_back_to_draft()
        self.assertFalse(self.alice.calendar_holds)
        avant = self._envois(self.alice)
        self.poll.state = "open"
        self._vote(self.alice, ["yes", "yes", "no"])
        self.assertEqual(self._envois(self.alice), avant,
                         "rouvert, rien ne repart sans un nouveau clic")

    def test_a_started_slot_is_withdrawn_silently(self):
        self._vote(self.alice, ["yes", "no", "no"])
        self.alice._set_calendar_holds(True)
        hold = self.alice.calendar_hold_ids
        debut = fields.Datetime.now() - timedelta(minutes=10)
        hold.write({"start": debut, "stop": debut + timedelta(hours=1)})
        avant = self._envois(self.alice)
        self.poll.action_cancel()
        self.assertEqual(hold.state, "cancelled")
        self.assertEqual(self._envois(self.alice), avant)

    def test_ics_lines_are_folded_at_75_octets(self):
        self.alice.name = "Alice Éloïse Ç" * 6
        self._vote(self.alice, ["yes", "no", "no"])
        self.alice._set_calendar_holds(True)
        brut = self.alice.calendar_hold_ids._generate_ics("REQUEST")
        for ligne in brut.split(b"\r\n"):
            self.assertLessEqual(len(ligne), 75, ligne)
        deplie = brut.decode().replace("\r\n ", "")
        self.assertIn("mailto:alice@test.invalid", deplie)

    def test_mime_part_says_the_method(self):
        """Le parent pose `method=` sur la partie text/calendar (RFC 6047)."""
        self._vote(self.alice, ["yes", "no", "no"])
        self.alice._set_calendar_holds(True)
        hold = self.alice.calendar_hold_ids
        ics = hold._generate_ics("CANCEL")
        msg = self.env["ir.mail_server"].build_email(
            "a@test.invalid", ["b@test.invalid"], "s", "b",
            attachments=[("retenue.ics", ics, "text/calendar")])
        parties = [p for p in msg.walk()
                   if p.get_content_type() == "text/calendar"]
        self.assertEqual(parties[0].get_param("method"), "CANCEL")


@tagged("bf_appointment_poll", "post_install", "-at_install")
class TestCalendarHoldsRoute(_Fixture, HttpCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls._monter()

    def _csrf(self, html_text):
        return re.search(r'name="csrf_token"[^>]*value="([^"]+)"', html_text).group(1)

    def test_button_appears_after_an_answer_and_turns_holds_on(self):
        page = "/appointment/poll/%s" % self.alice.access_token
        r = self.url_open(page)
        self.assertNotIn("/holds", r.text, "pas de bouton avant une réponse")
        self._vote(self.alice, ["yes", "ifneedbe", "no"])
        self.alice._record_response()
        r = self.url_open(page)
        self.assertIn("/holds", r.text)
        r = self.url_open(page + "/holds", data={
            "csrf_token": self._csrf(r.text), "actif": "1"})
        self.assertEqual(r.status_code, 200)
        self.assertIn("retenues=1", r.url)
        self.alice.invalidate_recordset()
        self.assertTrue(self.alice.calendar_holds)
        self.assertEqual(len(self.alice.calendar_hold_ids), 2)

    def test_a_self_signup_cannot_relay_mail_through_the_button(self):
        """🔴 Inscrit libre, adresse d'autrui, AVANT le vote."""
        intrus = self.env["appointment.poll.participant"].create({
            "poll_id": self.poll.id, "email": "victime@test.invalid",
            "name": "Intrus", "self_signup": True,
        })
        page = "/appointment/poll/%s" % intrus.access_token
        r = self.url_open(page)
        csrf = self._csrf(r.text)
        self.url_open(page + "/holds", data={"csrf_token": csrf, "actif": "1"})
        intrus.invalidate_recordset()
        self.assertFalse(intrus.calendar_holds, "sans réponse, le bouton refuse")
        # Même après une réponse : il faut le code reçu à l'adresse.
        self._vote(intrus, ["yes", "yes", "yes"])
        intrus._record_response()
        self.url_open(page + "/holds", data={"csrf_token": csrf, "actif": "1"})
        intrus.invalidate_recordset()
        self.assertFalse(intrus.calendar_holds)
        self.assertFalse(intrus.calendar_hold_ids)

    def test_voting_is_capped_once_holds_are_in_play(self):
        self._vote(self.alice, ["yes", "no", "no"])
        self.alice._record_response()
        self.alice._set_calendar_holds(True)
        page = "/appointment/poll/%s" % self.alice.access_token
        csrf = self._csrf(self.url_open(page).text)
        refus = 0
        for i in range(10):
            reponse = "yes" if i % 2 else "no"
            r = self.url_open(page + "/vote", data={
                "csrf_token": csrf, "slot_%d" % self.slots[0].id: reponse})
            refus += "retenues=trop" in r.url
        self.assertGreaterEqual(refus, 4, "6 envois par quart d'heure, pas 40")
        self.assertLessEqual(len(self._envois(self.alice)), 1 + 6)

    def test_a_closed_poll_refuses_the_button(self):
        self._vote(self.alice, ["yes", "no", "no"])
        self.alice._record_response()
        page = "/appointment/poll/%s" % self.alice.access_token
        r = self.url_open(page)
        csrf = self._csrf(r.text)
        self.poll.state = "closed"
        self.url_open(page + "/holds", data={"csrf_token": csrf, "actif": "1"})
        self.alice.invalidate_recordset()
        self.assertFalse(self.alice.calendar_holds)
        self.assertFalse(self.alice.calendar_hold_ids)
