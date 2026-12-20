from datetime import date

from odoo.tests import tagged

from odoo.addons.bf_work_hours.tests.common import WorkHoursCase


@tagged("post_install", "-at_install")
class TestTwoNumbers(WorkHoursCase):

    def test_entered_hours_beside_reconstructed_hours(self):
        employee = self.env["hr.employee"].sudo().create({"name": "WH Alice", "user_id": self.alice.id})
        project = self.env["project.project"].sudo().create({"name": "WH project", "allow_timesheets": True})
        day = date.today()
        Line = self.env["account.analytic.line"].sudo()
        Line.create({"name": "a", "project_id": project.id, "employee_id": employee.id, "date": day, "unit_amount": 6})
        Line.create({"name": "b", "project_id": project.id, "employee_id": employee.id, "date": day, "unit_amount": 5})
        self.activate(self.alice, granted_at="2020-01-01 00:00:00")
        record = self.Day._bf_compute(self.alice, [day])
        self.assertAlmostEqual(record.timesheet_hours, 11.0)
        self.assertFalse(record.hours, "No trace: the entered hours never fill the reconstructed ones.")

    def test_entered_hours_on_the_overview(self):
        """The overview shows the entered hours beside the reconstructed ones, week by week."""
        from datetime import datetime, timedelta
        from zoneinfo import ZoneInfo

        from odoo.addons.bf_work_hours.tests.common import acting_as

        employee = self.env["hr.employee"].sudo().create({"name": "WH Alice", "user_id": self.alice.id})
        project = self.env["project.project"].sudo().create({"name": "WH project", "allow_timesheets": True})
        today = datetime.now(ZoneInfo("America/Montreal")).date()
        self.env["account.analytic.line"].sudo().create({"name": "a", "project_id": project.id,
                                                         "employee_id": employee.id, "date": today, "unit_amount": 7})
        self.activate(self.alice, granted_at=datetime.now() - timedelta(days=30))
        self.Day._bf_compute(self.alice, [today])
        with acting_as(self.alice.id):
            data = self.env["bf.work.dashboard"].with_user(self.alice).bf_dashboard_data()
        self.assertTrue(data["entered"])
        self.assertAlmostEqual(data["weeks"][-1]["entered"], 7.0)
        self.assertAlmostEqual(data["week_now"]["entered"], 7.0)
        self.assertFalse(data["weeks"][-1]["hours"], "No trace: the entered hours never fill the reconstructed ones.")
