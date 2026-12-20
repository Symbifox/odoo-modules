from odoo import api, models


class WorkDashboard(models.AbstractModel):
    """The hours entered in timesheets beside the reconstructed hours, on the overview.

    Two numbers for two uses, as on the days: no gap computed, no alert.
    """

    _inherit = "bf.work.dashboard"

    @api.model
    def bf_dashboard_data(self):
        data = super().bf_dashboard_data()
        if not data.get("hidden") and data["state"]["hours"]:
            data["entered"] = True
        return data

    @api.model
    def _bf_figures(self, days):
        return dict(super()._bf_figures(days), entered=round(sum(d.timesheet_hours for d in days), 2))
