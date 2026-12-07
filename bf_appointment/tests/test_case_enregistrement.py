# -*- coding: utf-8 -*-
"""18.0.3.1.0 : texte de la case d'enregistrement par société.

Le texte par défaut affirme une transcription locale dont « la voix ne quitte pas
l'infrastructure ». Une organisation qui enregistre par un service tiers doit
pouvoir dire vrai sans toucher au gabarit; une organisation qui ne règle rien ne
doit rien voir changer.
"""
from pathlib import Path

from odoo import Command
from odoo.tests import HttpCase, tagged

DEFAUT = "votre voix ne quitte pas notre infrastructure"
PERSO = "J’accepte que la rencontre soit enregistrée par un service tiers, essai 3.1.0."


@tagged("post_install", "-at_install", "bf_appointment", "bf_appointment_case")
class TestCaseEnregistrement(HttpCase):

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
            "name": "24/7 case", "attendance_ids": attendances, "tz": "UTC"})
        ressource = self.env["resource.resource"].create({
            "name": "case material", "calendar_id": calendrier.id,
            "resource_type": "material", "tz": "UTC"})
        combinaison = self.env["resource.booking.combination"].create({
            "resource_ids": [Command.set([ressource.id])]})
        self.societe = self.env.company
        self.societe.write({"appointment_recording_consent_fr": False,
                            "appointment_recording_consent_en": False})
        self.type_rdv = self.env["resource.booking.type"].create({
            "name": "Type case", "slug": "type-case-310",
            "duration": 1.0, "slot_duration": 1.0,
            "modifications_deadline": 0.0, "combination_assignment": "sorted",
            "resource_calendar_id": calendrier.id, "video_provider": "none",
            "requires_recording_consent": True,
            "recording_notice_id": self.env.ref("privacy_consent.notice_recording").id,
            "sends_intake_acknowledgement": False,
            "company_id": self.societe.id,
            "is_public": True, "listed_on_landing": False,
            "combination_rel_ids": [
                Command.create({"sequence": 0, "combination_id": combinaison.id})],
        })
        self.env.cr.flush()

    def _page(self):
        return self.url_open("/appointment/%s" % self.type_rdv.slug).text

    def test_sans_reglage_le_texte_par_defaut_reste(self):
        page = self._page()
        self.assertIn('id="bf_consent_recording"', page)
        self.assertIn(DEFAUT, page)

    def test_le_texte_de_la_societe_remplace_le_defaut(self):
        self.societe.appointment_recording_consent_fr = PERSO
        self.env.cr.flush()
        page = self._page()
        self.assertIn('id="bf_consent_recording"', page, "la case doit rester")
        self.assertIn(PERSO, page)
        self.assertNotIn(DEFAUT, page, "le texte par défaut ne doit plus paraître")
        self.assertIn("Détails", page)

    def test_le_texte_est_echappe(self):
        self.societe.appointment_recording_consent_fr = "Texte <script>alert(1)</script>"
        self.env.cr.flush()
        page = self._page()
        self.assertNotIn("<script>alert(1)</script>", page)
        self.assertIn("&lt;script&gt;", page)

    def test_les_deux_cases_du_gabarit_lisent_le_reglage(self):
        gabarit = (Path(__file__).parent.parent / "templates" / "appointment_public.xml").read_text()
        self.assertEqual(gabarit.count('t-set="_case_perso"'), 2)
        self.assertEqual(gabarit.count('<t t-if="_case_perso">'), 2)
