import base64
from datetime import date, datetime

from freezegun import freeze_time

from odoo import fields

from odoo.exceptions import AccessError, UserError
from odoo.tests import TransactionCase, tagged


@tagged("post_install", "-at_install")
@freeze_time("2026-12-16 12:00:00")  # the cases read « today » (reinstated, delegates)
class TestDistrictMembership(TransactionCase):
    """Every case runs as the district's people, never as the administrator."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.env = cls.env(context=dict(cls.env.context, tracking_disable=True,
                                       mail_create_nolog=True, no_reset_password=True))
        cls.company = cls.env["res.company"].create({"name": "SDC adhésions 28758"})
        cls.env.user.company_ids |= cls.company

        def user(login, group):
            return cls.env["res.users"].create({
                "name": login, "login": login, "company_id": cls.company.id,
                "company_ids": [(6, 0, [cls.company.id])],
                "groups_id": [(6, 0, [cls.env.ref("base.group_user").id,
                                      cls.env.ref(group).id])]})

        cls.manager = user("gest_mbr28758", "bf_merchant_district.group_district_manager")
        cls.staff = user("pers_mbr28758", "bf_merchant_district.group_district_user")
        cls.genv = cls.env(user=cls.manager, context=dict(
            cls.env.context, allowed_company_ids=[cls.company.id]))
        cls.senv = cls.env(user=cls.staff, context=dict(
            cls.env.context, allowed_company_ids=[cls.company.id]))
        env = cls.genv
        Partner = env["res.partner"]
        cls.chain = Partner.create({"name": "Boulangeries Rivard inc.", "is_company": True,
                                    "company_id": cls.company.id})
        cls.books = Partner.create({"name": "Librairie Verval ltée", "is_company": True,
                                    "company_id": cls.company.id})
        cls.shoes = Partner.create({"name": "Chaussures Fictif", "is_company": True,
                                    "company_id": cls.company.id})
        cls.cafe = Partner.create({"name": "Café du Coin", "is_company": True,
                                   "company_id": cls.company.id})
        cls.district = env["bf.merchant.district"].create({
            "name": "Promenade adhésions", "company_id": cls.company.id})
        cls.district.action_create_membership_type()
        Building = env["bf.merchant.building"]
        b1 = Building.create({"district_id": cls.district.id, "street": "2650 rue Verval",
                              "roll_number": "1111", "nonres_value": 1000000.0,
                              "total_area": 300.0})
        b2 = Building.create({"district_id": cls.district.id, "street": "2700 rue Verval",
                              "roll_number": "2222", "nonres_value": 400000.0,
                              "total_area": 200.0})
        Premises = env["bf.merchant.premises"]
        cls.p1 = Premises.create({"building_id": b1.id, "unit_label": "1", "area": 100.0})
        cls.p2 = Premises.create({"building_id": b1.id, "unit_label": "2", "area": 100.0})
        cls.p3 = Premises.create({"building_id": b1.id, "unit_label": "3", "area": 100.0})
        cls.p4 = Premises.create({"building_id": b2.id, "area": 200.0})
        Occupation = env["bf.merchant.occupation"]
        start = date(2020, 1, 1)
        # One business, two premises: two establishments, two votes.
        cls.o1 = Occupation.create({"premises_id": cls.p1.id, "partner_id": cls.chain.id,
                                    "trade_name": "Rivard Verval", "date_start": start})
        cls.o2 = Occupation.create({"premises_id": cls.p2.id, "partner_id": cls.chain.id,
                                    "trade_name": "Rivard Express", "date_start": start})
        cls.o3 = Occupation.create({"premises_id": cls.p3.id, "partner_id": cls.books.id,
                                    "date_start": start})
        cls.o4 = Occupation.create({"premises_id": cls.p4.id, "partner_id": cls.shoes.id,
                                    "date_start": start})
        cls.levy = env["bf.merchant.levy"].create({
            "district_id": cls.district.id, "year": 2026, "rate_ground": 0.3615,
            "rate_other": 0.2530, "minimum": 300.0})
        cls.levy.action_simulate()
        cls.levy.action_adopt()

    def _list(self, kind, text):
        city_list = self.genv["bf.merchant.city.list"].create({
            "levy_id": self.levy.id, "kind": kind, "filename": "liste.csv",
            "file": base64.b64encode(text.encode())})
        city_list.action_import()
        return city_list

    def _paid(self, rows):
        """Bill everybody, then pay as the rows say: (premises roll and suite, amount)."""
        billing = ["Matricule;Local;Montant"]
        for line in self.levy.line_ids:
            roll = line.premises_id.building_id.roll_number
            billing.append("%s;%s;%s" % (roll, line.premises_id.unit_label or "", line.fee))
        self._list("billing", "\n".join(billing) + "\n")
        payers = self._list("payers", "Matricule;Local;Montant payé\n" + "".join(
            "%s;%s;%s\n" % row for row in rows))
        payers.action_record_payments()
        return payers

    def _voters(self, record_date, meeting=datetime(2026, 4, 15, 19, 0)):
        assembly = self.genv["bf.membership.assembly"].create({
            "name": "Assemblée annuelle 2026", "company_id": self.company.id,
            "date": meeting, "record_date": record_date})
        assembly.action_build_voters()
        return assembly.voter_ids

    def _move(self, premises, day, partner=None, env=None):
        change = (env or self.senv)["bf.merchant.occupation.change"].create({
            "premises_id": premises.id, "date_start": day,
            "partner_id": partner.id if partner else False, "vacant_only": not partner})
        change.action_apply()
        return self.genv["bf.merchant.occupation"].search(
            [("premises_id", "=", premises.id), ("date_start", "=", day)])

    def _fee(self, premises):
        return self.levy.line_ids.filtered(lambda l: l.premises_id == premises).fee

    def _membership(self, occupation):
        return self.genv["bf.membership"].search([("occupation_id", "=", occupation.id)])

    def test_one_membership_per_establishment_and_once(self):
        self.levy.action_create_memberships()
        memberships = self.levy.membership_ids
        self.assertEqual(len(memberships), 4)
        self.assertEqual(len(memberships.partner_id), 4, "one contact per establishment")
        self.assertEqual(self._membership(self.o1).partner_id.parent_id, self.chain)
        self.assertEqual(set(memberships.mapped("payment_state")), {"to_pay"})
        self.assertEqual(memberships[0].date_start, date(2026, 1, 1))
        self.assertEqual(memberships[0].date_end, date(2026, 12, 31))
        self.levy.action_create_memberships()
        self.assertEqual(len(self.levy.membership_ids), 4, "run again, nothing doubles")

    def test_a_business_with_two_premises_weighs_two_votes_and_only_payers_vote(self):
        self.levy.action_create_memberships()
        fee = {line.premises_id: line.fee for line in self.levy.line_ids}
        payers = self._paid([("1111", "1", fee[self.p1]), ("1111", "2", fee[self.p2]),
                             ("1111", "3", 6.0)])
        self.assertEqual(self._membership(self.o1).city_list_id, payers)
        self.assertEqual(self._membership(self.o1).payment_source, "city")
        self.assertEqual(self._membership(self.o3).payment_state, "to_pay", "paid in part")
        self.assertEqual(self._membership(self.o4).payment_state, "to_pay", "not paid")
        voters = self._voters(date(2026, 3, 1))
        self.assertEqual(voters.premises_id, self.p1 | self.p2)
        self.assertEqual(len(voters.filtered(
            lambda v: v.member_id.parent_id == self.chain)), 2)

    def test_the_successor_of_a_paid_establishment_votes_and_the_leaver_not(self):
        self.levy.action_create_memberships()
        fee = {line.premises_id: line.fee for line in self.levy.line_ids}
        self._paid([("2222", "", fee[self.p4])])
        change = self.senv["bf.merchant.occupation.change"].create({
            "premises_id": self.p4.id, "date_start": date(2026, 2, 1),
            "partner_id": self.cafe.id})
        change.action_apply()
        leaver = self._membership(self.o4)
        self.assertEqual(leaver.state, "withdrawn")
        self.assertEqual(leaver.withdrawal_date, date(2026, 2, 1))
        newcomer = self.genv["bf.merchant.occupation"].search(
            [("premises_id", "=", self.p4.id), ("date_start", "=", date(2026, 2, 1))])
        successor = self._membership(newcomer)
        self.assertEqual(successor.successor_of_id, leaver)
        self.assertEqual(successor.payment_state, "paid")
        self.assertEqual(successor.payment_source, "succession")
        voters = self._voters(date(2026, 3, 1))
        self.assertEqual(voters.premises_id, self.p4)
        self.assertEqual(voters.member_id, newcomer.establishment_partner_id)

    def test_an_unpaid_establishment_passes_its_debt_not_a_vote(self):
        self.levy.action_create_memberships()
        newcomer = self._move(self.p4, date(2026, 2, 1), self.cafe)
        self.assertEqual(self._membership(newcomer).payment_state, "to_pay")
        self.assertFalse(self._voters(date(2026, 3, 1)), "nobody paid, nobody votes")
        self._paid([("2222", "", self._fee(self.p4))])
        self.assertEqual(self._membership(newcomer).payment_state, "paid",
                         "the city's payment settles the premises, successor included")
        self.assertEqual(self._membership(newcomer).payment_source, "succession")
        self.assertEqual(self._membership(self.o4).payment_source, "city")

    def test_a_premises_left_vacant_ends_its_membership(self):
        self.levy.action_create_memberships()
        change = self.senv["bf.merchant.occupation.change"].create({
            "premises_id": self.p3.id, "date_start": date(2026, 2, 1),
            "vacant_only": True})
        change.action_apply()
        self.assertEqual(self._membership(self.o3).state, "withdrawn")
        self.assertFalse(self.genv["bf.membership"].search(
            [("premises_id", "=", self.p3.id), ("state", "!=", "withdrawn")]))

    def test_a_premises_vacant_on_the_first_day_has_no_membership(self):
        self.levy.action_reopen()
        self.o4.date_end = date(2025, 12, 31)
        self.levy.action_simulate()
        self.levy.action_adopt()
        self.levy.action_create_memberships()
        self.assertFalse(self._membership(self.o4))
        self.assertEqual(len(self.levy.membership_ids), 3)

    def test_a_levy_that_gave_memberships_is_not_reopened(self):
        self.levy.action_create_memberships()
        with self.assertRaises(UserError):
            self.levy.action_reopen()

    def test_the_daily_pass_neither_renews_nor_reminds_an_establishment(self):
        self.company.sudo().write({"membership_auto_renewal": True,
                                   "membership_reminders": True})
        self.levy.action_create_memberships()
        fee = {line.premises_id: line.fee for line in self.levy.line_ids}
        self._paid([("2222", "", fee[self.p4])])
        membership = self._membership(self.o4)
        self.assertEqual(membership.state, "active")
        # The witness: an ordinary membership of the same company, due the same day,
        # is renewed and reminded. Without it, a pass that renews nothing would pass.
        plain_type = self.genv["bf.membership.type"].create({
            "name": "Membre sympathisant", "company_id": self.company.id,
            "member_kind": "person", "period_mode": "fixed", "period_start_month": "1",
            "period_start_day": 1, "duration_months": 12, "renewal_days_before": 0})
        person = self.genv["res.partner"].create({"name": "Lise Sympathisante",
                                                  "email": "lise@example.com",
                                                  "company_id": self.company.id})
        plain = self.genv["bf.membership"].create({
            "partner_id": person.id, "type_id": plain_type.id,
            "company_id": self.company.id, "date_start": date(2026, 1, 1)})
        plain.action_mark_paid()
        self.assertEqual(plain.state, "active")
        self.assertEqual(plain.date_end, membership.date_end)
        last_day = membership.date_end
        Membership = self.env["bf.membership"]
        Membership._create_due_renewals(self.company, last_day)
        Membership._send_due_reminders(self.company, last_day)
        self.assertTrue(plain.sudo().renewal_ids, "the witness is renewed")
        self.assertTrue(plain.sudo().reminder_stage, "the witness is reminded")
        self.assertFalse(membership.sudo().renewal_ids)
        self.assertFalse(membership.sudo().reminder_stage)
        with self.assertRaisesRegex(UserError, "is not renewed"):
            membership.action_renew()

    def test_the_staff_records_moves_but_does_not_create_memberships(self):
        with self.assertRaises(AccessError):
            self.senv["bf.merchant.levy"].browse(self.levy.id).action_create_memberships()
        self.assertFalse(self.levy.membership_ids)
        bare = self.genv["bf.merchant.district"].create({"name": "Sans catégorie",
                                                         "company_id": self.company.id})
        with self.assertRaises(AccessError):
            self.senv["bf.merchant.district"].browse(bare.id).action_create_membership_type()
        self.assertFalse(bare.membership_type_id)
        self.levy.action_create_memberships()
        mine = self.senv["bf.membership"].browse(self._membership(self.o1).id)
        with self.assertRaises(UserError):  # AccessError is a UserError
            mine.action_mark_paid()
        self.assertEqual(self._membership(self.o1).payment_state, "to_pay")
        self.assertFalse(self.senv.user.has_group("bf_membership.group_membership_user"))
        person = self.genv["res.partner"].create({"name": "Lise Sympathisante",
                                                  "company_id": self.company.id})
        plain_type = self.genv["bf.membership.type"].create({
            "name": "Membre sympathisant", "company_id": self.company.id,
            "member_kind": "person"})
        plain = self.genv["bf.membership"].create({
            "partner_id": person.id, "type_id": plain_type.id, "company_id": self.company.id,
            "date_start": date(2026, 1, 1)})
        seen = self.senv["bf.membership"].search([])
        self.assertIn(mine, seen)
        self.assertNotIn(plain, seen, "the staff reads the establishments only")

    def test_nobody_gives_or_takes_an_establishment_vote_by_hand(self):
        self.levy.action_create_memberships()
        membership = self._membership(self.o1)
        with self.assertRaises(UserError):
            membership.action_mark_paid()
        with self.assertRaises(UserError):
            membership.action_exempt()
        with self.assertRaises(UserError):
            membership.write({"payment_state": "paid"})
        with self.assertRaises(UserError):
            membership.write({"partner_id": self.cafe.id})
        with self.assertRaises(UserError):
            membership._withdraw(date(2026, 3, 1), "à la main")
        with self.assertRaises(UserError):
            membership.with_context(bf_merchant_district_own=True).write(
                {"payment_state": "paid"})
        with self.assertRaises(UserError):
            self.genv["bf.membership"].create({
                "partner_id": self.cafe.id, "type_id": self.district.membership_type_id.id,
                "company_id": self.company.id, "date_start": date(2026, 1, 1),
                "payment_state": "paid"})
        with self.assertRaises(UserError):
            membership.action_refuse()
        with self.assertRaises(UserError):
            membership.unlink()
        self._move(self.p4, date(2026, 2, 1), self.cafe)
        leaver = self._membership(self.o4)
        self.assertTrue(leaver._never_member(), "withdrawn, never paid: bf_membership lets it go")
        with self.assertRaisesRegex(UserError, "not deleted by hand"):
            leaver.unlink()
        with self.assertRaises(UserError):
            self.levy.write({"memberships_created": False})
        self.assertEqual(membership.payment_state, "to_pay")
        self.assertEqual(membership.state, "waiting")

    def test_the_category_follows_the_fiscal_year(self):
        membership_type = self.district.membership_type_id
        self.assertEqual(membership_type.member_kind, "organization")
        self.assertTrue(membership_type.voting)
        self.assertEqual(membership_type.admission, "automatic")
        other = self.genv["bf.merchant.district"].create({
            "name": "Autre promenade", "company_id": self.company.id,
            "fiscal_start_month": "4"})
        other.action_create_membership_type()
        self.assertEqual(other.membership_type_id.period_start_month, "4")
        other.write({"fiscal_start_month": "7"})
        self.assertEqual(other.membership_type_id.period_start_month, "7")

    def test_memberships_wait_for_the_adopted_levy_and_payments_for_payers(self):
        draft = self.genv["bf.merchant.levy"].create({"district_id": self.district.id,
                                                      "year": 2027, "rate_ground": 1.0,
                                                      "rate_other": 1.0})
        with self.assertRaises(UserError):
            draft.action_create_memberships()
        self.levy.action_create_memberships()
        billing = self._list("billing", "Matricule;Montant\n2222;1446\n")
        with self.assertRaisesRegex(UserError, "list of payers"):
            billing.action_record_payments()

    def test_the_contact_person_carries_the_vote_unless_someone_already_does(self):
        Partner = self.genv["res.partner"]
        owner = Partner.create({"name": "Marie Rivard", "parent_id": self.chain.id,
                                "company_id": self.company.id})
        manager = Partner.create({"name": "Paul Gérant", "parent_id": self.chain.id,
                                  "company_id": self.company.id})
        stranger = Partner.create({"name": "Personne d'ailleurs", "parent_id": self.books.id,
                                   "company_id": self.company.id})
        self.o1.contact_id = owner
        self.o3.contact_id = self.books
        self.levy.action_create_memberships()
        first = self._membership(self.o1).partner_id
        self.assertEqual(first._voting_representatives(fields.Date.context_today(self.genv.user)), owner)
        self.assertFalse(self._membership(self.o3).partner_id.delegate_ids,
                         "a business is not a delegate")
        self.assertFalse(self._membership(self.o2).partner_id.delegate_ids,
                         "no contact person, nobody is named")
        self.o1.contact_id = manager
        self.assertEqual(first._voting_representatives(fields.Date.context_today(self.genv.user)), owner,
                         "a delegate already named is not replaced")
        self.o2.contact_id = stranger
        self.assertFalse(self._membership(self.o2).partner_id.delegate_ids,
                         "the contact person of another business does not vote here")
        self.o2.contact_id = manager
        self.assertEqual(self._membership(self.o2).partner_id._voting_representatives(
            fields.Date.context_today(self.genv.user)), manager, "named later, when the contact person is entered")

    def test_a_move_entered_before_the_memberships_goes_to_the_successor(self):
        newcomer = self._move(self.p4, date(2026, 2, 1), self.cafe)
        self.levy.action_create_memberships()
        leaver, successor = self._membership(self.o4), self._membership(newcomer)
        self.assertFalse(self._voters(date(2026, 1, 15)), "unpaid: the successor holds no vote")
        self.assertEqual((leaver.state, leaver.withdrawal_date), ("withdrawn", date(2026, 2, 1)))
        self.assertEqual(successor.successor_of_id, leaver)
        self._paid([("2222", "", self._fee(self.p4))])
        voters = self._voters(date(2026, 3, 1))
        self.assertEqual(voters.member_id, newcomer.establishment_partner_id)

    def test_the_successor_holds_the_vote_of_a_reference_date_before_the_move(self):
        self.levy.action_create_memberships()
        self._paid([("2222", "", self._fee(self.p4))])
        newcomer = self._move(self.p4, date(2026, 2, 1), self.cafe)
        voters = self._voters(date(2026, 1, 15))
        self.assertEqual(voters.member_id, newcomer.establishment_partner_id)
        self.assertEqual(voters.premises_id, self.p4)

    def test_the_order_the_moves_are_entered_in_does_not_change_the_members(self):
        self.levy.action_create_memberships()
        self._paid([("2222", "", self._fee(self.p4))])
        self._move(self.p4, date(2026, 2, 1))
        newcomer = self.genv["bf.merchant.occupation"].create({
            "premises_id": self.p4.id, "partner_id": self.cafe.id,
            "date_start": date(2026, 3, 1)})
        successor = self._membership(newcomer)
        self.assertEqual(successor.successor_of_id, self._membership(self.o4))
        self.assertEqual(successor.payment_state, "paid")
        self.assertEqual(self._voters(date(2026, 1, 15)).member_id,
                         newcomer.establishment_partner_id)
        self.assertFalse(self._voters(date(2026, 1, 15), datetime(2026, 2, 15, 19, 0)),
                         "vacant on the day of the assembly: nobody votes for it")

    def test_a_move_of_the_next_year_leaves_this_year_alone(self):
        self.levy.action_create_memberships()
        newcomer = self._move(self.p4, date(2027, 2, 1), self.cafe)
        self.assertEqual(self._membership(self.o4).state, "waiting")
        self.assertFalse(self._membership(newcomer))

    def test_a_corrected_move_moves_the_memberships_with_it(self):
        self.levy.action_create_memberships()
        self._paid([("2222", "", self._fee(self.p4))])
        newcomer = self._move(self.p4, date(2026, 2, 1), self.cafe)
        self.o4.date_end = date(2026, 1, 20)
        newcomer.date_start = date(2026, 1, 21)
        self.assertEqual(self._membership(self.o4).withdrawal_date, date(2026, 1, 21))
        self.assertEqual(self._membership(newcomer).date_start, date(2026, 1, 21))
        successor = self._membership(newcomer)
        newcomer.unlink()
        self.assertEqual(successor.state, "withdrawn", "the deleted move gives no vote")
        self.o4.date_end = False
        leaver = self._membership(self.o4)
        self.assertEqual((leaver.state, leaver.withdrawal_date), ("active", False))
        voters = self._voters(date(2026, 3, 1))
        self.assertEqual(len(voters), 1)
        self.assertEqual(voters.member_id, leaver.partner_id)

    def test_payments_follow_the_lists_both_ways_and_only_once_matched(self):
        self.levy.action_create_memberships()
        self._paid([("2222", "", self._fee(self.p4))])
        self.assertEqual(self._membership(self.o4).payment_state, "paid")
        corrected = self._list("billing", "Matricule;Montant\n2222;%s\n" % (
            self._fee(self.p4) + 500))
        payers = self.genv["bf.merchant.city.list"].search(
            [("levy_id", "=", self.levy.id), ("kind", "=", "payers")])
        payers.action_record_payments()
        self.assertEqual(self._membership(self.o4).payment_state, "to_pay",
                         "the corrected list bills more than was paid")
        self.assertTrue(corrected)
        stray = self._list("payers", "Matricule;Montant payé\n9999;300\n")
        with self.assertRaises(UserError):
            stray.action_record_payments()

    def test_a_list_of_payers_alone_is_read_against_the_levy(self):
        self.levy.action_create_memberships()
        payers = self._list("payers", "Matricule;Local;Montant payé\n1111;3;6\n2222;;%s\n" % (
            self._fee(self.p4)))
        payers.action_record_payments()
        self.assertEqual(self._membership(self.o3).payment_state, "to_pay", "6 $ is a part")
        self.assertEqual(self._membership(self.o4).payment_state, "paid")
        rest = self._list("payers", "Matricule;Local;Montant payé\n1111;3;%s\n" % (
            self._fee(self.p3) - 6))
        rest.action_record_payments()
        self.assertEqual(self._membership(self.o3).city_list_id, rest)
        self.assertEqual(self._membership(self.o4).city_list_id, payers,
                         "each membership names the list that paid it")

    def test_a_forged_context_hides_nothing(self):
        self.levy.action_create_memberships()
        Membership = self.genv["bf.membership"].with_context(bf_merchant_district_skip=True)
        self.assertEqual(len(Membership.search([("levy_id", "=", self.levy.id)])), 4)

    def test_the_delegate_leaves_with_the_occupant(self):
        owner = self.genv["res.partner"].create({"name": "Marie Rivard", "parent_id": self.chain.id,
                                                 "company_id": self.company.id})
        self.o1.contact_id = owner
        self.levy.action_create_memberships()
        establishment = self._membership(self.o1).partner_id
        self._move(self.p1, date(2027, 3, 1), self.cafe)
        self.assertEqual(establishment.delegate_ids.date_to, date(2027, 2, 28))

    def test_a_resync_after_a_deleted_membership_does_not_break(self):
        self.levy.action_create_memberships()
        newcomer = self._move(self.p4, date(2026, 6, 1), self.cafe)
        newcomer.date_start = date(2027, 2, 1)
        self.assertFalse(self._membership(newcomer).successor_of_id,
                         "out of the chain, it succeeds nobody")
        self._paid([("2222", "", self._fee(self.p4))])
        self.o4.date_end = date(2026, 5, 15)
        self.o4.date_end = date(2026, 5, 20)
        self.levy.action_create_memberships()
        self.assertFalse(self._membership(newcomer),
                         "out of the chain, never paid, never a member: it goes")
        self.assertEqual(self._membership(self.o4).withdrawal_date, date(2026, 5, 21))

    def test_a_move_deleted_by_mistake_passes_no_vote(self):
        self.levy.action_create_memberships()
        self._paid([("2222", "", self._fee(self.p4))])
        # Entered before the real newcomer: a phantom link would be met first.
        mistake = self._move(self.p4, date(2026, 2, 1), self.shoes)
        mistake_membership = self._membership(mistake)
        mistake.unlink()
        self.assertFalse(mistake_membership.successor_of_id)
        self.o4.date_end = date(2026, 2, 28)
        newcomer = self.genv["bf.merchant.occupation"].create({
            "premises_id": self.p4.id, "partner_id": self.cafe.id,
            "date_start": date(2026, 3, 1)})
        self.assertEqual(self._voters(date(2026, 1, 15)).member_id,
                         newcomer.establishment_partner_id)
        # Even if a link to the first occupant came back (an old base, a restore), the
        # membership dropped out of the chain passes no vote.
        mistake_membership._own().write({"successor_of_id": self._membership(self.o4).id})
        self.assertEqual(self._voters(date(2026, 1, 15), datetime(2026, 7, 2, 19, 0)).member_id,
                         newcomer.establishment_partner_id)

    def test_an_assembly_after_the_year_follows_who_is_still_there(self):
        self.levy.action_create_memberships()
        self._paid([("2222", "", self._fee(self.p4))])
        self._move(self.p4, date(2027, 1, 6), self.cafe)
        voters = self._voters(date(2026, 12, 15), datetime(2027, 1, 20, 19, 0))
        self.assertFalse(voters, "the occupant of 2026 left before the assembly")
        self.assertTrue(self._voters(date(2026, 12, 15), datetime(2027, 1, 3, 19, 0)))

    def test_the_successor_votes_through_its_delegate_of_the_day(self):
        self.levy.action_create_memberships()
        self._paid([("2222", "", self._fee(self.p4))])
        boss = self.genv["res.partner"].create({"name": "Chloé Café", "parent_id": self.cafe.id,
                                                "company_id": self.company.id})
        self.o4.date_end = date(2026, 1, 31)
        newcomer = self.genv["bf.merchant.occupation"].create({
            "premises_id": self.p4.id, "partner_id": self.cafe.id, "contact_id": boss.id,
            "date_start": date(2026, 2, 1)})
        voters = self._voters(date(2026, 1, 15))
        self.assertEqual(voters.member_id, newcomer.establishment_partner_id)
        self.assertEqual(voters.representative_id, boss)

    def test_a_premises_billed_twice_blocks_the_payments(self):
        self.levy.action_create_memberships()
        self._list("billing", "Matricule;Montant\n2222;%s\n2222;%s\n" % (
            self._fee(self.p4), self._fee(self.p4)))
        payers = self._list("payers", "Matricule;Montant payé\n2222;%s\n" % self._fee(self.p4))
        with self.assertRaisesRegex(UserError, "not matched with certainty"):
            payers.action_record_payments()

    def test_no_other_door_into_the_district_category(self):
        self.levy.action_create_memberships()
        friend = self.genv["res.partner"].create({"name": "Caisse populaire amie",
                                                  "is_company": True,
                                                  "company_id": self.company.id})
        plain_type = self.genv["bf.membership.type"].create({
            "name": "Membre sympathisant", "company_id": self.company.id,
            "member_kind": "organization"})
        plain = self.genv["bf.membership"].create({
            "partner_id": friend.id, "type_id": plain_type.id, "company_id": self.company.id,
            "date_start": date(2026, 1, 1)})
        with self.assertRaisesRegex(UserError, "not by hand"):
            plain.write({"type_id": self.district.membership_type_id.id})
        with self.assertRaises(UserError):
            self.genv["bf.membership"].with_context(
                default_type_id=self.district.membership_type_id.id).create({
                    "partner_id": self.cafe.id, "company_id": self.company.id,
                    "date_start": date(2026, 1, 1)})
        with self.assertRaises(UserError):
            self.district.membership_type_id.write({"voting": False})
        self.assertNotIn(plain_type, self.senv["bf.membership.type"].search([]))
        self.assertIn(self.district.membership_type_id, self.senv["bf.membership.type"].search([]))
        two = (self._membership(self.o1) | self._membership(self.o2)).partner_id
        with self.assertRaisesRegex(UserError, "is not merged"):
            self.genv["base.partner.merge.automatic.wizard"]._merge(two.ids, two[0])
        self.assertTrue(self.senv["bf.membership"].name_search("Rivard"),
                        "the staff finds an establishment by its name")

    def test_a_membership_dropped_from_the_chain_passes_no_vote(self):
        self.levy.action_create_memberships()
        self._paid([("2222", "", self._fee(self.p4))])
        mistake = self._move(self.p4, date(2026, 2, 1), self.shoes)
        dropped = self._membership(mistake)
        mistake.date_start = date(2027, 2, 1)
        self.assertEqual((dropped.state, dropped.withdrawal_date), ("withdrawn", dropped.date_start))
        self.o4.date_end = date(2026, 2, 28)
        newcomer = self.genv["bf.merchant.occupation"].create({
            "premises_id": self.p4.id, "partner_id": self.cafe.id,
            "date_start": date(2026, 3, 1), "date_end": date(2027, 1, 31)})
        # A link back to the first occupant (an old base, a restore) is met first, by date.
        dropped._own().write({"successor_of_id": self._membership(self.o4).id})
        self.assertEqual(self._voters(date(2026, 1, 15)).member_id,
                         newcomer.establishment_partner_id)
