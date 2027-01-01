"""Le fil d'une demande de signature, tel qu'on le lit.

Deux défauts de lecture :

* « Vérifier l'intégrité » postait une chaîne simple ; Odoo 18 l'échappe, et
  le fil montrait « <strong>Intégrité confirmée</strong><br/>… » en clair ;
* la colonne « Created on » de la liste restait en anglais.

« Public user » au fil ne vient pas de bf_sign : c'est `bf_mail_company_voice`
qui fait parler l'entreprise à la place de l'usager public.

Le verdict se lit sur le corps STOCKÉ et sur `author_id`, pas sur un rendu.
"""
import base64
from unittest.mock import patch

from odoo.tests import TransactionCase, tagged

from .common import BaseNeuve
from .test_bf_sign import TestBfSign


@tagged("post_install", "-at_install", "bf_sign")
class TestFil(BaseNeuve, TransactionCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.Request = cls.env["bf.sign.request"]
        cls.Signer = cls.env["bf.sign.signer"]
        cls.pdf_bytes = TestBfSign._make_pdf()
        cls.png_b64 = base64.b64encode(TestBfSign._make_png()).decode()
        cls.public = cls.env.ref("base.public_user")
        cls.public_partner = cls.public.partner_id

    # ── outils ───────────────────────────────────────────────────────────────
    def _flush(self):
        """Le suivi des champs ne s'écrit qu'au commit (précommit)."""
        self.env.flush_all()
        self.env.cr.precommit.run()

    def _mock_cert(self):
        return patch.object(
            type(self.env["ir.actions.report"]), "_render_qweb_pdf",
            return_value=(TestBfSign._make_pdf(), "pdf"))

    def _demande(self, signataires=("signataire.essai@example.com",)):
        req = self.Request.create({
            "document_file": base64.b64encode(self.pdf_bytes),
            "document_filename": "entente.pdf",
            "title": "Entente essai",
        })
        for i, adresse in enumerate(signataires):
            self.Signer.create({
                "request_id": req.id, "name": f"Signataire {i}",
                "email": adresse, "sequence": 10 + i})
        req.action_send()
        self._flush()
        return req

    def _comme_public(self, req):
        return req.with_user(self.public).sudo()

    def _messages_depuis(self, req, avant):
        return self.env["mail.message"].sudo().search([
            ("model", "=", req._name), ("res_id", "=", req.id),
            ("id", "not in", avant)])

    def _ids(self, req):
        return self.env["mail.message"].sudo().search([
            ("model", "=", req._name), ("res_id", "=", req.id)]).ids

    def _signer_publiquement(self, req):
        pub = self._comme_public(req)
        with self._mock_cert():
            for signer in pub.signer_ids:
                pub.register_signer_signature(
                    signer, self.png_b64, False, True,
                    ip="203.0.113.9", user_agent="qa-essai")
        self._flush()

    # ── 1. le constat d'intégrité ────────────────────────────────────────────
    def test_constat_d_integrite_en_vrai_html(self):
        req = self._demande()
        self._signer_publiquement(req)
        self.assertEqual(req.state, "signed")
        avant = self._ids(req)
        req.action_verify_integrity()
        constat = self._messages_depuis(req, avant)
        self.assertEqual(len(constat), 1)
        corps = str(constat.body)
        self.assertNotIn("&lt;", corps, "le constat ne doit pas être échappé")
        self.assertIn("<strong>Intégrité confirmée</strong>", corps)
        self.assertGreaterEqual(corps.count("<br>") + corps.count("<br/>"), 3)
        self.assertIn("Chaîne du journal : intacte", corps)

    def test_constat_echappe_ce_qu_il_cite(self):
        """Markup ne doit pas rendre vivant ce qu'une ligne pourrait porter."""
        req = self._demande()
        self._signer_publiquement(req)
        avant = self._ids(req)
        with patch.object(type(req), "_verify_integrity", return_value={
                "chain_ok": True, "content_ok": True, "tsa_ok": None,
                "seal_ok": None}), \
                patch("odoo.addons.bf_sign.models.bf_sign_request._",
                      side_effect=lambda s, *a, **k: (
                          "<img src=x>" + s if s.startswith("Chaîne") else s)):
            req.action_verify_integrity()
        corps = str(self._messages_depuis(req, avant).body)
        self.assertNotIn("<img", corps)
        self.assertIn("&lt;img src=x&gt;", corps)

    # ── 2. l'auteur d'une page publique : l'entreprise ──────────────────────
    def test_la_page_publique_parle_au_nom_de_l_entreprise(self):
        """Une action d'une page publique parle au nom de
        l'entreprise, par `bf_mail_company_voice`, qui n'agit que si bf_sign
        ne fixe pas lui-même un autre auteur. Mesuré sur l'auteur STOCKÉ."""
        voix = self.env["ir.module.module"].sudo().search([
            ("name", "=", "bf_mail_company_voice"), ("state", "=", "installed")])
        if not voix:
            self.skipTest(
                "bf_mail_company_voice absent : rien ne remplace l'usager public")
        req = self._demande()
        avant = self._ids(req)
        self._signer_publiquement(req)
        self.assertEqual(req.state, "signed")
        nouveaux = self._messages_depuis(req, avant)
        self.assertTrue(nouveaux, "la signature écrit au fil")
        self.assertFalse(
            nouveaux.filtered(lambda m: m.author_id == self.public_partner),
            "aucun message signé « Public user »")
        self.assertEqual(nouveaux.author_id, req.company_id.partner_id)

    # ── 3. le libellé de colonne ─────────────────────────────────────────────
    def test_colonne_cree_le_en_francais(self):
        vue = self.env.ref("bf_sign.view_bf_sign_request_list")
        arch = self.env["bf.sign.request"].get_view(vue.id, "list")["arch"]
        self.assertIn('name="create_date"', arch)
        self.assertIn('string="Créé le"', arch)
        self.assertNotIn("Created on", arch)
