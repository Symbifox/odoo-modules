"""Privacy dashboard: counters of the requests from persons concerned.

Added by inheritance, so `privacy_dashboard.py` and its view are left untouched. The counts
are read with the rights of whoever looks at the dashboard: the company rule applies.
"""
from datetime import timedelta

from odoo import api, fields, models

from .privacy_rights_request import OPEN_STATES

DUE_SOON_DAYS = 7
# How far back the "closed after the deadline" counter looks: a year of what went late.
CLOSED_LATE_DAYS = 365


class PrivacyDashboard(models.TransientModel):
    _inherit = "privacy.dashboard"

    rights_open = fields.Integer(
        string="Open requests from persons", compute="_compute_rights_stats")
    rights_due_soon = fields.Integer(
        string="Requests due within 7 days", compute="_compute_rights_stats")
    rights_overdue = fields.Integer(
        string="Overdue requests from persons", compute="_compute_rights_stats")
    rights_closed_late = fields.Integer(
        string="Requests closed after their deadline (12 months)",
        compute="_compute_rights_stats")

    @api.model
    def _rights_domains(self):
        today = fields.Date.context_today(self)
        is_open = [("state", "in", OPEN_STATES)]
        return {
            "rights_open": is_open,
            "rights_due_soon": is_open + [
                ("response_deadline", ">=", today),
                ("response_deadline", "<=", today + timedelta(days=DUE_SOON_DAYS))],
            "rights_overdue": is_open + [("response_deadline", "<", today)],
            # Closing a late request does not erase that it was late, whatever its
            # final state: it leaves the "overdue" counter and enters this one.
            "rights_closed_late": [
                ("closed_late", "=", True),
                ("closed_on", ">=", today - timedelta(days=CLOSED_LATE_DAYS))],
        }

    @api.model
    def _get_rights_stats(self):
        Request = self.env["privacy.rights.request"]
        return {name: Request.search_count(domain)
                for name, domain in self._rights_domains().items()}

    def _get_dashboard_stats(self):
        stats = super()._get_dashboard_stats()
        stats.update(self._get_rights_stats())
        return stats

    @api.depends_context("uid")
    def _compute_rights_stats(self):
        stats = self._get_rights_stats()
        for record in self:
            record.rights_open = stats["rights_open"]
            record.rights_due_soon = stats["rights_due_soon"]
            record.rights_overdue = stats["rights_overdue"]
            record.rights_closed_late = stats["rights_closed_late"]

    def _rights_action(self, name, key):
        return {
            "type": "ir.actions.act_window",
            "name": name,
            "res_model": "privacy.rights.request",
            "views": [[False, "list"], [False, "form"]],
            "domain": self._rights_domains()[key],
        }

    def action_view_rights_open(self):
        return self._rights_action(self.env._("Open requests from persons"), "rights_open")

    def action_view_rights_due_soon(self):
        return self._rights_action(
            self.env._("Requests due within 7 days"), "rights_due_soon")

    def action_view_rights_overdue(self):
        return self._rights_action(
            self.env._("Overdue requests from persons"), "rights_overdue")

    def action_view_rights_closed_late(self):
        return self._rights_action(
            self.env._("Requests closed after their deadline (12 months)"),
            "rights_closed_late")

    def action_new_rights_request(self):
        return {
            "type": "ir.actions.act_window",
            "name": self.env._("New request from a person"),
            "res_model": "privacy.rights.request",
            "views": [[False, "form"]],
            "target": "current",
        }
