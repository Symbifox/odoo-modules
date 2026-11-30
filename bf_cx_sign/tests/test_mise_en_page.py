"""Le courriel de feedback après signature passe par la mise en page commune.

Envoyé par son vrai chemin (`_bf_cx_maybe_request_feedback`, que
`_finalize` appelle -> `rating_send_request` -> `message_post_with_source`),
`mail.mail.send` neutralisé, au signataire principal en fr_CA : le corps n'a
plus de coquille, la mise en page commune l'habille une seule fois (et non
`mail.mail_notification_light`, que le cœur impose au rail des évaluations),
le lien de désabonnement reste, le texte sort en français. Éprouvé sur ce que
la base porte, puis sur la source du module (fichier de données et
catalogue), comme une installation neuve la poserait.
"""
from odoo.tests import tagged

from odoo.addons.bf_cx.tests.common import (
    MISE_EN_PAGE, CourrielMiseEnPage, CxBridgeCase, amorcer_francais)

MODULE = "bf_cx_sign"
XMLID = "mail_template_sign_rating"
FR = "Vous venez de signer le document"
EN = "You have just signed the document"


@tagged("post_install", "-at_install")
class TestSignMiseEnPage(CourrielMiseEnPage, CxBridgeCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        amorcer_francais(cls.env, modules=("bf_cx", MODULE))
        cls.cx_partner.lang = "fr_CA"

    def _envoyer(self):
        self.set_gate("bf_cx.sign_feedback", True)
        request = self.env["bf.sign.request"].create({
            "name": "Entente mise en page CX", "signature_method": "native_ses",
            "signing_order": "parallel"})
        self.env["bf.sign.signer"].create({
            "request_id": request.id, "name": self.cx_partner.name,
            "email": self.cx_partner.email, "partner_id": self.cx_partner.id,
            "sequence": 1})
        request.state = "signed"
        request._bf_cx_maybe_request_feedback()
        self.assertTrue(request.bf_cx_feedback_sent, "rien n'est parti")
        mail = self.mails_to(self.cx_partner).sorted("id")[-1:]
        self.enregistrement = request
        return mail, request.id

    def _verifier(self):
        template = self.env.ref("%s.%s" % (MODULE, XMLID))
        mail = self.verifier_courriel(template, self._envoyer, self.cx_partner, FR, EN)
        self.assertEqual(mail.mail_message_id.email_layout_xmlid, MISE_EN_PAGE)
        self.assertSansEnteteDEnregistrement(mail, self.enregistrement, nom_en_tete=False)
        self.assertIn("Entente mise en page CX", mail.body_html)
        self.assertIn("/rate/", mail.body_html)

    def test_ce_que_la_base_porte(self):
        self._verifier()

    def test_installation_neuve(self):
        self.comme_a_l_installation(MODULE, "mail_template_data.xml", XMLID)
        self._verifier()
