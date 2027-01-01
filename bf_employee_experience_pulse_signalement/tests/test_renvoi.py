# -*- coding: utf-8 -*-
"""Le renvoi au canal de signalement : présent, et vide de tout ce qui relie."""
import re

from odoo.addons.bf_employee_experience_pulse.tests.common import PulseCase
from odoo.tests.common import HttpCase, tagged

LIEN = "/odoo/action-bf_signalement.action_signalement_assistant"
HREF = re.compile(r'href="([^"]*action_signalement_assistant[^"]*)"')


@tagged("post_install", "-at_install")
class TestRenvoi(PulseCase, HttpCase):

    def setUp(self):
        super().setUp()
        self.campaign = self._campaign()
        self.campaign.action_open()
        self.invitation = self.campaign.invitation_ids[0]
        self.env.cr.flush()

    def _liens(self, texte):
        return HREF.findall(texte)

    def test_la_page_de_reponse_renvoie_au_canal(self):
        page = self.url_open("/pulse/%s" % self.invitation.token).text
        liens = self._liens(page)
        self.assertEqual(liens, [LIEN])

    def test_le_lien_ne_porte_rien_de_l_invitation(self):
        page = self.url_open("/pulse/%s" % self.invitation.token).text
        for lien in self._liens(page):
            self.assertNotIn(self.invitation.token, lien)
            self.assertNotIn("?", lien)
            self.assertNotIn("#", lien)

    def test_le_courriel_garde_son_corps_et_ajoute_le_renvoi(self):
        gabarit = self.env.ref("bf_employee_experience_pulse.mail_template_pulse_invite")
        valeurs = self.invitation._bf_pulse_email_values(gabarit, "en_US")
        corps = str(valeurs["body_html"])
        self.assertIn("/pulse/%s" % self.invitation.token, corps,
                      "le corps du pouls est rendu tel quel")
        liens = self._liens(corps)
        self.assertEqual(len(liens), 1)
        self.assertTrue(liens[0].endswith(LIEN))
        self.assertNotIn(self.invitation.token, liens[0])
        self.assertFalse(valeurs["model"])
        self.assertFalse(valeurs["res_id"])
        self.assertTrue(valeurs["auto_delete"])
