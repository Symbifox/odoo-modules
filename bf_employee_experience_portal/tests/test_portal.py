import re

from dateutil.relativedelta import relativedelta

from odoo import fields
from odoo.tests import HttpCase, new_test_user, tagged


@tagged("post_install", "-at_install")
class TestPortal(HttpCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.today = fields.Date.context_today(cls.env["hr.employee"])
        company = cls.env.company
        cls.me_user = new_test_user(cls.env, login="ex_moi", groups="base.group_user")
        cls.other_user = new_test_user(cls.env, login="ex_autre", groups="base.group_user")
        cls.lonely_user = new_test_user(cls.env, login="ex_sans_fiche", groups="base.group_user")
        cls.me = cls.env["hr.employee"].create({
            "name": "Moi Essai", "user_id": cls.me_user.id, "company_id": company.id,
        })
        cls.other = cls.env["hr.employee"].create({
            "name": "Autre Essai", "user_id": cls.other_user.id, "company_id": company.id,
        })
        Benefit = cls.env["bf.ex.benefit"]
        base = {"company_id": company.id, "category": "wellness", "cost_model": "per_use"}
        cls.gym = Benefit.create(dict(base, name="Gym (essai)"))
        cls.training = Benefit.create(dict(base, name="Formation (essai)", approval_required=True))
        cls.eap = Benefit.create(dict(base, name="Aide aux employés (essai)"))
        cls.not_mine = Benefit.create(dict(base, name="Voiture (essai)"))
        start = cls.today - relativedelta(months=6)
        for employee, benefits in ((cls.me, cls.gym | cls.training), (cls.other, cls.eap | cls.not_mine)):
            for benefit in benefits:
                cls.env["bf.ex.entitlement"].create({
                    "employee_id": employee.id, "benefit_id": benefit.id,
                    "source": "manual", "reason": "Essai.", "date_start": start,
                })
        # Un usage de l'autre personne, qui touche la santé : ne doit jamais fuir.
        cls.env["bf.ex.usage"].create({
            "employee_id": cls.other.id, "benefit_id": cls.eap.id,
            "date": cls.today, "note": "SECRET-AUTRE", "state": "confirmed",
        })

    def _csrf(self):
        page = self.url_open("/my/benefits")
        return re.search(r'name="csrf_token" value="([^"]+)"', page.text).group(1)

    def test_page_shows_mine_and_never_theirs(self):
        self.authenticate("ex_moi", "ex_moi")
        page = self.url_open("/my/benefits")
        self.assertEqual(page.status_code, 200)
        self.assertIn("Gym (essai)", page.text)
        self.assertIn("Formation (essai)", page.text)
        self.assertNotIn("SECRET-AUTRE", page.text)
        # L'avantage de l'autre personne apparaît au catalogue, pas dans mes droits.
        rights = page.text.split("Ce à quoi j'ai droit")[1].split("Mes demandes")[0]
        self.assertNotIn("Aide aux employés (essai)", rights)

    def test_claim_is_created_for_me_whatever_the_form_says(self):
        self.authenticate("ex_moi", "ex_moi")
        self.url_open("/my/benefits/claim", data={
            "csrf_token": self._csrf(), "benefit_id": self.training.id,
            "amount": "250", "motivation": "Cours du soir", "employee_id": self.other.id,
        })
        claim = self.env["bf.ex.claim"].search([("benefit_id", "=", self.training.id)])
        self.assertEqual(len(claim), 1)
        self.assertEqual(claim.employee_id, self.me)
        self.assertEqual(claim.state, "submitted")

    def test_claim_outside_my_rights_is_refused(self):
        self.authenticate("ex_moi", "ex_moi")
        answer = self.url_open("/my/benefits/claim", data={
            "csrf_token": self._csrf(), "benefit_id": self.not_mine.id,
        })
        self.assertIn("pas ouvert pour vous", answer.text)
        self.assertFalse(self.env["bf.ex.claim"].search([("benefit_id", "=", self.not_mine.id)]))

    def test_declared_usage_arrives_as_draft_from_portal(self):
        self.authenticate("ex_moi", "ex_moi")
        self.url_open("/my/benefits/usage", data={
            "csrf_token": self._csrf(), "benefit_id": self.gym.id,
            "date": fields.Date.to_string(self.today), "amount": "40",
            "state": "confirmed", "source": "manual",
        })
        usage = self.env["bf.ex.usage"].search([("benefit_id", "=", self.gym.id)])
        self.assertEqual(len(usage), 1)
        self.assertEqual((usage.employee_id, usage.state, usage.source), (self.me, "draft", "portal"))

    def test_usage_rules(self):
        self.authenticate("ex_moi", "ex_moi")
        csrf = self._csrf()
        future = fields.Date.to_string(self.today + relativedelta(days=3))
        answer = self.url_open("/my/benefits/usage", data={
            "csrf_token": csrf, "benefit_id": self.gym.id, "date": future,
        })
        self.assertIn("Vérifiez la date", answer.text)
        answer = self.url_open("/my/benefits/usage", data={
            "csrf_token": csrf, "benefit_id": self.training.id,
        })
        self.assertIn("pas ouvert pour vous", answer.text, "Une formation passe par une demande.")
        answer = self.url_open("/my/benefits/usage", data={
            "csrf_token": csrf, "benefit_id": self.eap.id,
        })
        self.assertIn("pas ouvert pour vous", answer.text)
        self.assertFalse(self.env["bf.ex.usage"].search([("source", "=", "portal")]))

    def test_statement_is_mine(self):
        self.authenticate("ex_moi", "ex_moi")
        answer = self.url_open("/my/benefits/statement")
        self.assertEqual(answer.status_code, 200)
        body = answer.content.decode(errors="ignore")
        self.assertIn("Moi Essai", body)
        self.assertNotIn("Autre Essai", body)

    def test_account_without_employee(self):
        self.authenticate("ex_sans_fiche", "ex_sans_fiche")
        page = self.url_open("/my/benefits")
        self.assertIn("Aucune fiche employé", page.text)

    def test_refusal_reason_shown_only_when_refused(self):
        claim = self.env["bf.ex.claim"].create({
            "employee_id": self.me.id, "benefit_id": self.training.id,
            "refusal_reason": "MOTIF-VISIBLE",
        })
        claim.action_submit()
        self.authenticate("ex_moi", "ex_moi")
        self.assertNotIn("MOTIF-VISIBLE", self.url_open("/my/benefits").text)
        claim.action_refuse()
        self.assertIn("MOTIF-VISIBLE", self.url_open("/my/benefits").text)

    def test_home_counter(self):
        self.authenticate("ex_moi", "ex_moi")
        answer = self.opener.post(
            "%s/my/counters" % self.base_url(),
            json={"jsonrpc": "2.0", "method": "call", "params": {"counters": ["ex_benefit_count"]}},
        )
        self.assertEqual(answer.json()["result"]["ex_benefit_count"], 2)
