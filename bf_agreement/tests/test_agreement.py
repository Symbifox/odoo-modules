from datetime import date

from odoo.exceptions import AccessError, UserError
from odoo.tests import tagged
from odoo.tests.common import TransactionCase


@tagged("post_install", "-at_install")
class TestAgreement(TransactionCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.env = cls.env(context=dict(cls.env.context, tracking_disable=True))
        if not cls.env["res.lang"]._lang_get("fr_CA"):
            cls.env["res.lang"]._activate_lang("fr_CA")
        # On a database where French arrived after the module, the terms of
        # the report are not loaded yet: load them, never overwriting.
        cls.env["ir.module.module"]._load_module_terms(["bf_agreement"], ["fr_CA"])
        cls.partner = cls.env["res.partner"].create(
            {
                "name": "Association Exemple <script>",
                "is_company": True,
                "street": "1 rue Fictive",
                "city": "Montréal",
                "zip": "H0H 0H0",
            }
        )
        cls.signatory = cls.env["res.partner"].create(
            {
                "name": "Personne Fictive",
                "parent_id": cls.partner.id,
                "function": "coordonnatrice",
            }
        )
        cls.project = cls.env["project.project"].create(
            {
                "name": "Essai entente",
                "partner_id": cls.partner.id,
            }
        )
        Clause = cls.env["bf.agreement.clause"]
        cls.c_parties = Clause.create(
            {
                "name": "Parties",
                "code": "T-01",
                "lang": "fr_CA",
                "heading": "1.1 Parties.",
                "body_html": "<p>La présente lie {{client}}, "
                "représentée par {{client_signatory}}.</p>",
            }
        )
        cls.c_notice = Clause.create(
            {
                "name": "Résiliation",
                "code": "T-10",
                "lang": "fr_CA",
                "category": "term",
                "heading": "10.2 Résiliation.",
                "body_html": "<p>Préavis écrit de {{notice_days_words}} "
                "jours ouvrables.</p>",
            }
        )
        cls.c_cap = Clause.create(
            {
                "name": "Plafond",
                "code": "T-09",
                "lang": "fr_CA",
                "category": "risk",
                "heading": "9.5 Plafond de responsabilité.",
                "body_html": "<p>Limitée aux honoraires des "
                "{{liability_cap_months_words}} derniers mois.</p>",
            }
        )
        cls.type = cls.env["bf.agreement.type"].create(
            {
                "name": "Services professionnels",
                "lang": "fr_CA",
                "line_ids": [
                    (
                        0,
                        0,
                        {
                            "sequence": 1,
                            "clause_id": cls.c_parties.id,
                            "required": True,
                        },
                    ),
                    (0, 0, {"sequence": 2, "clause_id": cls.c_notice.id}),
                    (0, 0, {"sequence": 3, "clause_id": cls.c_cap.id}),
                ],
            }
        )

    def _agreement(self, **vals):
        base = {
            "title": "Entente d'essai",
            "partner_id": self.partner.id,
            "partner_signatory_id": self.signatory.id,
            "type_id": self.type.id,
            "lang": "fr_CA",
            "project_id": self.project.id,
            "notice_days": 10,
            "liability_cap_months": 6,
            "hourly_rate": 100,
        }
        base.update(vals)
        agreement = self.env["bf.agreement"].create(base)
        agreement.action_load_type_clauses()
        return agreement

    # ── Reference and merge fields ──────────────────────────────────────────
    def test_reference_from_sequence(self):
        agreement = self._agreement()
        self.assertTrue(agreement.name.startswith("AGR-"), agreement.name)

    def test_merge_fields_words_and_escaping(self):
        agreement = self._agreement(notice_days=15)
        rendered = {
            l.clause_id.code: str(l.rendered_html) for l in agreement.clause_line_ids
        }
        self.assertIn("quinze (15) jours ouvrables", rendered["T-10"])
        self.assertIn("six (6) derniers mois", rendered["T-09"])
        # A client name is data, never markup.
        self.assertIn("Association Exemple &lt;script&gt;", rendered["T-01"])
        self.assertNotIn("<script>", rendered["T-01"])
        self.assertIn("Personne Fictive", rendered["T-01"])

    def test_unknown_merge_field_stays_visible(self):
        agreement = self._agreement()
        line = agreement.clause_line_ids[0]
        line.body_html = "<p>Selon {{champ_inconnu}}.</p>"
        self.assertIn("{{champ_inconnu}}", str(line.rendered_html))
        self.assertIn("champ_inconnu", agreement._unresolved_fields())

    # ── Deviations ──────────────────────────────────────────────────────────
    def test_deviation_flag(self):
        agreement = self._agreement()
        notice = agreement.clause_line_ids.filtered(
            lambda l: l.clause_id == self.c_notice
        )
        self.assertFalse(notice.is_overridden)
        self.assertEqual(agreement.overridden_count, 0)
        # Markup and spacing alone are not a deviation.
        notice.body_html = (
            "<p>Préavis écrit de   {{notice_days_words}}\njours ouvrables.</p>"
        )
        self.assertFalse(notice.is_overridden)
        notice.body_html = "<p>Préavis écrit de {{notice_days_words}} jours civils.</p>"
        self.assertTrue(notice.is_overridden)
        self.assertEqual(agreement.overridden_count, 1)
        notice.action_restore_catalogue_text()
        self.assertFalse(notice.is_overridden)

    def test_clause_written_for_the_agreement_is_a_deviation(self):
        agreement = self._agreement()
        self.env["bf.agreement.clause.line"].create(
            {
                "agreement_id": agreement.id,
                "heading": "12.9 Particulier.",
                "body_html": "<p>Clause propre à ce mandat.</p>",
            }
        )
        self.assertEqual(agreement.overridden_count, 1)

    def test_catalogue_edit_does_not_rewrite_agreements(self):
        agreement = self._agreement()
        self.c_notice.body_html = "<p>Nouveau texte maison.</p>"
        notice = agreement.clause_line_ids.filtered(
            lambda l: l.clause_id == self.c_notice
        )
        self.assertIn("jours ouvrables", str(notice.body_html))
        self.assertFalse(notice.is_overridden)

    def test_required_clause_cannot_be_removed_but_reload_replaces_it(self):
        agreement = self._agreement()
        parties = agreement.clause_line_ids.filtered("required")
        with self.assertRaises(UserError):
            parties.unlink()
        agreement.action_load_type_clauses()
        self.assertEqual(len(agreement.clause_line_ids), 3)

    # ── Lock after sending ──────────────────────────────────────────────────
    def test_locked_once_sent(self):
        agreement = self._agreement()
        self.env["bf.agreement.volet"].create(
            {
                "agreement_id": agreement.id,
                "name": "Forfait",
                "kind": "fixed",
                "hours": 10,
                "rate": 100,
            }
        )
        agreement.action_send()
        self.assertEqual(agreement.state, "sent")
        with self.assertRaises(UserError):
            agreement.notice_days = 30
        with self.assertRaises(UserError):
            agreement.clause_line_ids[0].body_html = "<p>Changé après envoi.</p>"
        with self.assertRaises(UserError):
            agreement.volet_ids.hours = 20
        with self.assertRaises(UserError):
            self.env["bf.agreement.volet"].create(
                {"agreement_id": agreement.id, "name": "Ajout", "hours": 1}
            )
        with self.assertRaises(UserError):
            agreement.volet_ids.unlink()
        # The mandate lives on: risks, notes and lifecycle dates stay writable.
        agreement.write(
            {"note": "<p>Suivi</p>", "date_service_start": date(2027, 3, 15)}
        )
        self.env["bf.agreement.risk"].create(
            {"agreement_id": agreement.id, "name": "Accès tardif"}
        )
        self.assertEqual(agreement.risk_count, 1)

    def test_back_to_draft_unlocks(self):
        agreement = self._agreement()
        agreement.action_send()
        agreement.action_reset_draft()
        agreement.notice_days = 15
        self.assertEqual(agreement.notice_days, 15)

    def test_send_refuses_empty_merge_values(self):
        agreement = self._agreement(partner_signatory_id=False)
        with self.assertRaises(UserError) as err:
            agreement.action_send()
        self.assertIn("client_signatory", str(err.exception))
        self.assertEqual(agreement.state, "draft")

    def test_send_refuses_nothing_to_send(self):
        agreement = self.env["bf.agreement"].create(
            {"title": "Vide", "partner_id": self.partner.id}
        )
        with self.assertRaises(UserError):
            agreement.action_send()

    def test_prepared_pdf_is_enough_to_send(self):
        agreement = self.env["bf.agreement"].create(
            {
                "title": "PDF préparé",
                "partner_id": self.partner.id,
                "document_file": "JVBERi0xLjQK",
                "document_filename": "entente.pdf",
            }
        )
        agreement.action_send()
        self.assertEqual(agreement.state, "sent")

    # ── State machine ───────────────────────────────────────────────────────
    def test_state_machine_guards(self):
        agreement = self._agreement()
        for action in ("action_mark_signed", "action_activate", "action_close"):
            with self.assertRaises(UserError):
                getattr(agreement, action)()
        agreement.action_send()
        agreement.action_mark_signed()
        self.assertTrue(agreement.date_signed)
        with self.assertRaises(UserError):
            agreement.action_cancel()
        with self.assertRaises(UserError):
            agreement.action_reset_draft()
        with self.assertRaises(UserError):
            agreement.unlink()

    # ── Scope lines and totals ──────────────────────────────────────────────
    def test_totals_fixed_and_capped(self):
        """Fixed fee, two capped mandates and a recurring service, all
        discounted: firm hours, hours with caps, and the amount range."""
        agreement = self._agreement()
        Volet = self.env["bf.agreement.volet"]
        common = {"agreement_id": agreement.id, "rate": 100, "discount": 20}
        Volet.create(dict(common, name="Formule", kind="fixed", hours=12))
        Volet.create(dict(common, name="Mandat A", kind="capped", hours=3, hours_cap=5))
        Volet.create(dict(common, name="Mandat B", kind="capped", hours=6, hours_cap=9))
        Volet.create(
            dict(common, name="Service", kind="recurring", fixed_price=300, rate=0)
        )
        self.assertEqual(agreement.total_hours_firm, 12)
        self.assertEqual(agreement.total_hours_cap, 26)
        self.assertAlmostEqual(agreement.amount_min, 960 + 240 + 480 + 240)
        self.assertAlmostEqual(agreement.amount_max, 960 + 400 + 720 + 240)

    # ── Obligations ─────────────────────────────────────────────────────────
    def _signed(self, **vals):
        agreement = self._agreement(**vals)
        self.env["bf.agreement.volet"].create(
            {
                "agreement_id": agreement.id,
                "name": "Formule",
                "kind": "fixed",
                "hours": 10,
                "rate": 100,
            }
        )
        self.env["bf.agreement.volet"].create(
            {
                "agreement_id": agreement.id,
                "name": "Mandat",
                "kind": "capped",
                "hours": 6,
                "hours_cap": 8,
                "rate": 100,
            }
        )
        agreement.action_send()
        agreement.action_mark_signed()
        return agreement

    def test_activation_arms_obligations_once(self):
        agreement = self._signed(
            invoice_on_service_start=True, timesheet_transmission="monthly"
        )
        agreement.date_service_start = date(2027, 3, 15)
        self.assertEqual(agreement.date_end, date(2028, 3, 15))
        agreement.action_activate()
        deadlines = sorted(agreement.activity_ids.mapped("date_deadline"))
        # Invoice at go-live, timesheets at month end, renewal a month before
        # the 30-day notice deadline.
        self.assertEqual(
            deadlines, [date(2027, 3, 15), date(2027, 3, 31), date(2028, 1, 14)]
        )
        self.assertTrue(agreement.obligations_armed)
        agreement._arm_obligations()
        self.assertEqual(len(agreement.activity_ids), 3)

    def test_activation_without_promises_arms_only_the_term(self):
        agreement = self._signed(date_effective=date(2027, 1, 1), term_months=12)
        agreement.action_activate()
        self.assertEqual(len(agreement.activity_ids), 1)

    def test_no_term_no_renewal_activity(self):
        agreement = self._signed(term_months=0)
        agreement.action_activate()
        self.assertFalse(agreement.activity_ids)

    def _needs_timesheets(self):
        if "allocated_hours" not in self.env["project.project"]._fields:
            self.skipTest("the project hour budget comes with Timesheets")

    def test_project_hours_filled_only_when_empty(self):
        self._needs_timesheets()
        agreement = self._signed()
        agreement.action_activate()
        self.assertEqual(self.project.allocated_hours, 18)
        other_project = self.env["project.project"].create(
            {"name": "Budget posé", "allocated_hours": 40}
        )
        agreement2 = self._signed(project_id=other_project.id)
        agreement2.action_activate()
        self.assertEqual(other_project.allocated_hours, 40)

    # ── Risks ───────────────────────────────────────────────────────────────
    def test_risk_score_and_level(self):
        agreement = self._agreement()
        Risk = self.env["bf.agreement.risk"]
        high = Risk.create(
            {
                "agreement_id": agreement.id,
                "name": "Haut",
                "probability": "3",
                "impact": "2",
            }
        )
        low = Risk.create(
            {
                "agreement_id": agreement.id,
                "name": "Bas",
                "probability": "1",
                "impact": "2",
            }
        )
        self.assertEqual((high.score, high.level), (6, "high"))
        self.assertEqual((low.score, low.level), (2, "low"))
        self.assertEqual(agreement.risk_open_high_count, 1)
        high.state = "mitigated"
        agreement.invalidate_recordset(["risk_open_high_count"])
        self.assertEqual(agreement.risk_open_high_count, 0)

    # ── Access ──────────────────────────────────────────────────────────────
    def test_user_cannot_edit_catalogue(self):
        user = self.env["res.users"].create(
            {
                "name": "Utilisatrice ententes",
                "login": "ententes@essai.invalid",
                "groups_id": [
                    (6, 0, [self.env.ref("bf_agreement.group_bf_agreement_user").id])
                ],
            }
        )
        self.c_notice.with_user(user).read(["body_html"])
        with self.assertRaises(AccessError):
            self.c_notice.with_user(user).write({"body_html": "<p>Réécrit.</p>"})
        agreement = self._agreement()
        agreement.with_user(user).write({"notice_days": 12})
        with self.assertRaises(AccessError):
            agreement.with_user(user).unlink()

    # ── Report ──────────────────────────────────────────────────────────────
    def test_report_renders(self):
        agreement = self._agreement(notice_days=15)
        self.env["bf.agreement.volet"].create(
            {
                "agreement_id": agreement.id,
                "name": "Formule",
                "kind": "fixed",
                "hours": 10,
                "rate": 100,
            }
        )
        # The body template, not the full report: the company layout is not
        # under test, what the agreement says is.
        html = str(
            self.env["ir.qweb"]._render(
                "bf_agreement.report_agreement_body",
                {"o": agreement.with_context(lang=agreement.lang)},
            )
        )
        self.assertTrue(self.env.ref("bf_agreement.action_report_agreement"))
        self.assertIn("quinze (15) jours ouvrables", html)
        self.assertIn("10.2 Résiliation.", html)
        self.assertIn("Formule", html)
        self.assertNotIn("{{", html)

    # ── Section titles ──────────────────────────────────────────────────────
    def test_section_title(self):
        from odoo.exceptions import ValidationError

        section = self.env["bf.agreement.clause"].create(
            {
                "name": "Article 10",
                "code": "T-S10",
                "lang": "fr_CA",
                "is_section": True,
                "heading": "Article 10 : Durée et résiliation",
            }
        )
        with self.assertRaises(ValidationError):
            self.env["bf.agreement.clause"].create(
                {"name": "Sans texte", "code": "T-X", "lang": "fr_CA"}
            )
        self.type.line_ids = [(0, 0, {"sequence": 0, "clause_id": section.id})]
        agreement = self._agreement()
        line = agreement.clause_line_ids.filtered("is_section")
        self.assertEqual(line.heading, "Article 10 : Durée et résiliation")
        self.assertFalse(line.is_overridden)
        self.assertEqual(agreement.overridden_count, 0)
        html = str(
            self.env["ir.qweb"]._render(
                "bf_agreement.report_agreement_body", {"o": agreement}
            )
        )
        self.assertIn("bf_agreement_section", html)
        self.assertIn("Article 10 : Durée et résiliation", html)

    # ── Parties, signatures and page breaks ─────────────────────────────────
    def _firm(self):
        company = self.env.company
        signer = self.env["res.partner"].create(
            {"name": "Signataire Fictif", "function": "associé"}
        )
        company.write(
            {
                "agreement_legal_name": "Société Fictive Légale inc.",
                "agreement_short_name": "Fictive",
                "agreement_signatory_id": signer.id,
                "agreement_signatory_function": "associé principal",
            }
        )
        return signer

    def _body(self, agreement):
        # In the agreement's language, as the report renders it (t-lang).
        qweb = self.env["ir.qweb"].with_context(lang=agreement.lang)
        return str(
            qweb._render(
                "bf_agreement.report_agreement_body",
                {"o": agreement.with_context(lang=agreement.lang)},
            )
        )

    def test_report_names_the_parties_as_the_clauses_do(self):
        signer = self._firm()
        agreement = self._agreement()
        self.assertEqual(agreement.firm_signatory_id, signer)
        html = self._body(agreement)
        self.assertIn("Société Fictive Légale inc.", html)
        self.assertIn("représentée par Signataire Fictif, associé principal", html)
        self.assertIn("(ci-après « Fictive »)", html)
        self.assertIn("(ci-après « Client »)", html)
        self.assertIn("représentée par Personne Fictive, coordonnatrice", html)
        self.assertNotIn("firme", html)
        self.assertNotIn("« client »", html)
        # The client's name is data, never markup, in the parties too.
        self.assertNotIn("<script>", html)
        self.assertIn("Association Exemple &lt;script&gt;", html)

    def test_report_signature_blocks(self):
        self._firm()
        html = self._body(self._agreement())
        self.assertRegex(
            html, r"Pour</span>\s*<strong>Société Fictive Légale inc\.</strong>"
        )
        self.assertEqual(html.count("Signé à :"), 2, "both parties sign somewhere")
        self.assertEqual(html.count("Signature :"), 2)
        self.assertIn("Signataire Fictif", html.split("Signatures")[-1])
        self.assertIn("associé principal", html.split("Signatures")[-1])

    def test_report_without_firm_settings_falls_back(self):
        company = self.env.company
        company.write(
            {
                "agreement_legal_name": False,
                "agreement_short_name": False,
                "agreement_signatory_id": False,
            }
        )
        agreement = self._agreement()
        self.assertFalse(agreement.firm_signatory_id)
        html = self._body(agreement)
        self.assertIn(f"(ci-après « {company.name} »)", html)
        # No signatory: a blank to fill by hand, never an empty « Nom : ».
        self.assertIn("Nom :</span> ______", html)

    def test_section_title_kept_with_its_clause(self):
        section = self.env["bf.agreement.clause"].create(
            {
                "name": "Article 9",
                "code": "T-S9",
                "lang": "fr_CA",
                "is_section": True,
                "heading": "ARTICLE 9 : RESPONSABILITÉ",
            }
        )
        self.type.line_ids = [(0, 0, {"sequence": 2, "clause_id": section.id})]
        agreement = self._agreement()
        blocks = agreement._report_blocks()
        titled = [b for b in blocks if b[0].is_section]
        self.assertEqual(len(titled), 1)
        self.assertEqual(len(titled[0]), 2, "the title and the clause under it")
        self.assertFalse(titled[0][1].is_section)
        self.assertEqual(sum(len(b) for b in blocks), len(agreement.clause_line_ids))
        html = self._body(agreement)
        title = html.index("ARTICLE 9")
        clause = html.index("Limitée aux honoraires")
        self.assertLess(title, clause)
        # No new block opens between the title and its clause: one block, kept whole.
        self.assertNotIn('class="bf_agreement_block"', html[title:clause])
        self.assertIn('class="bf_agreement_block"', html[:title])

    def test_firm_values_frozen_on_the_agreement(self):
        signer = self._firm()
        agreement = self._agreement()
        self.assertEqual(agreement.firm_legal_name, "Société Fictive Légale inc.")
        self.assertEqual(agreement.firm_short_name, "Fictive")
        self.assertEqual(agreement.firm_signatory_title, "associé principal")
        # A later change of the company never rewrites what the agreement prints.
        self.env.company.write(
            {
                "agreement_legal_name": "Autre Raison inc.",
                "agreement_short_name": "Autre",
            }
        )
        html = self._body(agreement)
        self.assertIn("Société Fictive Légale inc.", html)
        self.assertIn("(ci-après « Fictive »)", html)
        self.assertNotIn("Autre", html)
        # Frozen with the other terms once sent.
        agreement.action_send()
        with self.assertRaises(UserError):
            agreement.write({"firm_signatory_id": self.signatory.id})
        with self.assertRaises(UserError):
            agreement.write({"firm_legal_name": "Changé inc."})
        # A copy starts again from the company, not from the copied agreement.
        self.env.company.agreement_signatory_id = self.signatory
        copy = agreement.copy()
        self.assertEqual(copy.firm_signatory_id, self.signatory)
        self.assertEqual(copy.firm_legal_name, "Autre Raison inc.")
        self.assertNotEqual(copy.firm_signatory_id, signer)

    def test_firm_values_follow_the_company_given(self):
        self._firm()
        other = self.env["res.company"].create(
            {"name": "Autre société", "agreement_legal_name": "Autre société SENC"}
        )
        agreement = self._agreement(company_id=other.id)
        self.assertEqual(agreement.firm_legal_name, "Autre société SENC")
        self.assertFalse(
            agreement.firm_signatory_id, "not the signatory of another company"
        )
        self.assertFalse(agreement.firm_short_name)
        self.assertEqual(agreement._firm_short_name(), "Autre société")

    def test_onchange_company_resets_the_firm(self):
        self._firm()
        other = self.env["res.company"].create({"name": "Sans signataire"})
        agreement = self._agreement()
        self.assertTrue(agreement.firm_signatory_id)
        agreement.company_id = other
        agreement._onchange_company_firm()
        self.assertFalse(agreement.firm_signatory_id)
        self.assertFalse(agreement.firm_legal_name)

    def test_consecutive_titles_chain_to_the_first_clause(self):
        Clause = self.env["bf.agreement.clause"]
        art = Clause.create(
            {
                "name": "A2",
                "code": "T-S2",
                "lang": "fr_CA",
                "is_section": True,
                "heading": "ARTICLE 2 : OBJET",
            }
        )
        sub = Clause.create(
            {
                "name": "A2 sous-titre",
                "code": "T-S2b",
                "lang": "fr_CA",
                "is_section": True,
                "heading": "Portée",
            }
        )
        self.type.line_ids = [
            (0, 0, {"sequence": 2, "clause_id": art.id}),
            (0, 0, {"sequence": 2, "clause_id": sub.id}),
        ]
        agreement = self._agreement()
        block = next(b for b in agreement._report_blocks() if b[0].clause_id == art)
        self.assertEqual(block[1].clause_id, sub)
        self.assertEqual(len(block), 3)
        self.assertFalse(block[2].is_section)

    def test_report_in_english_uses_english_quotes(self):
        self._firm()
        agreement = self._agreement(lang="en_US")
        firm, client = agreement._report_parties()
        self.assertIn("represented by Signataire Fictif, associé principal", firm)
        self.assertIn("(hereinafter “Fictive”)", firm)
        self.assertIn("(hereinafter “Client”)", client)
        self.assertNotIn("«", firm + client)

    def test_agreement_user_puts_in_force_without_project_rights(self):
        """An agreement user who does not manage projects still puts an agreement
        in force, and the project's empty hour budget is filled."""
        user = self.env["res.users"].create(
            {
                "name": "Usager ententes",
                "login": "usager.ententes@exemple.invalid",
                "email": "usager.ententes@exemple.invalid",
                "groups_id": [
                    (
                        6,
                        0,
                        [
                            self.env.ref("base.group_user").id,
                            self.env.ref("bf_agreement.group_bf_agreement_user").id,
                            self.env.ref("project.group_project_user").id,
                        ],
                    )
                ],
            }
        )
        agreement = self._agreement()
        self.env["bf.agreement.volet"].create(
            {
                "agreement_id": agreement.id,
                "name": "Formule",
                "kind": "fixed",
                "hours": 7,
            }
        )
        timesheets = "allocated_hours" in self.project._fields
        if timesheets:
            self.project.allocated_hours = 0
        agreement.write({"state": "signed"})
        agreement.with_user(user).action_activate()
        self.assertEqual(agreement.state, "active")
        if timesheets:
            self.assertEqual(self.project.allocated_hours, 7)

    # ── What only the module writes ─────────────────────────────────────────
    def _user(self, login, *groups, company=None):
        company = company or self.env.company
        return self.env["res.users"].create(
            {
                "name": login,
                "login": f"{login}@exemple.invalid",
                "email": f"{login}@exemple.invalid",
                "company_id": company.id,
                "company_ids": [(6, 0, company.ids)],
                "groups_id": [
                    (6, 0, [self.env.ref(g).id for g in ("base.group_user", *groups)])
                ],
            }
        )

    def test_status_moves_only_through_the_buttons(self):
        user = self._user("statut", "bf_agreement.group_bf_agreement_user")
        agreement = self._agreement().with_user(user)
        forged = agreement.with_context(bf_agreement_internal=True)
        for records in (agreement, forged):
            with self.assertRaises(UserError):
                records.write({"state": "signed"})
        with self.assertRaises(UserError):
            self.env["bf.agreement"].with_user(user).create(
                {"title": "Forcée", "partner_id": self.partner.id, "state": "active"}
            )
        agreement.action_send()
        agreement.action_mark_signed()
        self.assertEqual(agreement.state, "signed")

    def test_frozen_agreement_has_no_unlock_key(self):
        user = self._user("verrou", "bf_agreement.group_bf_agreement_user")
        agreement = self._signed()
        unlock = agreement.with_user(user).with_context(bf_agreement_unlock=True)
        with self.assertRaises(UserError):
            unlock.write({"notice_days": 99})
        with self.assertRaises(UserError):
            unlock.volet_ids[:1].write({"hours": 99})

    def test_back_to_draft_needs_an_administrator(self):
        user = self._user("brouillon", "bf_agreement.group_bf_agreement_user")
        manager = self._user("admin", "bf_agreement.group_bf_agreement_manager")
        agreement = self._agreement()
        agreement.action_load_type_clauses()
        agreement.action_send()
        with self.assertRaises(AccessError):
            agreement.with_user(user).action_reset_draft()
        agreement.with_user(manager).action_reset_draft()
        self.assertEqual(agreement.state, "draft")

    def test_clause_provenance_comes_only_from_the_type(self):
        user = self._user("source", "bf_agreement.group_bf_agreement_user")
        agreement = self._agreement()
        agreement.action_load_type_clauses()
        line = agreement.clause_line_ids.filtered("clause_id")[:1].with_user(user)
        for vals in (
            {"source_body": "<p>Texte maquillé.</p>"},
            {"source_version": "9"},
            {"required": False},
        ):
            with self.assertRaises(UserError):
                line.write(vals)
        with self.assertRaises(UserError):
            self.env["bf.agreement.clause.line"].with_user(user).create(
                {
                    "agreement_id": agreement.id,
                    "body_html": "<p>Libre.</p>",
                    "source_body": "<p>Libre.</p>",
                }
            )
        required = agreement.clause_line_ids.filtered("required")[:1]
        if required:
            with self.assertRaises(UserError):
                required.with_user(user).with_context(bf_agreement_reload=True).unlink()
        # Loading the type again still replaces every line.
        agreement.with_user(user).action_load_type_clauses()
        self.assertTrue(agreement.clause_line_ids.filtered("source_body"))

    def test_copy_by_a_user_keeps_the_provenance(self):
        user = self._user("copie", "bf_agreement.group_bf_agreement_user")
        agreement = self._agreement()
        agreement.action_load_type_clauses()
        copy = agreement.with_user(user).copy()
        self.assertEqual(copy.state, "draft")
        self.assertEqual(
            copy.clause_line_ids.mapped("source_body"),
            agreement.clause_line_ids.mapped("source_body"),
        )
        self.assertNotIn("bf_agreement_internal", copy.env.context)

    def test_merge_value_inside_a_link_is_sanitized(self):
        partner = self.env["res.partner"].create(
            {"name": "javascript:alert(1)", "is_company": True}
        )
        agreement = self._agreement(partner_id=partner.id)
        line = self.env["bf.agreement.clause.line"].create(
            {
                "agreement_id": agreement.id,
                "heading": "Lien",
                "body_html": '<p><a href="{{client}}">site</a> {{client}}</p>',
            }
        )
        rendered = str(line.rendered_html)
        self.assertNotIn('href="javascript:', rendered)
        self.assertIn("site", rendered)

    def test_other_company_lines_are_not_readable(self):
        other = self.env["res.company"].create({"name": "Autre firme fictive"})
        agreement = self._agreement(company_id=other.id)
        agreement.action_load_type_clauses()
        self.env["bf.agreement.volet"].create(
            {"agreement_id": agreement.id, "name": "Formule", "hours": 3}
        )
        user = self._user("societe", "bf_agreement.group_bf_agreement_user")
        for model in ("bf.agreement.volet", "bf.agreement.clause.line"):
            self.assertFalse(
                self.env[model]
                .with_user(user)
                .search([("agreement_id", "=", agreement.id)])
            )
        other_type = self.env["bf.agreement.type"].create(
            {"name": "Type d'une autre firme", "company_id": other.id}
        )
        self.env["bf.agreement.type.clause"].create(
            {"type_id": other_type.id, "clause_id": self.c_notice.id}
        )
        self.assertFalse(
            self.env["bf.agreement.type.clause"]
            .with_user(user)
            .search([("type_id", "=", other_type.id)])
        )

    def test_contact_readable_without_the_agreements_group(self):
        user = self._user("contacts")
        for record in (self.partner, self.project):
            fields = record.with_user(user).fields_get()
            self.assertNotIn("agreement_count", fields)
            self.assertNotIn("agreement_ids", fields)
        self.partner.with_user(user).read(["name", "email"])

    def test_judicial_district_from_the_company(self):
        self.env.company.agreement_jurisdiction = "Québec"
        self.assertEqual(self._agreement().jurisdiction, "Québec")
        self.env.company.agreement_jurisdiction = False
        self.assertFalse(self._agreement().jurisdiction)
