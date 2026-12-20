"""The widget "My working time" on the Home screen.

Hidden in every layout until the person adds it to their own: unlike the other
widgets, a default layout saved by an administrator cannot show it. Its
figures come from the overview of Working Time (bf.work.dashboard), with the
same guards: the reader's own days only, only in their own web session, and
nothing while "Propose my hours" is off.
"""
from datetime import date

from odoo import _, api, models
from odoo.tools import format_date

KEY = "widget_work_hours"


def _hm(value):
    """Bf_home's notation: 7.5 -> « 7:30 »."""
    minutes = int(round((value or 0) * 60))
    return "%d:%02d" % (minutes // 60, minutes % 60)


class BfHome(models.AbstractModel):
    _inherit = "bf.home"

    @api.model
    def _home_catalogue(self):
        cat = super()._home_catalogue()
        mine = {"key": KEY, "label": _("My working time"), "kind": _("Widget"), "hidden": True}
        at = max((i for i, c in enumerate(cat) if c["key"].startswith("widget_")), default=len(cat) - 1) + 1
        return cat[:at] + [mine] + cat[at:]

    @api.model
    def get_home_layout(self):
        """The widget shows only where the person put it: in their own layout. A default
        layout, saved by an administrator, never puts someone's hours on their screen."""
        res = super().get_home_layout()
        mine = self._layout_record()
        # 🔴 "user" says whose row it is, not who wrote it: an administrator may write a row in
        # the person's name (bf.home.layout is theirs to edit). The person's saves keep their uid.
        if res.get("source") != "user" or not mine or mine.write_uid.id != self.env.uid:
            res["blocks"] = [dict(b, hidden=True) if b["key"] == KEY else b for b in res["blocks"]]
        return res

    @api.model
    def _home_widgets(self, keys=None):
        if keys is None:
            keys = {b["key"] for b in self.get_home_layout()["blocks"] if not b["hidden"]}
        out = super()._home_widgets(keys)
        if KEY in keys:
            out += self._safe(self._w_work_hours)
        return out

    def _w_work_hours(self):
        data = self.env["bf.work.dashboard"].bf_dashboard_data()
        if data.get("hidden") or not data["state"]["hours"]:
            return []
        today = date.fromisoformat(data["today"])
        week = data["days"][-(today.weekday() + 1):]          # Monday to today
        top = max([8.0] + [d["high"] for d in week])
        days = [{
            "date": d["date"],
            "label": format_date(self.env, date.fromisoformat(d["date"]), date_format="EEE"),
            "hours": _hm(d["hours"]), "pct": int(round(100 * d["hours"] / top)),
            "today": d["date"] == data["today"], "future": False,
        } for d in week]
        now = data["week_now"]
        return [{
            "key": KEY, "kind": "week", "title": _("My working time"), "icon": "bf_work_hours",
            "model": "bf.work.day", "domain": [("user_id", "=", self.env.uid)],
            "total": _hm(now["hours"]),
            "days": days,
            "projects": [
                {"name": _("Band (5 to 30 min)"), "hours": "%s – %s" % (_hm(now["low"]), _hm(now["high"]))},
            ] + ([
                # Complete days only, today is not over: nothing to compare on Mondays.
                {"name": _("Monday to yesterday"), "hours": _hm(now["done"]["hours"])},
                {"name": _("The same days last week"), "hours": _hm(now["before"]["hours"])},
            ] if now["days_done"] else []),
        }]
