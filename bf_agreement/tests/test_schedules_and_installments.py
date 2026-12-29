"""Client legal name, high estimate, share of sales, payment
schedule, several schedules and the draft mark of the printed agreement."""

import io
from datetime import date
from unittest.mock import patch

from psycopg2 import IntegrityError

from odoo.exceptions import UserError, ValidationError
from odoo.tests import tagged
from odoo.tests.common import TransactionCase
from odoo.tools import mute_logger

from odoo.addons.base.models.ir_actions_report import IrActionsReport as BaseReport

from ..models.ir_actions_report import stamp_draft


def _pdf(pages=2, text="Corps de l'entente"):
    from reportlab.pdfgen import canvas

    buffer = io.BytesIO()
    sheet = canvas.Canvas(buffer, pagesize=(612, 792))
    for _n in range(pages):
        sheet.drawString(72, 700, text)
        sheet.showPage()
    sheet.save()
    return buffer.getvalue()


def _text(pdf_bytes):
    from odoo.tools.pdf import PdfFileReader

    reader = PdfFileReader(io.BytesIO(pdf_bytes), strict=False)
    return [page.extract_text() or "" for page in reader.pages]


class _SchedulesCase(TransactionCase):
    """Shared fixtures of the schedule and installment tests."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.env = cls.env(context=dict(cls.env.context, tracking_disable=True))
        if not cls.env["res.lang"]._lang_get("fr_CA"):
            cls.env["res.lang"]._activate_lang("fr_CA")
        cls.env["ir.module.module"]._load_module_terms(["bf_agreement"], ["fr_CA"])
        cls.partner = cls.env["res.partner"].create(
            {"name": "Studio Fictif <b>", "is_company": True, "city": "Montréal"}
        )
        Clause = cls.env["bf.agreement.clause"]
        cls.clause = Clause.create(
            {
                "name": "Parties",
                "code": "T-PARTIES",
                "lang": "fr_CA",
                "body_html": "<p>Entre {{client_legal_name}}.</p>",
            }
        )
        cls.merge_clause = Clause.create(
            {
                "name": "Prime",
                "code": "T-PRIME",
                "lang": "fr_CA",
                "body_html": "<p>{{client_legal_name}} ({{client_registry}}) verse "
                "{{revenue_share_percent}} pendant "
                "{{revenue_share_months_words}} mois.</p>",
            }
        )

    def _with_merge_clause(self, agreement):
        agreement.clause_line_ids = [
            (
                0,
                0,
                {
                    "clause_id": self.merge_clause.id,
                    "body_html": self.merge_clause.body_html,
                },
            )
        ]
        return agreement

    def _agreement(self, **vals):
        values = {
            "title": "Entente d'essai",
            "partner_id": self.partner.id,
            "lang": "fr_CA",
            "hourly_rate": 90,
            "clause_line_ids": [
                (
                    0,
                    0,
                    {"clause_id": self.clause.id, "body_html": self.clause.body_html},
                )
            ],
        }
        values.update(vals)
        return self.env["bf.agreement"].create(values)

    def _installments(self, agreement):
        Inst = self.env["bf.agreement.installment"]
        Inst.create(
            {
                "agreement_id": agreement.id,
                "sequence": 10,
                "date": date(2027, 1, 15),
                "amount": 1500,
                "name": "Premier",
            }
        )
        Inst.create(
            {
                "agreement_id": agreement.id,
                "sequence": 20,
                "date": date(2027, 2, 15),
                "amount": 1500,
            }
        )
        Inst.create(
            {
                "agreement_id": agreement.id,
                "sequence": 30,
                "date": date(2027, 3, 15),
                "is_balance": True,
            }
        )

    def _streams(self, agreement, report="bf_agreement.report_agreement"):
        original = _pdf(2)

        def fake(self_report, report_ref, data, res_ids=None):
            return {
                rid: {"stream": io.BytesIO(original), "attachment": None}
                for rid in res_ids
            }

        with patch.object(BaseReport, "_render_qweb_pdf_prepare_streams", fake):
            streams = self.env["ir.actions.report"]._render_qweb_pdf_prepare_streams(
                report, {}, res_ids=agreement.ids
            )
        return original, streams[agreement.id]["stream"].getvalue()


@tagged("post_install", "-at_install")
class TestAgreementSchedules(_SchedulesCase):
    # ── Client legal name ──────────────────────────────────────────────────
    def test_client_legal_name_falls_back_to_contact_then_name(self):
        agreement = self._agreement()
        self.assertEqual(agreement._client_legal_name(), "Studio Fictif <b>")
        if "legal_name" in self.partner._fields:
            self.partner.legal_name = "9999-0000 Québec inc."
            self.assertEqual(agreement._client_legal_name(), "9999-0000 Québec inc.")
        agreement.partner_legal_name = "Raison inscrite à l'entente"
        self.assertEqual(agreement._client_legal_name(), "Raison inscrite à l'entente")

    def test_parties_print_legal_and_trade_name_escaped(self):
        agreement = self._agreement(partner_legal_name="9999-0000 Québec inc.")
        client = str(agreement._report_parties()[1])
        self.assertIn("<strong>9999-0000 Québec inc.</strong>", client)
        self.assertIn("faisant affaire sous le nom de", client)
        self.assertIn("<strong>Studio Fictif &lt;b&gt;</strong>", client)
        self.assertNotIn("<b>", client.replace("<strong>", ""))

    def test_parties_without_legal_name_print_the_name_once(self):
        agreement = self._agreement()
        client = str(agreement._report_parties()[1])
        self.assertNotIn("faisant affaire", client)
        self.assertEqual(client.count("Studio Fictif"), 1)

    def test_send_freezes_the_client_legal_name(self):
        agreement = self._agreement()
        agreement.action_send()
        self.assertEqual(agreement.partner_legal_name, "Studio Fictif <b>")
        self.partner.name = "Nouveau nom"
        self.assertEqual(agreement._client_legal_name(), "Studio Fictif <b>")
        with self.assertRaises(UserError):
            agreement.partner_legal_name = "Autre"

    def test_merge_values_carry_the_new_fields(self):
        self.partner.company_registry = "1234567890"
        agreement = self._with_merge_clause(
            self._agreement(partner_legal_name="9999-0000 Québec inc.")
        )
        values = agreement._merge_values()
        self.assertEqual(values["client_legal_name"], "9999-0000 Québec inc.")
        self.assertEqual(values["client_registry"], "1234567890")
        self.assertIn("company_registry", values)
        self.assertEqual(values["revenue_share_percent"], "")
        self.assertIn("revenue_share_percent", agreement._unresolved_fields())
        with self.assertRaises(UserError):
            agreement.action_send()

    # ── Share of sales ─────────────────────────────────────────────────────
    def test_share_of_sales_stays_out_of_the_totals(self):
        self.partner.company_registry = "1234567890"
        agreement = self._agreement(
            volet_ids=[
                (
                    0,
                    0,
                    {
                        "name": "Mise en place",
                        "kind": "capped",
                        "hours": 40,
                        "hours_cap": 70,
                        "rate": 90,
                    },
                ),
                (
                    0,
                    0,
                    {
                        "name": "Prime",
                        "kind": "revenue_share",
                        "share_percent": 8,
                        "share_months": 18,
                        "rate": 90,
                        "hours": 5,
                    },
                ),
            ]
        )
        share = agreement.volet_ids.filtered(lambda v: v.kind == "revenue_share")
        self.assertEqual((share.amount_min, share.amount_max), (0.0, 0.0))
        self.assertEqual((agreement.amount_min, agreement.amount_max), (3600.0, 6300.0))
        self.assertEqual(
            share._billing_label(), "8\u00a0% des ventes nettes, pendant 18 mois"
        )
        values = agreement._merge_values()
        self.assertEqual(values["revenue_share_percent"], "8\u00a0%")
        self.assertEqual(values["revenue_share_months"], "18")
        self.assertIn("(18)", values["revenue_share_months_words"])
        self._with_merge_clause(agreement)
        self.assertEqual(agreement._unresolved_fields(), [])

    def test_share_percent_is_bounded(self):
        agreement = self._agreement()
        with (
            mute_logger("odoo.sql_db"),
            self.assertRaises(IntegrityError),
            self.cr.savepoint(),
        ):
            self.env["bf.agreement.volet"].create(
                {
                    "agreement_id": agreement.id,
                    "name": "Trop",
                    "kind": "revenue_share",
                    "share_percent": 120,
                }
            )

    # ── High estimate ──────────────────────────────────────────────────────
    def test_high_estimate_sits_between_estimate_and_cap(self):
        agreement = self._agreement()
        Volet = self.env["bf.agreement.volet"]
        base = {
            "agreement_id": agreement.id,
            "name": "A1",
            "kind": "capped",
            "hours": 40,
            "hours_cap": 70,
            "rate": 90,
        }
        ok = Volet.create(dict(base, hours_high=60))
        self.assertEqual(ok.hours_high, 60)
        self.assertEqual(Volet.create(dict(base, hours_high=0)).hours_high, 0)
        with self.assertRaises(ValidationError):
            Volet.create(dict(base, hours_high=35))
        with self.assertRaises(ValidationError):
            Volet.create(dict(base, hours_high=90))
        # No cap (hourly): only the lower bound holds.
        self.assertTrue(
            Volet.create(dict(base, kind="hourly", hours_cap=0, hours_high=500))
        )

    # ── Payment schedule ───────────────────────────────────────────────────

    def test_installments_freeze_with_the_agreement(self):
        agreement = self._agreement()
        self._installments(agreement)
        agreement.action_send()
        with self.assertRaises(UserError):
            agreement.installment_ids[0].amount = 1
        with self.assertRaises(UserError):
            agreement.installment_ids[0].unlink()
        with self.assertRaises(UserError):
            self.env["bf.agreement.installment"].create(
                {"agreement_id": agreement.id, "date": date(2027, 4, 1), "amount": 5}
            )

    def test_installments_arm_one_activity_each_once(self):
        agreement = self._agreement(user_id=self.env.user.id)
        self._installments(agreement)
        agreement.action_send()
        agreement.action_mark_signed()
        agreement.action_activate()
        acts = agreement.activity_ids.filtered(
            lambda a: (
                agreement.name in (a.summary or "")
                and a.date_deadline
                in (date(2027, 1, 15), date(2027, 2, 15), date(2027, 3, 15))
            )
        )
        self.assertEqual(
            sorted(acts.mapped("date_deadline")),
            [date(2027, 1, 15), date(2027, 2, 15), date(2027, 3, 15)],
        )
        agreement._arm_obligations()
        self.assertEqual(
            len(
                agreement.activity_ids.filtered(
                    lambda a: (
                        a in acts or a.date_deadline in acts.mapped("date_deadline")
                    )
                )
            ),
            3,
        )
        labels = [i._amount_label() for i in agreement.installment_ids]
        self.assertEqual(labels[2], "Solde")
        self.assertIn("1", labels[0])

    # ── Schedules ──────────────────────────────────────────────────────────
    def test_schedules_split_the_scope_lines(self):
        agreement = self._agreement(
            volet_ids=[
                (0, 0, {"name": "Sans annexe", "kind": "fixed", "fixed_price": 100}),
                (
                    0,
                    0,
                    {"name": "Deuxième projet", "kind": "fixed", "fixed_price": 200},
                ),
            ]
        )
        Sched = self.env["bf.agreement.schedule"]
        a = Sched.create(
            {
                "agreement_id": agreement.id,
                "sequence": 10,
                "letter": "A",
                "title": "Projet 1",
            }
        )
        d = Sched.create(
            {
                "agreement_id": agreement.id,
                "sequence": 20,
                "letter": "D",
                "title": "Projet 2",
            }
        )
        b = Sched.create(
            {
                "agreement_id": agreement.id,
                "sequence": 30,
                "letter": "B",
                "title": "Intégration",
                "content": "pending",
            }
        )
        second = agreement.volet_ids.filtered(lambda v: v.name == "Deuxième projet")
        second.schedule_id = d
        self.assertEqual(a._report_volets().mapped("name"), ["Sans annexe"])
        self.assertEqual(d._report_volets(), second)
        self.assertFalse(b._report_volets())
        self.assertEqual(b._report_heading(), "Annexe B : Intégration")
        with (
            mute_logger("odoo.sql_db"),
            self.assertRaises(IntegrityError),
            self.cr.savepoint(),
        ):
            Sched.create(
                {"agreement_id": agreement.id, "letter": "A", "title": "Doublon"}
            )

    def test_a_line_cannot_print_in_another_agreements_schedule(self):
        mine, other = self._agreement(), self._agreement()
        foreign = self.env["bf.agreement.schedule"].create(
            {"agreement_id": other.id, "letter": "A", "title": "Autre"}
        )
        with self.assertRaises(ValidationError):
            self.env["bf.agreement.volet"].create(
                {"agreement_id": mine.id, "name": "X", "schedule_id": foreign.id}
            )

    def test_schedules_freeze_with_the_agreement(self):
        agreement = self._agreement()
        sched = self.env["bf.agreement.schedule"].create(
            {"agreement_id": agreement.id, "letter": "A", "title": "Projet"}
        )
        agreement.action_send()
        with self.assertRaises(UserError):
            sched.title = "Autre"
        with self.assertRaises(UserError):
            self.env["bf.agreement.schedule"].create(
                {"agreement_id": agreement.id, "letter": "B", "title": "Ajout"}
            )

    def test_report_prints_schedules_installments_and_legal_name(self):
        agreement = self._agreement(
            partner_legal_name="9999-0000 Québec inc.",
            volet_ids=[
                (
                    0,
                    0,
                    {
                        "name": "Mise en place",
                        "kind": "capped",
                        "hours": 40,
                        "hours_high": 60,
                        "hours_cap": 70,
                        "rate": 90,
                    },
                ),
                (
                    0,
                    0,
                    {
                        "name": "Prime",
                        "kind": "revenue_share",
                        "share_percent": 8,
                        "share_months": 18,
                    },
                ),
            ],
        )
        self._installments(agreement)
        Sched = self.env["bf.agreement.schedule"]
        Sched.create(
            {
                "agreement_id": agreement.id,
                "sequence": 10,
                "letter": "A",
                "title": "Projet",
            }
        )
        Sched.create(
            {
                "agreement_id": agreement.id,
                "sequence": 20,
                "letter": "B",
                "title": "Intégration",
                "content": "pending",
            }
        )
        Sched.create(
            {
                "agreement_id": agreement.id,
                "sequence": 30,
                "letter": "C",
                "title": "Évaluation",
                "content": "separate",
            }
        )
        html = (
            self.env["ir.actions.report"]
            ._render_qweb_html("bf_agreement.report_agreement", agreement.ids)[0]
            .decode()
        )
        for expected in (
            "Annexe A : Projet",
            "Annexe B : Intégration",
            "À venir par avenant.",
            "Annexe C : Évaluation",
            "Document distinct",
            "Échéancier des versements",
            "Solde",
            "8\u00a0% des ventes nettes",
            "40",
            "60",
            "9999-0000 Québec inc.",
        ):
            self.assertIn(expected, html)
        self.assertLess(html.index("Annexe A"), html.index("Échéancier des versements"))
        self.assertLess(html.index("Échéancier des versements"), html.index("Annexe B"))
        # Only capped lines: the total row prints no « 0 » fixed-fee hours.
        foot = html[html.index("<tfoot") : html.index("</tfoot>")]
        self.assertNotIn(">0<", foot.replace(" ", "").replace("\n", ""))

    def test_report_without_schedules_keeps_a_single_schedule_a(self):
        agreement = self._agreement(
            volet_ids=[(0, 0, {"name": "Forfait", "kind": "fixed", "fixed_price": 500})]
        )
        self._installments(agreement)
        html = (
            self.env["ir.actions.report"]
            ._render_qweb_html("bf_agreement.report_agreement", agreement.ids)[0]
            .decode()
        )
        self.assertIn("Annexe A : portée, honoraires et heures", html)
        self.assertIn("Échéancier des versements", html)

    # ── Draft mark ─────────────────────────────────────────────────────────
    def test_stamp_draft_marks_every_page(self):
        stamped = stamp_draft(_pdf(3), "PROJET : non valide pour signature")
        pages = _text(stamped)
        self.assertEqual(len(pages), 3)
        for page in pages:
            self.assertIn("non valide pour signature", page)
            self.assertIn("Corps de l'entente", page)

    def test_a_draft_is_marked_in_its_language(self):
        original, out = self._streams(self._agreement())
        self.assertNotEqual(original, out)
        self.assertIn("PROJET : non valide pour signature", _text(out)[0])

    def test_a_sent_agreement_is_never_marked(self):
        agreement = self._agreement()
        agreement.action_send()
        original, out = self._streams(agreement)
        self.assertEqual(original, out)

    def test_other_reports_are_left_alone(self):
        agreement = self._agreement()
        original, out = self._streams(agreement, report="base.report_irmodulereference")
        self.assertEqual(original, out)


@tagged("post_install", "-at_install")
class TestAgreementSchedulesEdgeCases(_SchedulesCase):
    """Edge cases: copies, constraints, fallbacks and frozen names."""

    def _sched(self, agreement, letter, content="scope", seq=10):
        return self.env["bf.agreement.schedule"].create(
            {
                "agreement_id": agreement.id,
                "letter": letter,
                "title": f"Annexe {letter}",
                "content": content,
                "sequence": seq,
            }
        )

    def test_copy_keeps_lines_in_their_schedule(self):
        agreement = self._agreement()
        a, b = self._sched(agreement, "A"), self._sched(agreement, "B", seq=20)
        Volet = self.env["bf.agreement.volet"]
        Volet.create(
            {
                "agreement_id": agreement.id,
                "name": "L1",
                "schedule_id": a.id,
                "sequence": 1,
            }
        )
        Volet.create(
            {
                "agreement_id": agreement.id,
                "name": "L2",
                "schedule_id": b.id,
                "sequence": 2,
            }
        )
        copy = agreement.copy()
        self.assertEqual(
            [(v.name, v.schedule_id.letter) for v in copy.volet_ids.sorted("sequence")],
            [("L1", "A"), ("L2", "B")],
        )
        self.assertEqual(copy.volet_ids.schedule_id.agreement_id, copy)

    def test_only_a_scope_schedule_takes_lines(self):
        agreement = self._agreement()
        text = self._sched(agreement, "B", "text")
        with self.assertRaises(ValidationError):
            self.env["bf.agreement.volet"].create(
                {"agreement_id": agreement.id, "name": "X", "schedule_id": text.id}
            )
        scope = self._sched(agreement, "A")
        self.env["bf.agreement.volet"].create(
            {"agreement_id": agreement.id, "name": "Y", "schedule_id": scope.id}
        )
        with self.assertRaises(ValidationError):
            scope.content = "pending"

    def test_lines_print_without_a_scope_schedule(self):
        agreement = self._agreement(
            volet_ids=[
                (0, 0, {"name": "Forfait unique", "kind": "fixed", "fixed_price": 500})
            ]
        )
        self._sched(agreement, "B", "text")
        html = (
            self.env["ir.actions.report"]
            ._render_qweb_html("bf_agreement.report_agreement", agreement.ids)[0]
            .decode()
        )
        self.assertIn("Forfait unique", html)
        self.assertIn("Portée, honoraires et heures", html)

    def test_schedule_has_a_readable_name(self):
        agreement = self._agreement()
        sched = self._sched(agreement, "C")
        sched.title = "Évaluation"
        self.assertIn("C", sched.display_name)
        self.assertIn("Évaluation", sched.display_name)
        Sched = self.env["bf.agreement.schedule"]
        self.assertIn(sched.id, [r[0] for r in Sched.name_search("Évalu")])
        self.assertNotIn(sched.id, [r[0] for r in Sched.name_search("Rien de tel")])

    def test_trade_name_is_frozen_with_the_legal_name(self):
        agreement = self._agreement()
        agreement.action_send()
        self.partner.name = "Studio Renommé inc."
        client = str(agreement._report_parties()[1])
        self.assertNotIn("faisant affaire", client)
        self.assertIn("Studio Fictif", client)
        self.assertEqual(agreement._merge_values()["client"], "Studio Fictif <b>")

    def test_back_to_draft_follows_the_contact_again(self):
        agreement = self._agreement()
        agreement.action_send()
        agreement.action_reset_draft()
        self.assertFalse(agreement.partner_legal_name)
        self.assertFalse(agreement.partner_trade_name)
        typed = self._agreement(partner_legal_name="Raison tapée")
        typed.action_send()
        typed.action_reset_draft()
        self.assertEqual(typed.partner_legal_name, "Raison tapée")

    def test_migration_freezes_names_of_sent_agreements_only(self):
        import importlib.util
        import os

        here = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        path = os.path.join(here, "migrations", "18.0.1.3.0", "post-migrate.py")
        spec = importlib.util.spec_from_file_location("bf_agreement_mig_1_3_0", path)
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        draft, sent = self._agreement(), self._agreement()
        sent.action_send()
        self.env.cr.execute(
            "UPDATE bf_agreement SET partner_legal_name = NULL,"
            " partner_trade_name = NULL WHERE id IN %s",
            [(draft.id, sent.id)],
        )
        module.migrate(self.env.cr, "18.0.1.2.0")
        self.env.invalidate_all()
        self.assertEqual(sent.partner_legal_name, "Studio Fictif <b>")
        self.assertEqual(sent.partner_trade_name, "Studio Fictif <b>")
        self.assertFalse(draft.partner_legal_name)

    def test_share_percent_reads_the_same_everywhere(self):
        agreement = self._agreement(
            volet_ids=[
                (
                    0,
                    0,
                    {"name": "Prime", "kind": "revenue_share", "share_percent": 12.5},
                )
            ]
        )
        share = agreement.volet_ids
        self.assertEqual(
            agreement._merge_values()["revenue_share_percent"], "12,50\u00a0%"
        )
        self.assertTrue(share._billing_label().startswith("12,50\u00a0%"))

    def test_high_estimate_of_another_kind_is_ignored(self):
        agreement = self._agreement()
        line = self.env["bf.agreement.volet"].create(
            {
                "agreement_id": agreement.id,
                "name": "A",
                "kind": "capped",
                "hours": 10,
                "hours_cap": 30,
                "hours_high": 20,
                "rate": 1,
            }
        )
        line.kind = "fixed"
        self.assertEqual(line._printed_hours_high(), 0.0)
        line.write({"kind": "hourly", "hours_high": 50})
        self.assertEqual(line._printed_hours_high(), 50)

    def test_a_balance_has_no_amount(self):
        agreement = self._agreement()
        Inst = self.env["bf.agreement.installment"]
        bal = Inst.create(
            {
                "agreement_id": agreement.id,
                "date": date(2027, 3, 1),
                "is_balance": True,
                "amount": 500,
            }
        )
        self.assertEqual(bal.amount, 0.0)
        bal.amount = 300
        self.assertEqual(bal.amount, 0.0)
        bal.write({"is_balance": False, "amount": 300})
        self.assertEqual(bal.amount, 300)

    def test_a_failed_mark_still_prints(self):
        agreement = self._agreement()
        with (
            patch(
                "odoo.addons.bf_agreement.models.ir_actions_report.stamp_draft",
                side_effect=ValueError("PDF illisible"),
            ),
            mute_logger("odoo.addons.bf_agreement.models.ir_actions_report"),
        ):
            original, out = self._streams(agreement)
        self.assertEqual(original, out)
