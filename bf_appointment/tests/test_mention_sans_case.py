# -*- coding: utf-8 -*-
"""La réservation ne demande plus de consentement.

La finalité « Prise de rendez-vous » est déclarée sans consentement
(`requires_consent=False`) : organiser la rencontre demandée est la fin même de la
collecte. La page exigeait pourtant une case « J'accepte que … conserve mon nom »,
un consentement qu'on ne pouvait pas refuser sans perdre la réservation. La case
cède la place à une mention d'information, et le serveur n'exige plus rien.
"""
import re
from unittest.mock import patch

from odoo import Command
from odoo.tests import HttpCase, tagged


@tagged("post_install", "-at_install", "bf_appointment", "bf_appointment_mention")
class TestMentionSansCase(HttpCase):

    def setUp(self):
        super().setUp()
        if not self.env["ir.module.module"].sudo().search_count(
                [("name", "=", "website"), ("state", "=", "installed")]):
            self.skipTest("module `website` absent : routes non routées")
        attendances = [
            Command.create({
                "name": "j%s" % d, "dayofweek": str(d), "hour_from": 0.0,
                "hour_to": 24.0, "day_period": "morning",
            })
            for d in range(7)
        ]
        calendrier = self.env["resource.calendar"].create({
            "name": "24/7 mention", "attendance_ids": attendances, "tz": "UTC"})
        ressource = self.env["resource.resource"].create({
            "name": "mention material", "calendar_id": calendrier.id,
            "resource_type": "material", "tz": "UTC"})
        combinaison = self.env["resource.booking.combination"].create({
            "resource_ids": [Command.set([ressource.id])]})
        self.type_rdv = self.env["resource.booking.type"].create({
            "name": "Type mention", "slug": "type-mention",
            "duration": 1.0, "slot_duration": 1.0,
            "modifications_deadline": 0.0, "combination_assignment": "sorted",
            "resource_calendar_id": calendrier.id, "video_provider": "none",
            "requires_recording_consent": False,
            "sends_intake_acknowledgement": False,
            "is_public": True, "listed_on_landing": False,
            "combination_rel_ids": [
                Command.create({"sequence": 0, "combination_id": combinaison.id})],
        })
        self.env.cr.flush()

    def test_la_page_porte_une_mention_et_aucune_case(self):
        page = self.url_open("/appointment/%s" % self.type_rdv.slug).text
        self.assertIn('id="bf_privacy_notice"', page)
        self.assertNotIn('name="bf_consent"', page, "la case obligatoire est revenue")

    def test_la_reservation_passe_sans_case(self):
        page = self.url_open("/appointment/%s" % self.type_rdv.slug)
        jeton = re.search(r'name="csrf_token"[^>]*value="([^"]+)"', page.text)
        with patch.object(type(self.env["resource.booking"]),
                          "_send_appointment_email", lambda *a, **k: None):
            reponse = self.url_open(
                "/appointment/%s/book" % self.type_rdv.slug,
                data={"csrf_token": jeton.group(1), "name": "Sans case",
                      "email": "sans.case@mention.invalid"},
            )
        self.assertNotIn("politique", reponse.url.lower())
        self.assertNotIn("privacy", reponse.url.lower())
        self.assertTrue(
            self.env["resource.booking"].search_count([
                ("type_id", "=", self.type_rdv.id),
                ("partner_ids.email", "=", "sans.case@mention.invalid")]),
            "la demande sans case doit créer la réservation")
