"""The weekly reading on the overview of Working Time.

Read under the person's own rights (the week's record rule), only with "My
indicators" on: the same consent the reading is computed under. The last
complete week; the week under way is not a reading yet.
"""
from datetime import datetime, timedelta

from odoo import _, api, models
from odoo.tools.misc import format_date


def _duration(hours):
    minutes = round(abs(hours or 0) * 60)
    return f"{minutes} min" if minutes < 60 else f"{minutes // 60} h {minutes % 60:02d}"


def _delta(hours):
    """« +1 h 20 », « −35 min », or nothing when the weeks are alike to the minute."""
    if round((hours or 0) * 60) == 0:
        return ""
    return ("+" if hours > 0 else "\N{MINUS SIGN}") + _duration(hours)


class WorkDashboard(models.AbstractModel):
    _inherit = "bf.work.dashboard"

    @api.model
    def bf_dashboard_data(self):
        data = super().bf_dashboard_data()
        if data.get("hidden") or not data["state"].get("insights"):
            return data
        user = self.env["res.users"].browse(self.env.uid)
        today = datetime.now(self.env["bf.work.day"]._bf_tz(user)).date()
        monday = today - timedelta(days=today.weekday())
        week = self.env["bf.metronome.week"].search(
            [("user_id", "=", user.id), ("week_start", "<", monday)], order="week_start desc", limit=1)
        block = {
            "key": "bf_metronome_week",
            "title": _("Weekly reading (Metronome)"),
            "action": "bf_metronome.action_bf_metronome_week",
            "action_label": _("All my weeks"),
            "lines": [],
        }
        if not week:
            block["note"] = _("No complete week read yet: the reading of a week is ready once it has ended.")
            data["blocks"].append(block)
            return data
        block["note"] = _("Week of %(date)s, %(count)s day(s) read. Beside each figure, the change from the week before.",
                          date=format_date(self.env, week.week_start, date_format="d MMMM"), count=week.days_read)
        block["lines"] = [
            {"label": _("Reconstructed hours"), "hours": week.hours, "note": _delta(week.hours_delta)},
            {"label": _("In meetings"), "hours": week.meeting_hours,
             "note": " · ".join(filter(None, [_("%(share)s %% of the hours", share=round(week.meeting_share)),
                                               _delta(week.meeting_hours_delta)]))},
            {"label": _("Windows of 2 hours or more"), "value": str(week.focus_windows),
             "note": (("+" if week.focus_windows_delta > 0 else "\N{MINUS SIGN}") + str(abs(week.focus_windows_delta)))
             if week.focus_windows_delta else ""},
        ]
        if week.protected_hours:
            block["lines"].append({"label": _("Hours protected by routines"), "hours": week.protected_hours,
                                   "note": _("%(kept)s kept free of meetings", kept=_duration(week.protected_kept_hours))})
        if week.pomodoros_done or week.pomodoros_interrupted:
            block["lines"].append({"label": _("Pomodoros completed"), "value": str(week.pomodoros_done),
                                   "note": _("%(count)s interrupted", count=week.pomodoros_interrupted)})
        if week.emails_sent:
            block["lines"].append({"label": _("Emails sent"), "value": str(week.emails_sent),
                                   "note": _("%(count)s outside working hours", count=week.emails_sent_outside)})
        data["blocks"].append(block)
        return data
