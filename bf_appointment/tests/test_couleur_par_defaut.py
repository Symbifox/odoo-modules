"""Un type de rendez-vous neuf n'a pas de couleur à lui : la page publique prend
celle de l'organisation (Identité de marque), et non le mauve d'Odoo."""

import re

from odoo import Command
from odoo.tests import HttpCase, tagged


@tagged("post_install", "-at_install", "bf_appointment", "bf_appointment_couleur")
class TestCouleurParDefaut(HttpCase):

    def setUp(self):
        super().setUp()
        attendances = [
            Command.create({
                "name": "j%s" % d, "dayofweek": str(d), "hour_from": 0.0,
                "hour_to": 24.0, "day_period": "morning",
            })
            for d in range(7)
        ]
        calendrier = self.env["resource.calendar"].create({
            "name": "24/7 couleur", "attendance_ids": attendances, "tz": "UTC"})
        ressource = self.env["resource.resource"].create({
            "name": "couleur material", "calendar_id": calendrier.id,
            "resource_type": "material", "tz": "UTC"})
        combinaison = self.env["resource.booking.combination"].create({
            "resource_ids": [Command.set([ressource.id])]})
        self.type_rdv = self.env["resource.booking.type"].create({
            "name": "Type couleur", "slug": "type-couleur",
            "duration": 1.0, "slot_duration": 1.0,
            "modifications_deadline": 0.0, "combination_assignment": "sorted",
            "resource_calendar_id": calendrier.id, "video_provider": "none",
            "requires_recording_consent": False,
            "sends_intake_acknowledgement": False,
            "is_public": True, "listed_on_landing": False,
            "combination_rel_ids": [
                Command.create({"sequence": 0, "combination_id": combinaison.id})],
        })

    def test_un_type_neuf_n_a_pas_de_couleur(self):
        self.assertFalse(self.type_rdv.color_hex)

    def test_la_page_prend_la_couleur_de_l_organisation(self):
        if not self.env["ir.module.module"].sudo().search_count(
                [("name", "=", "website"), ("state", "=", "installed")]):
            self.skipTest("module `website` absent : routes non routées")
        self.type_rdv.company_id.appointment_brand_primary = "#123456"
        self.env.cr.flush()
        page = self.url_open("/appointment/%s" % self.type_rdv.slug).text
        entete = re.search(r'bf-form-card-header[^"]*"\s+style="([^"]*)"', page)
        self.assertTrue(entete, "l'en-tête du formulaire est introuvable")
        self.assertIn("background-color: #123456", entete.group(1))
