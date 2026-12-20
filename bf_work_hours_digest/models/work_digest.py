"""My working time in my daily digest.

The section goes out only for a person who turned it on themselves, in their
own web session: never by the digest template, which an administrator writes,
never by an API key, never under an impersonation. Turned on, the figures
leave Odoo for the person's mailbox: the notice and My choices say so.

What it says: yesterday, this week so far beside the same days of last week,
and on Mondays the week that ended. Figures with their band, no judgement.
"""
from datetime import datetime, timedelta

from markupsafe import escape as _esc

from odoo import _, api, fields, models
from odoo.exceptions import AccessError
from odoo.tools import email_normalize
from odoo.tools.misc import format_date

from odoo.addons.bf_work_hours.models.tools import acting_in_own_web_session, own_record_vals

ACCENT = "#29ABE2"
DARK = "#2E3132"
MUTED = "#6B7280"
CLOCK = "\N{MANTELPIECE CLOCK}"


def duration(hours):
    """« 2 min », « 7 h 05 »: the same in French and in English."""
    minutes = round((hours or 0) * 60)
    return f"{minutes} min" if minutes < 60 else f"{minutes // 60} h {minutes % 60:02d}"


class WorkDigest(models.Model):
    """A person who wants their working time in their own daily digest."""

    _name = "bf.work.digest"
    _description = "Working time: in my daily digest"
    # bf_impersonate hides these from whoever impersonates the person.
    _gen_scope = "bf_work_hours"
    _gen_owner_field = "user_id"

    user_id = fields.Many2one("res.users", required=True, readonly=True, index=True, ondelete="cascade",
                              default=lambda self: self.env.uid)
    turned_on_at = fields.Datetime(string="Turned on", required=True, readonly=True, default=fields.Datetime.now)
    # The address the person had when they turned it on. Someone who changes the
    # person's address afterwards (an administrator, in Settings) does not receive
    # their hours: the section stops until the person turns it on again.
    email = fields.Char(string="Sent to", readonly=True)

    _sql_constraints = [
        ("user_unique", "unique(user_id)", "One choice per person."),
    ]

    @api.model_create_multi
    def create(self, vals_list):
        if not self.env.su:
            if not acting_in_own_web_session(self.env):
                raise AccessError(_("Only the person concerned can turn this on, in their own session."))
            for vals in vals_list:
                # 🔴 Before the insert: the unique index would otherwise tell whether a colleague has it on.
                own_record_vals(self.env, vals, "user_id", _("Only the person concerned can turn this on."))
                vals.pop("email", None)
        for vals in vals_list:
            # Written by the server, from the person's own record: never sent by a client.
            if "email" not in vals:
                user = self.env["res.users"].sudo().browse(vals.get("user_id") or self.env.uid)
                vals["email"] = user.email or False
        return super().create(vals_list)

    def unlink(self):
        if not self.env.su:
            if not acting_in_own_web_session(self.env) or any(c.user_id.id != self.env.uid for c in self):
                raise AccessError(_("Only the person concerned can turn this off, in their own session."))
        return super().unlink()

    # ------------------------------------------------------------------ who

    @api.model
    def _bf_on(self, user):
        """The person turned it on, still has their hours on, and the digest still goes to
        the address they had then."""
        if user.id not in self.env["bf.work.consent"].sudo()._bf_active_user_ids("hours"):
            return False
        choice = self.sudo().search([("user_id", "=", user.id)], limit=1)
        return bool(choice) and self._bf_same_address(choice, user)

    @api.model
    def _bf_same_address(self, choice, user):
        kept, now = email_normalize(choice.email or ""), email_normalize(user.sudo().email or "")
        return bool(kept) and kept == now

    # ------------------------------------------------------------------ what

    @api.model
    def _bf_figures(self, user, today):
        """The figures of the section, from the person's own days (server code, for them)."""
        Day = self.env["bf.work.day"].sudo()
        monday = today - timedelta(days=today.weekday())
        last_monday = monday - timedelta(weeks=1)
        days = Day.search([("user_id", "=", user.id), ("date", ">=", last_monday), ("date", "<", today)])
        by_date = {day.date: day for day in days}

        def total(dates):
            picked = [by_date[d] for d in dates if d in by_date]
            return {
                "hours": sum(d.hours for d in picked), "low": sum(d.hours_low for d in picked),
                "high": sum(d.hours_high for d in picked), "days": sum(1 for d in picked if d.hours > 0),
                "meetings": sum(d.meeting_hours for d in picked if d.insights_included),
                "outside": sum(d.outside_hours for d in picked if d.insights_included and d.schedule_known),
                "insights": any(d.insights_included for d in picked),
            }

        yesterday = today - timedelta(days=1)
        # The week so far ENDS yesterday: today is not over when the digest leaves.
        span = (yesterday - monday).days + 1
        figures = {"yesterday": total([yesterday]), "yesterday_date": yesterday}
        if span > 0:
            figures["week"] = total([monday + timedelta(days=n) for n in range(span)])
            figures["before"] = total([last_monday + timedelta(days=n) for n in range(span)])
        else:
            # Monday: the week that ended, whole.
            figures["last_week"] = total([last_monday + timedelta(days=n) for n in range(7)])
            figures["last_monday"] = last_monday
        return figures

    @api.model
    def _bf_render(self, user):
        """The section's HTML, or '' when the person has not turned it on."""
        if not self._bf_on(user):
            return ""
        env = self.env(context=dict(self.env.context, lang=user.lang or self.env.lang))
        today = datetime.now(env["bf.work.day"]._bf_tz(user)).date()
        figures = self.with_env(env)._bf_figures(user, today)
        rows = []

        def band(f):
            return env._("between %(low)s and %(high)s", low=duration(f["low"]), high=duration(f["high"]))

        y = figures["yesterday"]
        rows.append((env._("Yesterday, %(date)s", date=format_date(env, figures["yesterday_date"],
                                                                 date_format="EEEE d MMMM")),
                     duration(y["hours"]) if y["hours"] else env._("no trace"),
                     band(y) if y["hours"] else ""))
        if "week" in figures:
            w, b = figures["week"], figures["before"]
            rows.append((env._("This week so far"), duration(w["hours"]), band(w)))
            rows.append((env._("Same days last week"), duration(b["hours"]), ""))
            insights = w
        else:
            lw = figures["last_week"]
            rows.append((env._("Last week (from %(date)s)", date=format_date(env, figures["last_monday"],
                                                                          date_format="d MMMM")),
                         duration(lw["hours"]),
                         env._("%(band)s, %(count)s day(s) with some work", band=band(lw), count=lw["days"])))
            insights = lw
        if insights["insights"]:
            rows.append((env._("In meetings"), duration(insights["meetings"]), ""))
            if insights["outside"]:
                rows.append((env._("Outside working hours"), duration(insights["outside"]), ""))
        cell = "padding:7px 10px;border-bottom:1px solid #e5e7eb;font-family:'Lexend',Arial,sans-serif;font-size:13px;"
        body = "".join(
            f"<tr><td style=\"{cell}color:#111827;\">{_esc(label)}</td>"
            f"<td style=\"{cell}color:#111827;text-align:right;font-weight:600;white-space:nowrap;\">{_esc(value)}</td>"
            f"<td style=\"{cell}color:{MUTED};font-size:12px;\">{_esc(note)}</td></tr>"
            for label, value, note in rows)
        note = env._("An estimate from your traces, with its band: time away from the screen is not seen. "
                     "Only you receive this section; you can turn it off in Working Time > My choices.")
        return (
            f"<h3 style=\"font-family:'Lexend','Segoe UI',Arial,sans-serif;font-size:16px;font-weight:600;"
            f'color:{DARK};margin:0 0 8px 0;">{CLOCK} {_esc(env._("My working time"))}</h3>'
            f'<table role="presentation" width="100%" style="border:1px solid #e5e7eb;border-radius:8px;'
            f'border-collapse:separate;overflow:hidden;margin-bottom:6px;"><tbody>{body}</tbody></table>'
            f'<p style="margin:0;font-family:Arial,sans-serif;font-size:12px;color:{MUTED};">{_esc(note)}</p>'
        )
