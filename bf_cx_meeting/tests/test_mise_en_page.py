"""Le courriel de feedback après rencontre passe par la mise en page commune.

Envoyé par son vrai chemin (`_bf_cx_maybe_request_feedback`, que
`action_send_report_direct` appelle -> `rating_send_request` ->
`message_post_with_source`), `mail.mail.send` neutralisé, à un contact en
fr_CA : le corps n'a plus de coquille, la mise en page commune l'habille une
seule fois (et non `mail.mail_notification_light`, que le cœur impose au rail
des évaluations), le lien de désabonnement reste, le texte sort en français.
Éprouvé sur ce que la base porte, puis sur la source du module (fichier de
données et catalogue), comme une installation neuve la poserait.
"""
from odoo.tests import tagged

from odoo.addons.bf_cx.tests.common import (
    MISE_EN_PAGE, CourrielMiseEnPage, CxBridgeCase, amorcer_francais)

MODULE = "bf_cx_meeting"
XMLID = "mail_template_meeting_rating"
FR = "Nous venons de vous transmettre le compte rendu"
EN = "We have just sent you the report"


@tagged("post_install", "-at_install")
class TestMeetingMiseEnPage(CourrielMiseEnPage, CxBridgeCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        amorcer_francais(cls.env, modules=("bf_cx", MODULE))
        cls.cx_partner.lang = "fr_CA"
        cls.project = cls.env["project.project"].create(
            {"name": "Projet mise en page CX", "partner_id": cls.cx_partner.id})

    def _envoyer(self):
        self.set_gate("bf_cx.meeting_feedback", True)
        meeting = self.env["meeting.record"].create({
            "name": "Rencontre mise en page CX", "project_id": self.project.id,
            "date": "2026-07-20 14:00:00", "meeting_type": "video"})
        meeting._bf_cx_maybe_request_feedback()
        self.assertTrue(meeting.bf_cx_feedback_requested, "rien n'est parti")
        mail = self.mails_to(self.cx_partner).sorted("id")[-1:]
        self.enregistrement = meeting
        return mail, meeting.id

    def _verifier(self):
        template = self.env.ref("%s.%s" % (MODULE, XMLID))
        mail = self.verifier_courriel(template, self._envoyer, self.cx_partner, FR, EN)
        self.assertEqual(mail.mail_message_id.email_layout_xmlid, MISE_EN_PAGE)
        self.assertSansEnteteDEnregistrement(mail, self.enregistrement)
        self.assertIn("/rate/", mail.body_html)

    def test_ce_que_la_base_porte(self):
        self._verifier()

    def test_installation_neuve(self):
        self.comme_a_l_installation(MODULE, "mail_template_data.xml", XMLID)
        self._verifier()
