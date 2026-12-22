# -*- coding: utf-8 -*-
import base64
import pathlib
from unittest.mock import patch

from odoo.exceptions import UserError
from odoo.tests import tagged

from odoo.addons.account.tests.common import AccountTestInvoicingCommon
from odoo.addons.base.models.ir_mail_server import IrMailServer

DONNEES = base64.b64encode((pathlib.Path(__file__).parent / "data" / "books_fictif.zip").read_bytes())


@tagged("post_install", "-at_install")
class TestBooksImport(AccountTestInvoicingCommon):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.P = cls.env["res.partner"]
        # La sauvegarde est en CAD ; la société d'essai, en USD.
        cls.cad = cls.env.ref("base.CAD")
        cls.cad.active = True
        # Deux fiches qui se confondent une fois normalisées : « Ambigu Ltée »
        # ne doit être rattachée à aucune.
        cls.P.create([{"name": "Ambigu", "is_company": True},
                      {"name": "AMBIGU LTEE.", "is_company": True}])

    def _run(self, **vals):
        return self.env["bf.zoho.import"].create(dict(
            {"name": "books", "app": "books", "file": DONNEES, "filename": "books.zip"}, **vals))

    def _zoho(self, module, zid):
        lien = self.env["bf.zoho.link"].search([("app", "=", "books"), ("zoho_module", "=", module),
                                                ("zoho_id", "=", zid)])
        if not lien:
            return None
        return self.env[lien.res_model].browse(lien.res_id)

    def _messages(self, run):
        return " | ".join(run.line_ids.mapped("message"))

    def test_apercu_n_ecrit_rien(self):
        avant = self.env["account.move"].search_count([])
        run = self._run()
        self.assertTrue(run._execute("preview"), run.report_html)
        self.assertEqual(self.env["account.move"].search_count([]), avant)
        self.assertFalse(self.env["account.account"].search_count([("code", "=", "40000")]))
        self.assertIn("invoices", run.report_html)
        self.assertIn("Projets", run.report_html, "un classeur non repris doit être nommé")

    def test_import_en_brouillon(self):
        envois = []
        with patch.object(IrMailServer, "send_email", lambda *a, **k: envois.append(a)):
            run = self._run()
            self.assertTrue(run._execute("apply"), run.report_html)
        self.assertFalse(envois)
        msgs = self._messages(run)

        # Plan comptable : codes inventés séparés, type inconnu mis de côté.
        caisse = self._zoho("accounts", "77199000000015001")
        rembours = self._zoho("accounts", "77199000000025001")
        self.assertEqual((caisse.code, rembours.code), ("ZB15001", "ZB25001"))
        self.assertEqual(self._zoho("accounts", "77199000000051000").name, "Fournitures de bureau")
        self.assertIsNone(self._zoho("accounts", "77199000000099999"))
        self.assertIn("Weird Type", msgs)

        alpha = self._zoho("contacts", "77199000000100001")
        self.assertEqual(alpha.with_company(self.env.company).property_account_receivable_id.code, "11000")
        self.assertEqual(alpha.child_ids.mapped("email"), ["dany@client.example"])
        self.assertIsNone(self._zoho("contacts", "77199000000100003"))
        self.assertFalse(self.P.search_count([("name", "=", "Ambigu Ltée")]),
                         "un nom ambigu a créé une fiche")

        f1 = self._zoho("invoices", "F1")
        self.assertIsNotNone(f1, run.report_html)
        self.assertEqual((f1.state, f1.name, f1.partner_id), ("draft", "FAC-0001", alpha))
        self.assertAlmostEqual(f1.amount_total, 270.0)
        ajust = f1.invoice_line_ids.filtered(lambda l: l.price_unit == -10)
        self.assertEqual(ajust.account_id.code, "59000", "l'ajustement doit garder son compte")
        conseil = f1.invoice_line_ids.filtered(lambda l: l.quantity == 2)
        self.assertEqual(conseil.product_id, self._zoho("items", "77199000000200001"))
        self.assertEqual(conseil.tax_ids.amount, 15)
        self.assertEqual(self._zoho("invoices", "F2").state, "cancel")
        self.assertIsNone(self._zoho("invoices", "F3"), "pièce d'un tiers ambigu importée")
        self.assertIn("FAC-0003", msgs)
        f4 = self._zoho("invoices", "F4")
        self.assertFalse(f4.invoice_line_ids.tax_ids)
        self.assertIn("107.00 in Zoho Books", msgs)

        b1, b2 = self._zoho("bills", "B1"), self._zoho("bills", "B2")
        self.assertEqual((b1.state, b1.ref, b2.ref), ("draft", "FOURN-77", "FOURN-78"))
        self.assertEqual(b1.partner_id, b2.partner_id, "le fournisseur créé deux fois")
        self.assertAlmostEqual(b1.amount_total, 92.0)
        self.assertEqual(b1.invoice_line_ids.account_id.code, "51000")

        p1 = self._zoho("customer_payments", "P1")
        self.assertEqual((p1.state, p1.amount, p1.journal_id.default_account_id.code),
                         ("draft", 270.0, "10100"))
        self.assertIsNone(self._zoho("customer_payments", "P2"),
                          "un dépôt sur une dette envers l'employé a été rangé dans une banque")
        self.assertIn("not a bank or cash account", msgs)
        vp1 = self._zoho("vendor_payments", "VP1")
        self.assertEqual((vp1.journal_id.type, vp1.partner_id), ("cash", b2.partner_id))

        court, long_ = self._zoho("items", "77199000000200002"), self._zoho("items", "77199000000200003")
        self.assertNotEqual(court, long_, "deux articles au même SKU sur un seul produit")
        self.assertEqual((court.list_price, long_.list_price), (300.0, 600.0))

        # Deux contacts qui se confondent (nom normalisé, raison sociale) :
        # deux fiches, jamais une.
        self.assertNotEqual(self._zoho("contacts", "77199000000100004"), alpha)
        mtl, qc = self._zoho("contacts", "77199000000100005"), self._zoho("contacts", "77199000000100006")
        self.assertEqual((mtl.name, qc.name), ("Hydro Delta (Mtl)", "Hydro Delta (Qc)"))
        # Chacun sa facture « 1001 » (cellule numérique), et le paiement sans
        # identifiant de facture va à celle de SON fournisseur.
        b3, b4 = self._zoho("bills", "B3"), self._zoho("bills", "B4")
        self.assertEqual((b3.ref, b3.partner_id, b4.ref, b4.partner_id), ("1001", qc, "1001", mtl))
        vp2 = self._zoho("vendor_payments", "VP2")
        self.assertEqual(vp2.partner_id, qc)
        if "invoice_ids" in vp2._fields:
            self.assertEqual(vp2.invoice_ids, b3)
        vp3 = self._zoho("vendor_payments", "VP3")
        if "invoice_ids" in vp3._fields:
            self.assertFalse(vp3.invoice_ids, "un paiement a réglé une pièce qu'il ne désigne pas")
        self.assertIn("FOURN-78 is not imported", msgs)

        e1, e2 = self._zoho("expenses", "E1"), self._zoho("expenses", "E2")
        self.assertEqual(e1.state, "draft")
        self.assertEqual(sorted(e1.line_ids.mapped("balance")), [-40.0, 40.0])
        self.assertAlmostEqual(sum(e2.line_ids.filtered("tax_line_id").mapped("balance")), 15.0)
        self.assertAlmostEqual(sum(e2.line_ids.mapped("balance")), 0.0)
        jr = self._zoho("journals", "JR1")
        self.assertEqual((jr.state, len(jr.line_ids)), ("draft", 2))

    def test_comptabiliser_et_lettrer(self):
        run = self._run(books_post=True)
        self.assertTrue(run._execute("apply"), run.report_html)
        f1 = self._zoho("invoices", "F1")
        self.assertEqual((f1.state, f1.name), ("posted", "FAC-0001"))
        self.assertIn(f1.payment_state, ("paid", "in_payment"), self._messages(run))
        self.assertEqual(self._zoho("bills", "B1").state, "draft",
                         "une pièce que Books garde en brouillon a été comptabilisée")
        b2 = self._zoho("bills", "B2")
        self.assertEqual(b2.state, "posted")
        self.assertIn(b2.payment_state, ("paid", "in_payment"))
        self.assertEqual(self._zoho("journals", "JR1").state, "posted")
        b3, b4 = self._zoho("bills", "B3"), self._zoho("bills", "B4")
        self.assertIn(b3.payment_state, ("paid", "in_payment"), self._messages(run))
        self.assertEqual(b4.state, "draft", "une facture en attente d'approbation a été comptabilisée")
        self.assertIn("pending approval", self._messages(run))

    def test_seconde_passe_ne_cree_rien(self):
        self._run()._execute("apply")
        n = self.env["account.move"].search_count([])
        run2 = self._run()
        self.assertTrue(run2._execute("apply"), run2.report_html)
        self.assertEqual(self.env["account.move"].search_count([]), n)
        engine = run2._engine_class()(run2, run2._make_source(), apply=True)
        engine.run()
        for phase, c in engine.compteurs.items():
            self.assertFalse(c.get("created") or c.get("updated"), "%s : %s" % (phase, dict(c)))

    def test_adopte_les_pieces_de_septembre(self):
        # Une facture posée à la main, sans l'identifiant Books.
        alpha = self.P.create({"name": "Client Alpha inc.", "is_company": True})
        deja = self.env["account.move"].create({
            "move_type": "out_invoice", "partner_id": alpha.id, "name": "FAC-0001",
            "invoice_line_ids": [(0, 0, {"name": "x", "quantity": 1, "price_unit": 270})]})
        run = self._run()
        run._execute("apply")
        self.assertEqual(self._zoho("invoices", "F1"), deja)
        self.assertEqual(self.env["account.move"].search_count([("name", "=", "FAC-0001")]), 1)

    def test_numero_d_un_autre_fournisseur_n_est_pas_adopte(self):
        autre = self.P.create({"name": "Fournisseur Epsilon", "is_company": True})
        etrangere = self.env["account.move"].create({
            "move_type": "in_invoice", "partner_id": autre.id, "ref": "1001",
            "invoice_date": "2025-01-14",
            "invoice_line_ids": [(0, 0, {"name": "x", "quantity": 1, "price_unit": 100})]})
        run = self._run()
        run._execute("apply")
        self.assertNotIn(etrangere, (self._zoho("bills", "B3"), self._zoho("bills", "B4")))
        self.assertEqual(etrangere.partner_id, autre)

    def test_raison_sociale_du_crm_en_second_recours(self):
        crm = self.P.create({"name": "Hydro Delta", "is_company": True})
        self._run()._execute("apply")
        mtl, qc = self._zoho("contacts", "77199000000100005"), self._zoho("contacts", "77199000000100006")
        self.assertEqual(mtl, crm, "la société du CRM n'a pas été reprise")
        self.assertNotEqual(qc, crm, "deux contacts de Books fondus dans la même société")

    def test_edition_dans_odoo_survit_a_une_nouvelle_passe(self):
        self._run()._execute("apply")
        article = self._zoho("items", "77199000000200001")
        article.list_price = 125.0
        ventes = self._zoho("accounts", "77199000000040000")
        ventes.name = "Ventes de services"
        self._run()._execute("apply")
        self.assertEqual(article.list_price, 125.0, "la passe a écrasé une correction faite dans Odoo")
        self.assertEqual(ventes.name, "Ventes de services", "un compte renommé dans Odoo a été écrasé")

    def test_reglage_fige_pendant_la_passe(self):
        run = self._run()
        run.state = "running"
        with self.assertRaises(UserError):
            run.books_post = True

    def test_devise_inactive_met_de_cote(self):
        self.cad.active = False
        run = self._run()
        run._execute("apply")
        self.assertIsNone(self._zoho("invoices", "F1"))
        self.assertIn("Currency CAD is not active", self._messages(run))
