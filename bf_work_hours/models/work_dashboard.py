"""The overview of Working Time: the person's own figures, at a glance.

What the screen shows comes from here, computed from the person's own days and
nothing else: no colleague's days, even shared, and no raw traces. The days are
read under the person's own rights (never in sudo), so the record rules of the
module still decide. Figures, never a judgement: no score, no threshold, no
colour that says good or bad.
"""
from collections import defaultdict
from datetime import datetime, timedelta

from odoo import _, api, models
from odoo.exceptions import AccessError
from odoo.tools.misc import format_date

from .tools import acting_in_own_web_session, impersonating

WEEKS = 8
DAYS = 14
HEAT_DAYS = 28


class WorkDashboard(models.AbstractModel):
    _name = "bf.work.dashboard"
    _description = "Working time: overview"
    # bf_impersonate hides this from whoever impersonates the person.
    _gen_scope = "bf_work_hours"

    @api.model
    def bf_dashboard_data(self):
        """Everything the overview shows, for the reader alone.

        A public method, so callable over RPC: internal users only, and only in
        their own web session (not an API key, not an impersonation), like the
        rest of the module's screens. Elsewhere the screen says nothing.
        """
        if not self.env["res.users"].browse(self.env.uid)._is_internal():
            raise AccessError(_("Only internal users can do this."))
        if self.env.su or impersonating() or not acting_in_own_web_session(self.env):
            return {"hidden": True}
        user = self.env["res.users"].browse(self.env.uid)
        Consent = self.env["bf.work.consent"].sudo()
        active = {scope: user.id in Consent._bf_active_user_ids(scope)
                  for scope in ("hours", "insights", "history")}
        Day = self.env["bf.work.day"]
        today = datetime.now(Day._bf_tz(user)).date()
        data = {
            "hidden": False,
            "state": active,
            "today": today.isoformat(),
            "sources": [{"key": key, "label": label}
                        for key, label, _text in self.env["bf.work.collector"]._bf_source_descriptions()],
            "weeks": [], "week_now": None, "average": None, "days": [], "heat": None,
            "heat_renew": False, "indicators": None, "entered": False, "blocks": [],
        }
        if not active["hours"]:
            return data
        monday = today - timedelta(days=today.weekday())
        first = min(monday - timedelta(weeks=WEEKS - 1), today - timedelta(days=HEAT_DAYS))
        # The reader's own days, under their own rights.
        days = Day.search([("user_id", "=", user.id), ("date", ">=", first), ("date", "<=", today)])
        by_date = {day.date: day for day in days}
        data["weeks"] = self._bf_weeks(by_date, monday)
        data["week_now"] = self._bf_week_now(by_date, today, monday)
        data["average"] = self._bf_average(by_date, today)
        data["days"] = self._bf_days(by_date, today)
        if active["insights"]:
            # The hours of the day under a notice that names them only; else, the offer to renew.
            if Consent._bf_hours_of_day(user):
                data["heat"] = self._bf_heat(by_date, today)
            else:
                data["heat_renew"] = True
            data["indicators"] = self._bf_indicators(by_date, today, monday)
        return data

    # ------------------------------------------------------------------ blocks

    @api.model
    def _bf_figures(self, days):
        return {
            "hours": round(sum(d.hours for d in days), 2),
            "low": round(sum(d.hours_low for d in days), 2),
            "high": round(sum(d.hours_high for d in days), 2),
            "days": sum(1 for d in days if d.hours > 0),
        }

    @api.model
    def _bf_weeks(self, by_date, monday):
        """The last weeks, oldest first, the current one so far included."""
        weeks = []
        for back in range(WEEKS - 1, -1, -1):
            start = monday - timedelta(weeks=back)
            days = [by_date[d] for d in (start + timedelta(days=n) for n in range(7)) if d in by_date]
            weeks.append(dict(self._bf_figures(days), start=start.isoformat(),
                              label=format_date(self.env, start, date_format="d MMM"), current=back == 0))
        return weeks

    @api.model
    def _bf_week_now(self, by_date, today, monday):
        """This week so far, today included; and its complete days (Monday to yesterday)
        beside the same days of last week. Never a whole week against a few days, nor a
        day under way against a whole one: on Mondays, no comparison."""
        span = (today - monday).days + 1
        now = [by_date[d] for d in (monday + timedelta(days=n) for n in range(span)) if d in by_date]
        done = [d for d in now if d.date < today]
        last_monday = monday - timedelta(weeks=1)
        before = [by_date[d] for d in (last_monday + timedelta(days=n) for n in range(span - 1)) if d in by_date]
        return dict(self._bf_figures(now), days_in=span, days_done=span - 1,
                    done=self._bf_figures(done), before=self._bf_figures(before))

    @api.model
    def _bf_average(self, by_date, today):
        """Average of the days with some work over the last 4 weeks: how long a working day lasts.
        Complete days only: today is not over."""
        worked = [d for date, d in by_date.items()
                  if today - timedelta(days=HEAT_DAYS) <= date < today and d.hours > 0]
        if not worked:
            return None
        figures = self._bf_figures(worked)
        return {key: round(figures[key] / len(worked), 2) for key in ("hours", "low", "high")} | {"days": len(worked)}

    @api.model
    def _bf_days(self, by_date, today):
        out = []
        for back in range(DAYS - 1, -1, -1):
            date = today - timedelta(days=back)
            day = by_date.get(date)
            out.append({
                "date": date.isoformat(),
                "label": format_date(self.env, date, date_format="EEE d"),
                "weekend": date.weekday() >= 5,
                "hours": day.hours if day else 0.0,
                "low": day.hours_low if day else 0.0,
                "high": day.hours_high if day else 0.0,
                "sources": {k: v for k, v in (day.source_hours or {}).items() if v} if day else {},
            })
        return out

    @api.model
    def _bf_heat(self, by_date, today):
        """Average minutes in each hour of each weekday, over the days that carry them.

        Only days with the indicators on, and only those of the last 4 weeks: an
        average per weekday, so that one long evening does not become "my Tuesdays".
        """
        sums = [[0] * 24 for _ in range(7)]
        counts = [0] * 7
        read = 0
        for date, day in by_date.items():
            # Complete days only: today is not over.
            if date < today - timedelta(days=HEAT_DAYS) or date >= today or not day.insights_included:
                continue
            minutes = day.hour_minutes
            if not isinstance(minutes, list) or len(minutes) != 24:
                continue
            read += 1
            counts[date.weekday()] += 1
            for hour, value in enumerate(minutes):
                sums[date.weekday()][hour] += int(value or 0)
        if not read:
            return {"days": 0, "grid": [], "max": 0}
        grid = [[round(sums[w][h] / counts[w]) if counts[w] else 0 for h in range(24)] for w in range(7)]
        return {"days": read, "grid": grid, "max": max(max(row) for row in grid),
                "weekdays": [format_date(self.env, today - timedelta(days=today.weekday() - w), date_format="EEE")
                             for w in range(7)]}

    @api.model
    def _bf_indicators(self, by_date, today, monday):
        days = [by_date[d] for d in (monday + timedelta(days=n) for n in range((today - monday).days + 1))
                if d in by_date and by_date[d].insights_included]
        if not days:
            return None
        totals = defaultdict(float)
        for day in days:
            totals["meeting_hours"] += day.meeting_hours
            totals["outside_hours"] += day.outside_hours if day.schedule_known else 0.0
            totals["back_to_back"] += day.back_to_back_meetings
        return {
            "meeting_hours": round(totals["meeting_hours"], 2),
            "outside_hours": round(totals["outside_hours"], 2),
            "schedule_known": any(d.schedule_known for d in days),
            "back_to_back": int(totals["back_to_back"]),
            "longest": round(max(d.longest_session_hours for d in days), 2),
        }
