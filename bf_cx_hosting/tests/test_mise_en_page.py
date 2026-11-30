"""Le courriel de feedback après maintenance passe par la mise en page commune.

Envoyé par son vrai chemin (`_bf_cx_maybe_request_feedback`, que
`action_mark_done` appelle -> `rating_send_request` ->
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

MODULE = "bf_cx_hosting"
XMLID = "mail_template_hosting_maintenance_rating"
FR = "Nous venons de compléter une maintenance planifiée"
EN = "We have just completed a scheduled maintenance"


@tagged("post_install", "-at_install")
class TestHostingMiseEnPage(CourrielMiseEnPage, CxBridgeCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        amorcer_francais(cls.env, modules=("bf_cx", MODULE))
        cls.cx_partner.lang = "fr_CA"
        software = cls.env["hosting.software"].create({
            "name": "Logiciel mise en page CX", "code": "cx_mise_en_page",
            "software_type": "self_hosted"})
        cls.service = cls.env["hosting.service"].create({
            "name": "Service mise en page CX", "partner_id": cls.cx_partner.id,
            "software_id": software.id, "state": "active",
            "environment": "production", "version_policy": "latest"})

    def _envoyer(self):
        self.set_gate("bf_cx.hosting_feedback", True)
        schedule = self.env["hosting.maintenance.schedule"].create({
            "name": "Maintenance mise en page CX", "service_id": self.service.id,
            "frequency": "monthly", "maintenance_type": "security_patch"})
        schedule._bf_cx_maybe_request_feedback()
        self.assertTrue(schedule.bf_cx_feedback_sent, "rien n'est parti")
        mail = self.mails_to(self.cx_partner).sorted("id")[-1:]
        self.enregistrement = schedule
        return mail, schedule.id

    def _verifier(self):
        template = self.env.ref("%s.%s" % (MODULE, XMLID))
        mail = self.verifier_courriel(template, self._envoyer, self.cx_partner, FR, EN)
        self.assertEqual(mail.mail_message_id.email_layout_xmlid, MISE_EN_PAGE)
        self.assertSansEnteteDEnregistrement(mail, self.enregistrement)
        self.assertIn("Service mise en page CX", mail.body_html)
        self.assertIn("/rate/", mail.body_html)

    def test_ce_que_la_base_porte(self):
        self._verifier()

    def test_installation_neuve(self):
        self.comme_a_l_installation(MODULE, "mail_template_data.xml", XMLID)
        self._verifier()
