"""The respondent reads the signature box in their language (fr_CA here)."""
from odoo.tests import TransactionCase, tagged

from .common import data_uri, png_b64


@tagged("post_install", "-at_install")
class TestSignatureLanguage(TransactionCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.env["res.lang"]._activate_lang("fr_CA")
        cls.env["ir.module.module"]._load_module_terms(["bf_survey_sign"], ["fr_CA"], overwrite=True)
        survey = cls.env["survey.survey"].create({"title": "Diagnostic"})
        cls.question = cls.env["survey.question"].create({
            "survey_id": survey.id, "title": "6.2", "question_type": "bf_signature",
            "constr_mandatory": True,
        })

    def test_errors_in_french(self):
        q = self.question.with_context(lang="fr_CA")
        self.assertEqual(q.validate_question(""), {q.id: "Veuillez signer dans la case."})
        self.assertEqual(q.validate_question({"image": data_uri(png_b64())}),
                         {q.id: "Veuillez inscrire votre nom."})

    def test_box_in_french(self):
        html = str(self.env["ir.qweb"].with_context(lang="fr_CA")._render(
            "bf_survey_sign.question_signature",
            {"question": self.question.with_context(lang="fr_CA"),
             "answer_lines": self.env["survey.user_input.line"]}))
        for term in ("Signez ici", "Dessiner", "Saisir", "Téléverser", "Manuscrit", "Effacer", "Nom complet"):
            self.assertIn(term, html)
        # The X of the signature line is not a term: it stays an X.
        self.assertIn(">X</span>", html)

    def test_pad_messages_reach_the_public_page(self):
        """The frontend loads JS translations only for the modules it lists."""
        self.assertIn("bf_survey_sign", self.env["ir.http"]._get_translation_frontend_modules_name())
