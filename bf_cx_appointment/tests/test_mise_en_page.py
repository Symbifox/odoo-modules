"""Le courriel de feedback après rendez-vous passe par la mise en page commune.

Envoyé par son vrai chemin (la passe du cron,
`_bf_cx_request_post_booking_feedback` -> `rating_send_request` ->
`message_post_with_source`), `mail.mail.send` neutralisé, à un contact en
fr_CA : le corps n'a plus de coquille, la mise en page commune l'habille une
seule fois (et non `mail.mail_notification_light`, que le cœur impose au rail
des évaluations), le lien de désabonnement reste, le texte sort en français.
Éprouvé sur ce que la base porte, puis sur la source du module (fichier de
données et catalogue), comme une installation neuve la poserait.
"""
from datetime import timedelta

from odoo import fields
from odoo.tests import tagged

from odoo.addons.bf_cx.tests.common import (
    MISE_EN_PAGE, CourrielMiseEnPage, CxBridgeCase, amorcer_francais)

MODULE = "bf_cx_appointment"
XMLID = "mail_template_booking_rating"
FR = "Merci pour votre rendez-vous avec nous."
EN = "Thank you for your appointment with us."


@tagged("post_install", "-at_install")
class TestAppointmentMiseEnPage(CourrielMiseEnPage, CxBridgeCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        amorcer_francais(cls.env, modules=("bf_cx", MODULE))
        cls.cx_partner.lang = "fr_CA"
        cls.booking_type = cls.env["resource.booking.type"].create(
            {"name": "Type mise en page CX"})
        resource = cls.env["resource.resource"].create(
            {"name": "Ressource mise en page CX"})
        cls.combination = cls.env["resource.booking.combination"].create(
            {"resource_ids": [(6, 0, resource.ids)]})
        cls.booking_type.combination_rel_ids = [
            (0, 0, {"combination_id": cls.combination.id})]

    def _envoyer(self):
        self.set_gate("bf_cx.appointment_feedback", True)
        stop = fields.Datetime.now() - timedelta(days=1)
        booking = self.env["resource.booking"].create({
            "type_id": self.booking_type.id,
            "combination_id": self.combination.id,
            "combination_auto_assign": False,
            "partner_ids": [(6, 0, self.cx_partner.ids)],
            "start": stop - timedelta(hours=1),
            "stop": stop,
        })
        booking.state = "confirmed"
        self.env["resource.booking"]._bf_cx_request_post_booking_feedback()
        self.assertTrue(booking.bf_cx_feedback_requested, "rien n'est parti")
        mail = self.mails_to(self.cx_partner).sorted("id")[-1:]
        self.enregistrement = booking
        return mail, booking.id

    def _verifier(self):
        template = self.env.ref("%s.%s" % (MODULE, XMLID))
        mail = self.verifier_courriel(template, self._envoyer, self.cx_partner, FR, EN)
        # Le rail des évaluations a pris la mise en page du gabarit, pas la légère.
        self.assertEqual(mail.mail_message_id.email_layout_xmlid, MISE_EN_PAGE)
        self.assertSansEnteteDEnregistrement(mail, self.enregistrement)
        self.assertIn("/rate/", mail.body_html)

    def test_ce_que_la_base_porte(self):
        self._verifier()

    def test_installation_neuve(self):
        self.comme_a_l_installation(MODULE, "mail_template_data.xml", XMLID)
        self._verifier()
