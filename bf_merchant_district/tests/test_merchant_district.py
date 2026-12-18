import base64
from datetime import date, timedelta

from odoo import fields
from odoo.exceptions import AccessError, UserError, ValidationError
from odoo.tests import TransactionCase, tagged
from odoo.tools import mute_logger
from psycopg2 import IntegrityError

from ..tools import address_key, name_score, name_words, parse_amount


@tagged("post_install", "-at_install")
class TestMerchantDistrict(TransactionCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.env = cls.env(context=dict(cls.env.context, tracking_disable=True))
        cls.company = cls.env["res.company"].create({"name": "SDC essai 28758"})
        cls.env.user.company_ids |= cls.company
        cls.env = cls.env(context=dict(cls.env.context,
                                       allowed_company_ids=[cls.company.id]))
        Partner = cls.env["res.partner"]
        cls.city = Partner.create({"name": "Arrondissement d'essai", "is_company": True})
        cls.bakery = Partner.create({"name": "Boulangerie Les Copains inc.", "is_company": True})
        cls.books = Partner.create({"name": "Librairie Verval ltée", "is_company": True})
        cls.shoes = Partner.create({"name": "Chaussures Fictif", "is_company": True})
        cls.cafe = Partner.create({"name": "Café du Coin", "is_company": True})
        cls.district = cls.env["bf.merchant.district"].create({
            "name": "Promenade d'essai", "company_id": cls.company.id,
            "municipality_id": cls.city.id})
        Building = cls.env["bf.merchant.building"]
        cls.b1 = Building.create({
            "district_id": cls.district.id, "street": "2650, rue Verval",
            "roll_number": "9741-23-4567-8-000-0000", "nonres_value": 1000000.0,
            "total_area": 500.0})
        cls.b2 = Building.create({
            "district_id": cls.district.id, "street": "2700 rue Verval",
            "roll_number": "9741-23-9999-1-000-0000", "nonres_value": 400000.0,
            "total_area": 200.0})
        Premises = cls.env["bf.merchant.premises"]
        cls.p_ground = Premises.create({"building_id": cls.b1.id, "unit_label": "local 1",
                                        "floor": "ground", "area": 100.0})
        cls.p_upper = Premises.create({"building_id": cls.b1.id, "unit_label": "local 2",
                                       "floor": "upper", "area": 100.0})
        cls.p_single = Premises.create({"building_id": cls.b2.id, "floor": "ground",
                                        "area": 200.0})
        Occupation = cls.env["bf.merchant.occupation"]
        cls.o_bakery = Occupation.create({"premises_id": cls.p_ground.id,
                                          "partner_id": cls.bakery.id,
                                          "date_start": date(2020, 5, 1)})
        cls.o_books = Occupation.create({"premises_id": cls.p_upper.id,
                                         "partner_id": cls.books.id,
                                         "date_start": date(2021, 1, 1)})
        cls.o_shoes = Occupation.create({"premises_id": cls.p_single.id,
                                         "partner_id": cls.shoes.id,
                                         "date_start": date(2019, 3, 1)})
        cls.levy = cls.env["bf.merchant.levy"].create({
            "district_id": cls.district.id, "year": 2026, "rate_ground": 0.3615,
            "rate_other": 0.2530, "minimum": 300.0, "maximum": 15000.0,
            "tax_rate": 14.975, "dues_budgeted": 2000.0})

    # ------------------------------------------------------------------
    # Parsers
    # ------------------------------------------------------------------

    def test_address_key_reads_the_ways_a_list_writes_an_address(self):
        self.assertEqual(address_key("2650, rue Verval, local 3"), ("2650", ("verval",), "3"))
        self.assertEqual(address_key("2650 VERVAL"), ("2650", ("verval",), None))
        self.assertEqual(address_key("2650-2656 rue Verval"), ("2650", ("verval",), None))
        self.assertEqual(address_key("3045 rue Verval Montréal QC H0H 0H0"),
                         ("3045", ("verval",), None))
        self.assertEqual(address_key("2650 rue Verval Est")[1], ("verval", "est"))
        self.assertIsNone(address_key("rue Verval"))

    def test_parse_amount_reads_french_and_english_amounts(self):
        self.assertEqual(parse_amount("1 234,56 $"), 1234.56)
        self.assertEqual(parse_amount("1\u00a0234,56\u00a0$"), 1234.56)
        self.assertEqual(parse_amount("1,234.56"), 1234.56)
        self.assertEqual(parse_amount("1.234,56"), 1234.56)
        self.assertEqual(parse_amount("12,5"), 12.5)
        self.assertEqual(parse_amount(300), 300.0)
        self.assertIsNone(parse_amount(""))
        with self.assertRaises(ValueError):
            parse_amount("trois cents")
        with self.assertRaises(ValueError):
            parse_amount("1,2,3")

    # ------------------------------------------------------------------
    # Register
    # ------------------------------------------------------------------

    def test_two_occupations_of_one_premises_never_overlap(self):
        with self.assertRaises(ValidationError):
            self.env["bf.merchant.occupation"].create({
                "premises_id": self.p_ground.id, "partner_id": self.cafe.id,
                "date_start": date(2024, 1, 1)})

    def test_an_occupation_ending_the_day_before_the_next_is_accepted(self):
        self.o_bakery.date_end = date(2025, 12, 31)
        new = self.env["bf.merchant.occupation"].create({
            "premises_id": self.p_ground.id, "partner_id": self.cafe.id,
            "date_start": date(2026, 1, 1)})
        self.assertTrue(new)

    def test_an_occupation_cannot_end_before_it_starts(self):
        with self.assertRaises(ValidationError):
            self.o_books.date_end = date(2020, 1, 1)

    def test_occupancy_is_read_on_the_day_and_searchable(self):
        today = fields.Date.context_today(self.env.user)
        self.o_shoes.date_end = today - timedelta(days=10)
        self.assertEqual(self.p_single.occupancy_state, "vacant")
        self.assertEqual(self.p_single.vacant_since, today - timedelta(days=9))
        self.assertEqual(self.p_ground.occupancy_state, "occupied")
        self.assertEqual(self.p_ground.current_partner_id, self.bakery)
        Premises = self.env["bf.merchant.premises"]
        vacant = Premises.search([("district_id", "=", self.district.id),
                                  ("occupancy_state", "=", "vacant")])
        occupied = Premises.search([("district_id", "=", self.district.id),
                                    ("occupancy_state", "=", "occupied")])
        self.assertEqual(vacant, self.p_single)
        self.assertEqual(occupied, self.p_ground | self.p_upper)
        not_vacant = Premises.search([("district_id", "=", self.district.id),
                                      ("occupancy_state", "!=", "vacant")])
        self.assertEqual(not_vacant, occupied)

    def test_a_premises_never_occupied_has_no_vacant_since(self):
        empty = self.env["bf.merchant.premises"].create({"building_id": self.b2.id,
                                                         "unit_label": "2702"})
        self.assertEqual(empty.occupancy_state, "vacant")
        self.assertFalse(empty.vacant_since)

    def test_district_indicators(self):
        today = fields.Date.context_today(self.env.user)
        self.o_shoes.date_end = today - timedelta(days=40)
        self.env["bf.merchant.occupation"].create({
            "premises_id": self.p_single.id, "partner_id": self.cafe.id,
            "date_start": today - timedelta(days=30)})
        # A brand new premises with its first occupant is growth, not turnover.
        fresh = self.env["bf.merchant.premises"].create({"building_id": self.b2.id,
                                                         "unit_label": "2704"})
        self.env["bf.merchant.occupation"].create({
            "premises_id": fresh.id, "partner_id": self.books.id,
            "date_start": today - timedelta(days=5)})
        vacant = self.env["bf.merchant.premises"].create({"building_id": self.b2.id,
                                                          "unit_label": "2706"})
        self.district.invalidate_recordset()
        self.assertEqual(self.district.premises_count, 5)
        self.assertEqual(self.district.vacant_count, 1)
        self.assertAlmostEqual(self.district.vacancy_rate, 20.0)
        self.assertEqual(self.district.turnover_count, 1)
        self.assertAlmostEqual(self.district.turnover_rate, 20.0)
        action = self.district.action_open_vacant()
        self.assertEqual(self.env["bf.merchant.premises"].search(action["domain"]), vacant)

    def test_change_of_occupant_closes_the_previous_one_the_day_before(self):
        change = self.env["bf.merchant.occupation.change"].create({
            "premises_id": self.p_ground.id, "date_start": date(2026, 3, 1),
            "partner_id": self.cafe.id, "trade_name": "Le Petit Café"})
        self.assertEqual(change.previous_id, self.o_bakery)
        change.action_apply()
        self.assertEqual(self.o_bakery.date_end, date(2026, 2, 28))
        new = self.p_ground.occupation_ids.filtered(lambda o: o.partner_id == self.cafe)
        self.assertEqual(new.date_start, date(2026, 3, 1))
        self.assertEqual(new.display_name, "Le Petit Café")

    def test_change_to_vacant_needs_someone_to_move_out(self):
        self.o_shoes.date_end = date(2025, 6, 30)
        change = self.env["bf.merchant.occupation.change"].create({
            "premises_id": self.p_single.id, "date_start": date(2026, 1, 1),
            "vacant_only": True})
        with self.assertRaises(UserError):
            change.action_apply()

    def test_change_refuses_when_a_later_occupation_exists(self):
        self.o_bakery.date_end = date(2026, 5, 31)
        self.env["bf.merchant.occupation"].create({
            "premises_id": self.p_ground.id, "partner_id": self.cafe.id,
            "date_start": date(2026, 6, 1)})
        change = self.env["bf.merchant.occupation.change"].create({
            "premises_id": self.p_ground.id, "date_start": date(2026, 4, 1),
            "partner_id": self.shoes.id})
        with self.assertRaises(UserError):
            change.action_apply()
        self.assertEqual(self.o_bakery.date_end, date(2026, 5, 31))

    # ------------------------------------------------------------------
    # Levy
    # ------------------------------------------------------------------

    def _line(self, premises):
        return self.levy.line_ids.filtered(lambda l: l.premises_id == premises)

    def test_simulation_follows_the_borough_formula(self):
        self.levy.action_simulate()
        self.assertEqual(self.levy.reference_date, date(2026, 1, 1))
        ground = self._line(self.p_ground)
        # 1 000 000 × 100 / 500 = 200 000 ; × 0,3615 % = 723,00
        self.assertAlmostEqual(ground.base, 200000.0)
        self.assertAlmostEqual(ground.fee, 723.0)
        self.assertEqual(ground.clamp, "none")
        self.assertAlmostEqual(ground.taxes, 108.27)
        self.assertAlmostEqual(ground.total, 831.27)
        # Upper floor: 200 000 × 0,2530 % = 506,00
        self.assertAlmostEqual(self._line(self.p_upper).fee, 506.0)
        # 400 000 × 200 / 200 × 0,3615 % = 1 446,00
        self.assertAlmostEqual(self._line(self.p_single).fee, 1446.0)
        self.assertAlmostEqual(self.levy.simulated_total, 2675.0)
        self.assertAlmostEqual(self.levy.budget_gap, 675.0)
        self.assertEqual(self.levy.simulated_count, 3)

    def test_floor_and_ceiling(self):
        self.levy.write({"minimum": 600.0, "maximum": 1000.0})
        self.levy.action_simulate()
        self.assertEqual(self._line(self.p_upper).fee, 600.0)
        self.assertEqual(self._line(self.p_upper).clamp, "floor")
        self.assertAlmostEqual(self._line(self.p_upper).fee_raw, 506.0)
        self.assertEqual(self._line(self.p_single).fee, 1000.0)
        self.assertEqual(self._line(self.p_single).clamp, "ceiling")

    def test_missing_data_is_named_not_priced_at_zero_silently(self):
        self.p_upper.area = 0.0
        self.levy.action_simulate()
        line = self._line(self.p_upper)
        self.assertEqual(line.fee, 0.0)
        self.assertIn("floor area", line.issue)
        self.assertEqual(self.levy.issue_count, 1)
        self.assertNotEqual(line.clamp, "floor", "an incomplete line must not get the floor")

    def test_the_occupant_of_the_reference_date_is_the_one_levied(self):
        self.o_bakery.date_end = date(2026, 2, 28)
        self.env["bf.merchant.occupation"].create({
            "premises_id": self.p_ground.id, "partner_id": self.cafe.id,
            "date_start": date(2026, 3, 1)})
        self.o_shoes.date_end = date(2025, 12, 31)
        self.levy.action_simulate()
        self.assertEqual(self._line(self.p_ground).partner_id, self.bakery)
        self.assertFalse(self._line(self.p_single), "vacant on 1 January: not levied")

    def test_the_last_day_of_an_occupation_still_counts(self):
        """An occupation that ends on the reference date is levied; one ending today is
        still current today."""
        self.o_shoes.date_end = date(2026, 1, 1)
        self.levy.action_simulate()
        self.assertEqual(self._line(self.p_single).partner_id, self.shoes)
        today = fields.Date.context_today(self.env.user)
        self.o_books.date_end = today
        self.assertEqual(self.p_upper.occupancy_state, "occupied")
        self.assertTrue(self.o_books.is_current)

    def test_reference_date_follows_the_fiscal_year(self):
        self.district.write({"fiscal_start_month": "4", "fiscal_start_day": 1})
        self.assertEqual(self.levy.reference_date, date(2026, 4, 1))
        with self.assertRaises(ValidationError):
            self.district.write({"fiscal_start_month": "2", "fiscal_start_day": 30})

    def test_an_adopted_levy_is_frozen(self):
        with self.assertRaises(UserError):
            self.levy.action_adopt()  # no simulation yet
        self.levy.action_simulate()
        self.levy.action_adopt()
        with self.assertRaises(UserError):
            self.levy.rate_ground = 0.5
        with self.assertRaises(UserError):
            self.levy.action_simulate()
        with self.assertRaises(UserError):
            self.levy.line_ids[:1].unlink()
        with self.assertRaises(UserError):
            self.levy.line_ids[:1].fee = 1.0
        with self.assertRaises(UserError):
            self.levy.unlink()
        self.levy.bylaw_ref = "RCA-999"  # what is not the formula stays editable
        self.levy.action_reopen()
        self.levy.rate_ground = 0.5
        self.assertEqual(self.levy.state, "draft")

    @mute_logger("odoo.sql_db")
    def test_one_levy_per_district_and_year(self):
        with self.assertRaises(IntegrityError):
            with self.env.cr.savepoint():
                self.env["bf.merchant.levy"].create({"district_id": self.district.id,
                                                     "year": 2026})

    def _adopted(self):
        self.levy.action_simulate()
        self.levy.action_adopt()
        return {line.premises_id: (line.establishment, line.partner_id, line.fee)
                for line in self.levy.line_ids}

    def test_deleting_what_an_adopted_levy_charged_is_refused(self):
        """B1: a database cascade took lines out of an adopted levy without a trace."""
        before = self._adopted()
        with self.assertRaises(UserError) as caught:
            self.o_shoes.unlink()
        self.assertIn("is charged in the adopted levy", str(caught.exception))
        with self.assertRaises(UserError) as caught:
            self.p_single.unlink()
        self.assertIn("archive it instead", str(caught.exception))
        self.assertEqual(len(self.levy.line_ids), 3)
        self.levy.action_reopen()
        self.o_shoes.unlink()  # a draft simulation lets go of it
        self.assertEqual(len(self.levy.line_ids), 2)
        self.assertEqual(len(before), 3)

    def test_an_adopted_line_does_not_follow_the_register(self):
        """M1: the business of a line was a related field, rewritten by the register."""
        before = self._adopted()
        self.o_books.write({"partner_id": self.cafe.id, "trade_name": "Autre"})
        self.books.name = "Nom changé"
        line = self._line(self.p_upper)
        self.assertEqual((line.establishment, line.partner_id, line.fee), before[self.p_upper])
        self.assertEqual(line.establishment, "Librairie Verval ltée")

    def test_what_an_adopted_levy_rests_on_cannot_move(self):
        """M2: the reference date and the district of the lines moved under it."""
        self._adopted()
        with self.assertRaises(UserError):
            self.district.write({"fiscal_start_month": "4"})
        self.assertEqual(self.levy.reference_date, date(2026, 1, 1))
        other = self.env["bf.merchant.district"].create({"name": "Autre",
                                                         "company_id": self.company.id})
        with self.assertRaises(UserError):
            self.b1.district_id = other
        b3 = self.env["bf.merchant.building"].create({"district_id": self.district.id,
                                                      "street": "1 rue Ailleurs"})
        with self.assertRaises(UserError):
            self.p_single.building_id = b3
        self.district.write({"name": "Promenade renommée"})  # the rest stays editable

    def test_only_the_buttons_adopt_or_reopen_a_levy(self):
        self.levy.action_simulate()
        with self.assertRaises(UserError):
            self.levy.write({"state": "adopted"})
        self.levy.action_adopt()
        for key in ("bf_merchant_levy_action", "bf_merchant_levy_reopen"):
            with self.assertRaises(UserError):
                self.levy.with_context(**{key: True}).write({"rate_ground": 9.0})
        self.assertEqual(self.levy.rate_ground, 0.3615)

    def test_a_missing_rate_or_an_archived_premises_is_named(self):
        self.levy.rate_other = 0.0
        self.p_single.active = False
        self.levy.action_simulate()
        self.assertIn("rate", self._line(self.p_upper).issue)
        self.assertIn("archived", self._line(self.p_single).issue)
        self.assertEqual(self.levy.issue_count, 2)

    def test_ceiling_below_floor_is_refused(self):
        with self.assertRaises(ValidationError):
            self.levy.write({"minimum": 500.0, "maximum": 100.0})

    # ------------------------------------------------------------------
    # City lists
    # ------------------------------------------------------------------

    def _list(self, kind, csv_text, filename="liste.csv"):
        city_list = self.env["bf.merchant.city.list"].create({
            "levy_id": self.levy.id, "kind": kind, "filename": filename,
            "file": base64.b64encode(csv_text.encode("utf-8"))})
        city_list.action_import()
        return city_list

    def _gaps(self, city_list, kind):
        return city_list.gap_ids.filtered(lambda g: g.kind == kind)

    def test_billing_list_matches_and_reports_the_gaps(self):
        self.levy.action_simulate()
        text = (
            "Matricule;Nom du contribuable;Adresse;Local;Montant\n"
            "9741-23-4567-8-000-0000;Boulangerie Les Copains;2650 rue Verval;1;723,00 $\n"
            "9741 23 9999 1 000 0000;Chaussures Fictif;2700 Verval;;1 600,00 $\n"
            ";Fleuriste Inconnu;9999 rue Verval;;300\n"
        )
        city_list = self._list("billing", text)
        lines = city_list.line_ids.sorted("sequence")
        self.assertEqual(lines[0].premises_id, self.p_ground)
        self.assertEqual(lines[0].match_method, "roll_suite")
        self.assertEqual(lines[1].premises_id, self.p_single)
        self.assertEqual(lines[1].match_method, "roll")
        self.assertFalse(lines[2].premises_id)
        self.assertAlmostEqual(lines[1].amount, 1600.0)
        self.assertEqual(self._gaps(city_list, "unmatched").line_id, lines[2])
        self.assertEqual(self._gaps(city_list, "not_billed").premises_id, self.p_upper)
        amount = self._gaps(city_list, "amount")
        self.assertEqual(amount.premises_id, self.p_single)
        self.assertAlmostEqual(amount.expected, 1446.0)
        self.assertFalse(self._gaps(city_list, "name"))

    def test_amount_within_tolerance_or_with_taxes_is_not_a_gap(self):
        self.levy.action_simulate()
        text = ("matricule,nom,adresse,montant\n"
                "9741-23-9999-1-000-0000,Chaussures Fictif,2700 Verval,1662.53\n")
        city_list = self._list("billing", text)
        self.assertFalse(self._gaps(city_list, "amount"), "1 446 + taxes = 1 662,54")
        text = ("matricule,nom,adresse,montant\n"
                "9741-23-9999-1-000-0000,Chaussures Fictif,2700 Verval,1480\n")
        city_list = self._list("billing", text)
        self.assertFalse(self._gaps(city_list, "amount"), "34 $ is under the 50 $ tolerance")

    def test_two_premises_of_one_unit_are_never_guessed(self):
        """Same roll number, no suite, and a name that fits neither: nobody is picked."""
        text = "Matricule;Nom;Adresse;Montant\n9741-23-4567-8-000-0000;Tabagie X;2650 Verval;300\n"
        city_list = self._list("billing", text)
        line = city_list.line_ids
        self.assertFalse(line.premises_id)
        self.assertEqual(line.match_method, "ambiguous")
        self.assertEqual(line.candidate_ids, self.p_ground | self.p_upper)

    def test_a_name_decides_between_two_premises_and_says_so(self):
        text = ("Matricule;Nom;Adresse;Montant\n"
                "9741-23-4567-8-000-0000;LIBRAIRIE VERVAL;2650 Verval;506\n")
        city_list = self._list("billing", text)
        line = city_list.line_ids
        self.assertEqual(line.premises_id, self.p_upper)
        self.assertEqual(line.match_method, "roll_name")
        self.assertTrue(line.inferred)

    def test_a_name_tie_names_no_one(self):
        self.o_books.trade_name = "Boulangerie Les Copains"
        text = ("Matricule;Nom;Adresse;Montant\n"
                "9741-23-4567-8-000-0000;Les Copains;2650 Verval;506\n")
        city_list = self._list("billing", text)
        self.assertEqual(city_list.line_ids.match_method, "ambiguous")
        self.assertFalse(city_list.line_ids.premises_id)

    def test_address_match_without_roll_number(self):
        text = ("Adresse,Nom,Montant\n"
                "\"2650, rue Verval, local 2\",Librairie Verval,506\n"
                "2700 RUE VERVAL,Chaussures Fictif,1446\n")
        city_list = self._list("billing", text)
        lines = city_list.line_ids.sorted("sequence")
        self.assertEqual(lines[0].premises_id, self.p_upper)
        self.assertEqual(lines[0].match_method, "address")
        self.assertEqual(lines[1].premises_id, self.p_single)

    def test_a_suite_with_its_own_civic_number_is_found(self):
        self.b2.street = "2700-2704 rue Verval"
        own = self.env["bf.merchant.premises"].create({"building_id": self.b2.id,
                                                       "unit_label": "2702"})
        text = "Adresse,Nom,Montant\n2702 rue Verval,Quelqu'un,300\n"
        city_list = self._list("billing", text)
        self.assertEqual(city_list.line_ids.premises_id, own)

    def test_name_vacant_and_duplicate_gaps(self):
        self.o_shoes.date_end = date(2025, 12, 31)
        text = ("Matricule;Nom;Adresse;Local;Montant\n"
                "9741-23-4567-8-000-0000;Pizzeria Roma;2650 Verval;1;723\n"
                "9741-23-9999-1-000-0000;Chaussures Fictif;2700 Verval;;1446\n"
                "9741-23-4567-8-000-0000;Librairie Verval;2650 Verval;2;506\n"
                "9741-23-4567-8-000-0000;Librairie Verval;2650 Verval;2;506\n")
        city_list = self._list("billing", text)
        self.assertEqual(self._gaps(city_list, "name").premises_id, self.p_ground)
        self.assertEqual(self._gaps(city_list, "vacant_billed").premises_id, self.p_single)
        self.assertEqual(len(self._gaps(city_list, "duplicate")), 2)

    def test_payers_list_against_the_billing_list(self):
        billing = self._list("billing", (
            "Matricule;Nom;Adresse;Local;Montant\n"
            "9741-23-4567-8-000-0000;Boulangerie Les Copains;2650 Verval;1;723\n"
            "9741-23-4567-8-000-0000;Librairie Verval;2650 Verval;2;506\n"
            "9741-23-9999-1-000-0000;Chaussures Fictif;2700 Verval;;1446\n"))
        self.assertFalse(billing.gap_ids.filtered(lambda g: g.kind != "amount"))
        payers = self._list("payers", (
            "Matricule;Nom;Adresse;Local;Montant payé\n"
            "9741-23-4567-8-000-0000;Boulangerie Les Copains;2650 Verval;1;723\n"
            "9741-23-9999-1-000-0000;Chaussures Fictif;2700 Verval;;700\n"))
        self.assertAlmostEqual(payers.line_ids.sorted("sequence")[1].paid_amount, 700.0)
        self.assertEqual(self._gaps(payers, "unpaid").premises_id, self.p_upper)
        partial = self._gaps(payers, "partial")
        self.assertEqual(partial.premises_id, self.p_single)
        self.assertAlmostEqual(partial.expected, 1446.0)

    def test_payers_without_billing_list_compare_with_the_register(self):
        payers = self._list("payers", (
            "Matricule;Nom;Adresse;Payé\n"
            "9741-23-9999-1-000-0000;Chaussures Fictif;2700 Verval;1446\n"))
        self.assertEqual(self._gaps(payers, "unpaid").premises_id,
                         self.p_ground | self.p_upper)

    def test_a_settled_gap_stays_settled_and_a_manual_match_is_kept(self):
        text = ("Matricule;Nom;Adresse;Montant\n"
                "9741-23-4567-8-000-0000;Tabagie X;2650 Verval;300\n")
        city_list = self._list("billing", text)
        line = city_list.line_ids
        unmatched = self._gaps(city_list, "unmatched")
        unmatched.write({"note": "Appelé l'arrondissement"})
        unmatched.action_settle()
        city_list.action_reconcile()
        self.assertEqual(self._gaps(city_list, "unmatched").state, "done")
        line.premises_id = self.p_upper
        self.assertEqual(line.match_method, "manual")
        city_list.action_match()
        self.assertEqual(line.premises_id, self.p_upper)
        self.assertEqual(line.match_method, "manual")
        self.assertEqual(self._gaps(city_list, "name").premises_id, self.p_upper)

    def test_a_bad_amount_imports_nothing(self):
        good = self._list("billing", "Matricule;Nom;Adresse;Montant\n"
                                     "9741-23-9999-1-000-0000;Chaussures;2700 Verval;1446\n")
        self.assertEqual(len(good.line_ids), 1)
        good.write({"file": base64.b64encode(
            "Matricule;Nom;Adresse;Montant\n"
            "9741-23-9999-1-000-0000;Chaussures;2700 Verval;mille\n"
            "9741-23-4567-8-000-0000;Librairie;2650 Verval;506\n".encode())})
        with self.assertRaises(UserError) as caught:
            good.action_import()
        self.assertIn("row 2", str(caught.exception))
        self.assertEqual(len(good.line_ids), 1, "the previous import is left untouched")

    def test_a_file_without_address_or_roll_column_is_refused(self):
        with self.assertRaises(UserError):
            self._list("billing", "Nom;Montant\nX;300\n")

    def test_paid_amount_column_is_not_read_as_the_billed_amount(self):
        city_list = self._list("payers", "Matricule;Montant payé;Montant\n"
                                         "9741-23-9999-1-000-0000;100;1446\n")
        self.assertEqual(city_list.line_ids.paid_amount, 100.0)
        self.assertEqual(city_list.line_ids.amount, 1446.0)

    def test_an_exact_header_wins_over_a_longer_one_that_contains_it(self):
        city_list = self._list("billing", (
            "Adresse postale du propriétaire;Adresse;Nom;Montant\n"
            "1 boulevard Ailleurs;2700 rue Verval;Chaussures Fictif;1446\n"))
        self.assertEqual(city_list.line_ids.address, "2700 rue Verval")
        self.assertEqual(city_list.line_ids.premises_id, self.p_single)

    def test_an_exact_name_wins_over_a_column_that_contains_it(self):
        city_list = self._list("billing", (
            "Matricule;Nom du contribuable précédent;Nom;Montant\n"
            "9741-23-9999-1-000-0000;Ancien Commerce;Chaussures Fictif;1446\n"))
        self.assertEqual(city_list.line_ids.taxpayer_name, "Chaussures Fictif")

    def test_a_second_column_of_money_received_is_never_the_billed_amount(self):
        city_list = self._list("payers", (
            "Matricule;Montant payé;Montant encaissé total\n"
            "9741-23-9999-1-000-0000;100;100\n"))
        self.assertEqual(city_list.line_ids.paid_amount, 100.0)
        self.assertEqual(city_list.line_ids.amount, 0.0)

    def test_the_list_name_is_read_in_the_reader_language(self):
        self.env["res.lang"]._activate_lang("fr_CA")
        city_list = self._list("billing", "Matricule;Montant\n9741-23-9999-1-000-0000;1446\n")
        self.assertTrue(city_list.with_context(lang="en_US").name.startswith("Billing list"))
        self.assertTrue(city_list.with_context(lang="fr_CA").name.startswith(
            "Liste de facturation"))

    def test_a_payers_list_reads_what_was_paid(self):
        """M3: a single "Montant" column on a list of payers was the amount billed."""
        self._list("billing", (
            "Matricule;Nom;Adresse;Local;Montant\n"
            "9741-23-4567-8-000-0000;Boulangerie Les Copains;2650 Verval;1;723\n"
            "9741-23-4567-8-000-0000;Librairie Verval;2650 Verval;2;506\n"
            "9741-23-9999-1-000-0000;Chaussures Fictif;2700 Verval;;1446\n"))
        payers = self._list("payers", (
            "Matricule;Nom;Adresse;Local;Montant\n"
            "9741-23-4567-8-000-0000;Boulangerie Les Copains;2650 Verval;1;723\n"
            "9741-23-4567-8-000-0000;Librairie Verval;2650 Verval;2;6\n"
            "9741-23-9999-1-000-0000;Chaussures Fictif;2700 Verval;;0\n"))
        self.assertAlmostEqual(payers.total_amount, 729.0)
        self.assertEqual(self._gaps(payers, "partial").premises_id, self.p_upper)
        self.assertEqual(self._gaps(payers, "unpaid").premises_id, self.p_single)
        mapping = payers._map_headers(["Matricule", "Montant total payé", "Montant facturé"])
        self.assertEqual(mapping["paid_amount"], 1)
        self.assertEqual(mapping["amount"], 2)

    def test_a_second_instalment_does_not_call_the_first_unpaid(self):
        self._list("billing", (
            "Matricule;Nom;Adresse;Montant\n"
            "9741-23-9999-1-000-0000;Chaussures Fictif;2700 Verval;1446\n"))
        self._list("payers", ("Matricule;Nom;Montant payé\n"
                              "9741-23-9999-1-000-0000;Chaussures Fictif;723\n"))
        second = self._list("payers", ("Matricule;Nom;Montant payé\n"
                                       "9741-23-9999-1-000-0000;Chaussures Fictif;723\n"))
        self.assertFalse(self._gaps(second, "unpaid") | self._gaps(second, "partial"))
        self.assertFalse(self._gaps(second, "duplicate"))

    def test_a_shared_common_word_is_not_a_resemblance(self):
        """M4: "Café Lumen" resembled "Café du Coin", "Pharmacie Verval" the bookshop."""
        street = {"verval"}
        self.assertLess(name_score(name_words("Café Lumen"), name_words("Café du Coin")),
                        0.5)
        self.assertLess(name_score(name_words("Pharmacie Verval"),
                                   name_words("Librairie Verval ltée"), street), 0.5)
        self.assertEqual(name_score(name_words("LIBRAIRIE VERVAL"),
                                    name_words("Librairie Verval ltée"), street), 1.0)
        text = ("Matricule;Nom;Adresse;Montant\n"
                "9741-23-4567-8-000-0000;Pharmacie Verval;2650 Verval;506\n")
        city_list = self._list("billing", text)
        self.assertEqual(city_list.line_ids.match_method, "ambiguous")
        text = ("Matricule;Nom;Adresse;Montant\n"
                "9741-23-9999-1-000-0000;Café Lumen;2700 Verval;1446\n")
        self.o_shoes.write({"partner_id": self.cafe.id, "trade_name": False})
        city_list = self._list("billing", text)
        self.assertEqual(self._gaps(city_list, "name").premises_id, self.p_single)

    def test_addresses_of_saints_directions_and_other_cities(self):
        """M5: "Ste" read as a suite, "Sainte" and "Ste" never met, J postal codes stayed."""
        self.assertEqual(address_key("1500, rue Ste-Catherine Ouest"),
                         ("1500", ("sainte", "catherine", "ouest"), None))
        self.assertEqual(address_key("1500 rue Sainte-Catherine O.")[1],
                         ("sainte", "catherine", "ouest"))
        self.assertEqual(address_key("123 rue King Sherbrooke QC J1H 1R1")[1],
                         ("king", "sherbrooke"))
        self.assertEqual(address_key("2650 rue Verval #3"), ("2650", ("verval",), "3"))
        self.assertEqual(address_key("2650A rue Verval")[0], "2650a")
        b = self.env["bf.merchant.building"].create({"district_id": self.district.id,
                                                     "street": "1500 rue Sainte-Élisabeth"})
        elisabeth = self.env["bf.merchant.premises"].create({"building_id": b.id})
        city_list = self._list("billing", ("Adresse;Nom;Local;Montant\n"
                                           "1500 rue Ste-Catherine;X;;300\n"
                                           "1500 rue Ste-Élisabeth;Y;;300\n"
                                           "2650 rue Verval;Z;Local 2;506\n"))
        lines = city_list.line_ids.sorted("sequence")
        self.assertFalse(lines[0].premises_id)
        self.assertEqual(lines[1].premises_id, elisabeth)
        self.assertEqual(lines[2].premises_id, self.p_upper)

    def test_unreadable_files_are_refused_clearly(self):
        """M6: these files raised a server error."""
        for name, content in (
                ("liste.xls", b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1" + b"\0" * 64),
                ("liste.csv", "Matricule;Montant\n1;3\n".encode("cp1252") + b"\x81\x8d")):
            city_list = self.env["bf.merchant.city.list"].create({
                "levy_id": self.levy.id, "kind": "billing", "filename": name,
                "file": base64.b64encode(content)})
            with self.assertRaises(UserError):
                city_list.action_import()
        utf16 = "Matricule;Nom;Montant\n9741-23-9999-1-000-0000;Chaussures;1446\n"
        city_list = self.env["bf.merchant.city.list"].create({
            "levy_id": self.levy.id, "kind": "billing", "filename": "liste.csv",
            "file": base64.b64encode(utf16.encode("utf-16"))})
        city_list.action_import()
        self.assertEqual(city_list.line_ids.premises_id, self.p_single)

    def test_importing_again_keeps_what_a_person_decided(self):
        """M7: importing the file again wiped the settled gaps, their notes, the hand
        matches."""
        text = ("Matricule;Nom;Adresse;Montant\n"
                "9741-23-4567-8-000-0000;Tabagie X;2650 Verval;300\n"
                "9999;Inconnu;9999 rue Ailleurs;300\n")
        city_list = self._list("billing", text)
        unmatched = self._gaps(city_list, "unmatched").filtered(
            lambda g: g.city_name == "Inconnu")
        unmatched.write({"note": "Appelé l'arrondissement le 5 mars"})
        unmatched.action_settle()
        tabagie = city_list.line_ids.filtered(lambda l: l.taxpayer_name == "Tabagie X")
        tabagie.premises_id = self.p_upper
        city_list.action_import()
        settled = self._gaps(city_list, "unmatched").filtered(
            lambda g: g.city_name == "Inconnu")
        self.assertEqual(settled.state, "done")
        self.assertEqual(settled.note, "Appelé l'arrondissement le 5 mars")
        self.assertEqual(settled.city_name, "Inconnu")
        tabagie = city_list.line_ids.filtered(lambda l: l.taxpayer_name == "Tabagie X")
        self.assertEqual(tabagie.premises_id, self.p_upper)
        self.assertEqual(tabagie.match_method, "manual")

    def test_the_row_number_is_the_row_of_the_file(self):
        city_list = self.env["bf.merchant.city.list"].create({
            "levy_id": self.levy.id, "kind": "billing", "filename": "liste.csv",
            "file": base64.b64encode(b"Matricule;Montant\n\n;\n9741-23-9999-1-000-0000;mille\n")})
        with self.assertRaises(UserError) as caught:
            city_list.action_import()
        self.assertIn("row 4", str(caught.exception))

    def test_amounts_people_type(self):
        self.assertEqual(parse_amount("1,234,567"), 1234567.0)
        self.assertEqual(parse_amount("\u2212300"), -300.0)
        for wrong in ("1,2,3", "1.2.3", "1.234.5,6,7"):
            with self.assertRaises(ValueError):
                parse_amount(wrong)

    def test_a_matched_amount_is_no_gap_with_a_zero_tolerance(self):
        self.levy.tolerance = 0.0
        self.levy.action_simulate()
        city_list = self._list("billing", ("Matricule;Nom;Adresse;Montant\n"
                                           "9741-23-9999-1-000-0000;Chaussures Fictif;"
                                           "2700 Verval;1446\n"))
        self.assertFalse(self._gaps(city_list, "amount"))

    def test_an_imported_list_keeps_its_levy_year(self):
        city_list = self._list("billing", "Matricule;Montant\n9741-23-9999-1-000-0000;1446\n")
        other = self.env["bf.merchant.levy"].create({"district_id": self.district.id,
                                                     "year": 2027})
        with self.assertRaises(UserError):
            city_list.levy_id = other

    @mute_logger("odoo.sql_db")
    def test_a_roll_number_is_unique_whatever_its_spacing(self):
        with self.assertRaises(IntegrityError):
            with self.env.cr.savepoint():
                self.env["bf.merchant.building"].create({
                    "district_id": self.district.id, "street": "2650 rue Verval",
                    "roll_number": "9741 23 4567 8 000 0000"})

    # --- cas limites du rapprochement

    def test_a_shared_surname_or_kind_of_shop_is_not_a_resemblance(self):
        """MA1: "Pharmacie Fictif" resembled "Chaussures Fictif", and a name made of
        the street and the kind of shop resembled any shop of that kind."""
        street = {"verval"}
        for theirs, ours in (("Pharmacie Fictif", "Chaussures Fictif"),
                             ("Café Verval", "Café du Coin"),
                             ("Boulangerie Verval", "Boulangerie Les Copains inc.")):
            self.assertLessEqual(name_score(name_words(theirs), name_words(ours), street), 0.5,
                                 theirs)
        city_list = self._list("billing", ("Matricule;Nom;Adresse;Montant\n"
                                           "9741-23-9999-1-000-0000;Pharmacie Fictif;"
                                           "2700 Verval;1446\n"))
        self.assertEqual(city_list.line_ids.premises_id, self.p_single)
        self.assertEqual(self._gaps(city_list, "name").premises_id, self.p_single)

    def test_a_settled_gap_does_not_silence_another_amount(self):
        """MA2: the city billed 2 900 $ after a gap on 1 600 $ was settled: nothing showed."""
        self.levy.action_simulate()
        line = "9741-23-9999-1-000-0000;Chaussures Fictif;2700 Verval;%s\n"
        city_list = self._list("billing", "Matricule;Nom;Adresse;Montant\n" + line % "1600")
        self._gaps(city_list, "amount").write({"note": "correction promise"})
        self._gaps(city_list, "amount").action_settle()
        city_list.file = base64.b64encode(("Matricule;Nom;Adresse;Montant\n"
                                           + line % "1600").encode())
        city_list.action_import()
        self.assertFalse(self._gaps(city_list, "amount").filtered(lambda g: g.state == "open"))
        city_list.file = base64.b64encode(("Matricule;Nom;Adresse;Montant\n"
                                           + line % "2900").encode())
        city_list.action_import()
        opened = self._gaps(city_list, "amount").filtered(lambda g: g.state == "open")
        self.assertEqual(opened.city_amount, 2900.0)

    def test_twin_lines_carry_no_decision_over(self):
        """MA3: two lines that read alike swapped their hand matches when the city sent
        them in another order."""
        rows = ["9741-23-4567-8-000-0000;Groupe Unique;2650 Verval;1807.50\n",
                "9741-23-4567-8-000-0000;Groupe Unique;2650 Verval;1265\n"]
        city_list = self._list("billing", "Matricule;Nom;Adresse;Montant\n" + "".join(rows))
        first, second = city_list.line_ids.sorted("sequence")
        first.premises_id = self.p_ground
        second.premises_id = self.p_upper
        city_list.file = base64.b64encode(("Matricule;Nom;Adresse;Montant\n"
                                           + "".join(reversed(rows))).encode())
        city_list.action_import()
        self.assertFalse(city_list.line_ids.filtered(lambda l: l.match_method == "manual"))
        self.assertFalse(city_list.line_ids.premises_id)
        # Twins before, one line after: which twin it was cannot be told either.
        first, second = city_list.line_ids.sorted("sequence")
        first.premises_id = self.p_ground
        second.premises_id = self.p_upper
        city_list.file = base64.b64encode(("Matricule;Nom;Adresse;Montant\n"
                                           + rows[1]).encode())
        city_list.action_import()
        self.assertNotEqual(city_list.line_ids.match_method, "manual")
        # One line before, twins after: the decision fits neither for sure.
        city_list.line_ids.premises_id = self.p_upper
        city_list.file = base64.b64encode(("Matricule;Nom;Adresse;Montant\n"
                                           + "".join(rows)).encode())
        city_list.action_import()
        self.assertFalse(city_list.line_ids.filtered(lambda l: l.match_method == "manual"))

    def test_other_names_are_not_the_taxpayer(self):
        """MA4: the owner's name, the street's name, an email address were read as the
        taxpayer or the establishment."""
        for header in (["Matricule", "Nom du propriétaire", "Nom de l'entreprise", "Montant"],
                       ["Matricule", "Nom de rue", "Nom commercial", "Montant"],
                       ["Matricule", "Nom du propriétaire", "Nom inscrit au rôle", "Montant"]):
            mapping = self.levy.env["bf.merchant.city.list"].new(
                {"kind": "billing"})._map_headers(header)
            self.assertEqual(mapping["taxpayer_name"], 2, header)
        mapping = self.env["bf.merchant.city.list"].new({"kind": "billing"})._map_headers(
            ["Adresse courriel", "Emplacement", "Montant"])
        self.assertEqual(mapping["address"], 1)

    def test_a_suite_number_is_not_a_civic_number_outside_the_range(self):
        """MA5: suite 300 of 4200 boulevard Saint-Laurent took the line of 300 Saint-Laurent."""
        b = self.env["bf.merchant.building"].create({"district_id": self.district.id,
                                                     "street": "4200 boul. Saint-Laurent"})
        self.env["bf.merchant.premises"].create({"building_id": b.id, "unit_label": "300"})
        city_list = self._list("billing", "Adresse;Nom;Montant\n"
                                          "300 boul Saint-Laurent;Ailleurs;300\n")
        self.assertFalse(city_list.line_ids.premises_id)
        self.assertEqual(city_list.line_ids.match_method, "none")

    def test_the_roll_number_alone_does_not_override_another_suite(self):
        """MA6: a payment of "local 3", unknown to the register, was credited to the only
        premises of the unit."""
        self.p_single.unit_label = "1"
        city_list = self._list("payers", ("Matricule;Nom;Local;Montant payé\n"
                                          "9741-23-9999-1-000-0000;Studio Yoga;3;1446\n"))
        self.assertFalse(city_list.line_ids.premises_id)
        self.assertEqual(city_list.line_ids.match_method, "ambiguous")

    def test_an_archived_premises_occupied_on_the_reference_date_is_matched(self):
        self.p_single.active = False
        city_list = self._list("billing", ("Matricule;Nom;Montant\n"
                                           "9741-23-9999-1-000-0000;Chaussures Fictif;1446\n"))
        self.assertEqual(city_list.line_ids.premises_id, self.p_single)

    def test_undoing_a_match_by_hand_holds_and_the_gaps_follow(self):
        city_list = self._list("billing", ("Matricule;Nom;Montant\n"
                                           "9741-23-9999-1-000-0000;Chaussures Fictif;1446\n"))
        line = city_list.line_ids
        line.premises_id = False
        self.assertEqual(self._gaps(city_list, "unmatched").line_id, line, "gaps follow")
        city_list.action_match()
        self.assertFalse(line.premises_id)
        self.assertEqual(line.match_method, "manual")

    def test_a_corrected_billing_list_replaces_the_first(self):
        self._list("billing", ("Matricule;Nom;Montant\n"
                               "9741-23-9999-1-000-0000;Chaussures Fictif;1500\n"))
        self._list("billing", ("Matricule;Nom;Montant\n"
                               "9741-23-9999-1-000-0000;Chaussures Fictif;1446\n"))
        payers = self._list("payers", ("Matricule;Nom;Montant payé\n"
                                       "9741-23-9999-1-000-0000;Chaussures Fictif;1446\n"))
        self.assertFalse(self._gaps(payers, "partial"))

    def test_what_a_list_was_imported_as_stays(self):
        city_list = self._list("payers", "Matricule;Payé\n9741-23-9999-1-000-0000;1446\n")
        with self.assertRaises(UserError):
            city_list.kind = "billing"
        other = self.env["bf.merchant.district"].create({"name": "Autre",
                                                         "company_id": self.company.id})
        with self.assertRaises(UserError):
            self.levy.district_id = other

    def test_a_levy_is_never_created_adopted(self):
        with self.assertRaises(UserError):
            self.env["bf.merchant.levy"].create({"district_id": self.district.id,
                                                 "year": 2030, "state": "adopted"})

    def test_an_adopted_occupant_keeps_its_premises_on_the_reference_date(self):
        self._adopted()
        with self.assertRaises(UserError):
            self.o_shoes.date_start = date(2026, 2, 1)
        with self.assertRaises(UserError):
            self.o_shoes.date_end = date(2025, 12, 31)
        self.o_shoes.date_end = date(2026, 6, 30)  # leaving later is ordinary

    def test_files_as_people_save_them(self):
        """A title above the headers, a blank first line, "1.446", "Main St"."""
        city_list = self._list("billing", ("Liste de facturation 2026;;\n"
                                           "Matricule;Nom;Montant\n"
                                           "9741-23-9999-1-000-0000;Chaussures Fictif;1.446\n"))
        self.assertEqual(city_list.line_ids.premises_id, self.p_single)
        self.assertEqual(city_list.line_ids.amount, 1446.0)
        city_list = self._list("billing", ("\nMatricule,Nom,Montant\n"
                                           "9741-23-9999-1-000-0000,Chaussures Fictif,1446\n"))
        self.assertEqual(city_list.line_ids.premises_id, self.p_single)
        self.assertEqual(address_key("250 Main St")[1], address_key("250 Main Street")[1])
        self.assertEqual(address_key("100 St-Denis")[1], ("saint", "denis"))

    def test_two_premises_of_one_unit_need_two_suites(self):
        with self.assertRaises(ValidationError):
            self.env["bf.merchant.premises"].create({"building_id": self.b1.id,
                                                     "unit_label": "Local 1"})

    def test_xlsx_formatted_rows_and_unsaved_formulas(self):
        import io
        import openpyxl
        from openpyxl.styles import Font
        book = openpyxl.Workbook()
        sheet = book.active
        sheet.append(["Matricule", "Nom", "Montant"])
        sheet.append(["9741-23-9999-1-000-0000", "Chaussures Fictif", 1446.0])
        sheet.cell(row=25000, column=1).font = Font(bold=True)
        buffer = io.BytesIO()
        book.save(buffer)
        city_list = self.env["bf.merchant.city.list"].create({
            "levy_id": self.levy.id, "kind": "billing", "filename": "liste.xlsx",
            "file": base64.b64encode(buffer.getvalue())})
        city_list.action_import()
        self.assertEqual(city_list.line_ids.premises_id, self.p_single)
        sheet.append(["9741-23-4567-8-000-0000", "Librairie", "=500+6"])
        buffer = io.BytesIO()
        book.save(buffer)
        city_list.file = base64.b64encode(buffer.getvalue())
        with self.assertRaises(UserError):
            city_list.action_import()

    def test_xlsx_import(self):
        import io
        import openpyxl
        book = openpyxl.Workbook()
        sheet = book.active
        sheet.append(["Matricule", "Nom du contribuable", "Adresse", "Montant"])
        sheet.append(["9741-23-9999-1-000-0000", "Chaussures Fictif", "2700 Verval", 1446.0])
        buffer = io.BytesIO()
        book.save(buffer)
        city_list = self.env["bf.merchant.city.list"].create({
            "levy_id": self.levy.id, "kind": "billing", "filename": "liste.xlsx",
            "file": base64.b64encode(buffer.getvalue())})
        city_list.action_import()
        self.assertEqual(city_list.line_ids.premises_id, self.p_single)
        self.assertEqual(city_list.line_ids.amount, 1446.0)

    # ------------------------------------------------------------------
    # Access
    # ------------------------------------------------------------------

    def _user(self, login, group, company=None):
        company = company or self.company
        return self.env["res.users"].with_context(no_reset_password=True).create({
            "name": login, "login": login, "company_id": company.id,
            "company_ids": [(6, 0, [company.id])],
            "groups_id": [(6, 0, [self.env.ref("base.group_user").id,
                                  self.env.ref(group).id])]})

    def test_staff_keeps_the_register_but_not_the_levy(self):
        plain = self.env["res.users"].with_context(no_reset_password=True).create({
            "name": "plain28758", "login": "plain28758", "company_id": self.company.id,
            "company_ids": [(6, 0, [self.company.id])],
            "groups_id": [(6, 0, [self.env.ref("base.group_user").id])]})
        if not plain.has_group("base.group_partner_manager"):
            # Where creating a contact is reserved, the staff must still create the
            # business that moves in: the group brings "Contact Creation" with it.
            with self.assertRaises(AccessError):
                self.env["res.partner"].with_user(plain).create({"name": "Refusé"})
        staff = self._user("staff28758", "bf_merchant_district.group_district_user")
        env = self.env(user=staff, context={"allowed_company_ids": [self.company.id]})
        env["bf.merchant.occupation"].browse(self.o_books.id).trade_name = "Librairie M"
        newcomer = env["res.partner"].create({"name": "Nouveau commerce", "is_company": True})
        change = env["bf.merchant.occupation.change"].create({
            "premises_id": self.p_ground.id, "date_start": date(2026, 9, 1),
            "partner_id": newcomer.id})
        change.action_apply()
        self.assertEqual(self.p_ground.occupation_ids.filtered(
            lambda o: o.date_start == date(2026, 9, 1)).partner_id, newcomer)
        self.assertTrue(env["bf.merchant.levy"].search([("id", "=", self.levy.id)]))
        with self.assertRaises(AccessError):
            env["bf.merchant.levy"].browse(self.levy.id).rate_ground = 1.0

    def test_another_company_sees_nothing(self):
        other = self.env["res.company"].create({"name": "Autre SDC 28758"})
        manager = self._user("autre28758", "bf_merchant_district.group_district_manager",
                             company=other)
        env = self.env(user=manager, context={"allowed_company_ids": [other.id]})
        self.assertFalse(env["bf.merchant.premises"].search([("id", "=", self.p_ground.id)]))
        self.assertFalse(env["bf.merchant.levy"].search([("id", "=", self.levy.id)]))
        with self.assertRaises(AccessError):
            env["bf.merchant.occupation"].browse(self.o_books.id).read(["partner_id"])

    def test_a_contact_of_another_company_is_refused(self):
        other = self.env["res.company"].create({"name": "Autre SDC contacts 28758"})
        stranger = self.env["res.partner"].create({"name": "Ailleurs", "company_id": other.id})
        with self.assertRaises(UserError):
            self.b1.owner_id = stranger
        with self.assertRaises(UserError):
            self.o_books.partner_id = stranger

    def test_a_line_cannot_be_matched_outside_its_district(self):
        other = self.env["bf.merchant.district"].create({"name": "Autre",
                                                         "company_id": self.company.id})
        b = self.env["bf.merchant.building"].create({"district_id": other.id,
                                                     "street": "1 rue Ailleurs"})
        elsewhere = self.env["bf.merchant.premises"].create({"building_id": b.id})
        city_list = self._list("billing", "Matricule;Montant\n9741-23-9999-1-000-0000;1446\n")
        with self.assertRaises(ValidationError):
            city_list.line_ids.premises_id = elsewhere

    def test_staff_sees_no_button_it_would_be_refused(self):
        staff = self._user("voir28758", "bf_merchant_district.group_district_user")
        city_list = self._list("billing", "Matricule;Montant\n1;3\n")
        gap = city_list.gap_ids[:1].with_user(staff)
        self.assertFalse(gap.can_settle)
        with self.assertRaises(AccessError):
            gap.action_settle()
        self.assertTrue(city_list.gap_ids[:1].can_settle)

    def test_the_change_form_of_a_colleague_is_not_readable(self):
        alice = self._user("alice28758", "bf_merchant_district.group_district_user")
        bob = self._user("bob28758", "bf_merchant_district.group_district_user")
        form = self.env["bf.merchant.occupation.change"].with_user(alice).create({
            "premises_id": self.p_ground.id, "partner_id": self.cafe.id})
        seen = self.env["bf.merchant.occupation.change"].with_user(bob).search(
            [("id", "=", form.id)])
        self.assertFalse(seen)
        rule = self.env.ref("bf_merchant_district.rule_occupation_change_owner")
        self.assertTrue(rule["global"])
