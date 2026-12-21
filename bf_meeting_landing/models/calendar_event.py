"""The meeting landing page: its token, its URL, and what points to it.

Why a token of our own, and not core's `access_token`
-----------------------------------------------------
Core serves `/calendar/join_videocall/<access_token>` to the public: it creates
an Odoo Discuss channel for the event and sends the visitor into it. Printing
`access_token` in every invitation would have let any recipient open a Discuss
room on the tenant's Odoo. `bf_landing_token` opens this page and nothing else.

Why the token is written in SQL
-------------------------------
New events get one in create(), each its own. Older ones get it the first time
an outgoing email or the page needs it. An ORM `write` there would bump
`write_date`, which CalDAV and the subscribed feed read as a change, and would
run every `write` override of the calendar stack from inside the mail queue.

Where the page's address goes
-----------------------------
Only into the email that leaves (`mail.mail`, see mail_mail.py): its body and
its .ics. Never into what Odoo keeps (chatter copy, stored attachment, composer
preview), which any internal user who reads the event can read, while the page
shows the agenda, the report and the booking actions.
"""

import hmac
import logging
import re
import secrets
from datetime import timedelta
from itertools import pairwise

from odoo import api, fields, models

_logger = logging.getLogger(__name__)

PARAM_ENABLED = "bf_meeting_landing.enabled"
ROUTE = "/rencontre/"
# token_urlsafe(32) gives 43 characters of [A-Za-z0-9_-].
TOKEN_RE = re.compile(r"^[A-Za-z0-9_-]{32,64}$")


def _new_token():
    return secrets.token_urlsafe(32)


class CalendarEvent(models.Model):
    _inherit = "calendar.event"

    # 🔴 NO field default. When the column is created, Odoo computes a default
    # ONCE and writes that single value into every existing row: every event
    # would share one token, so one invitation would open every meeting's page. Tokens are set in create() (one per record)
    # and, for older events, lazily in SQL (_bf_landing_token_ensure).
    bf_landing_token = fields.Char(
        string="Landing page token",
        copy=False,
        readonly=True,
        # The token opens the agenda and the report, which meeting.record's
        # rules refuse to many internal users (calendar.event is readable by
        # every employee of every company). It is written in SQL after create,
        # so a non-admin creator never touches this field. The unique
        # constraint below carries the index.
        groups="base.group_system",
    )

    # The occurrence this one replaced when a series edit archived it: its
    # agenda and report stay attached to it (bf_meeting does not move them),
    # and the page looks for them along this chain.
    bf_landing_previous_id = fields.Many2one(
        "calendar.event", string="Replaced occurrence", copy=False,
        readonly=True, index="btree_not_null", ondelete="set null",
        groups="base.group_system",
    )

    # Several NULLs are allowed; a shared token is refused instead of served.
    _sql_constraints = [  # noqa: RUF012 (Odoo's own declaration form)
        ("bf_landing_token_uniq", "unique(bf_landing_token)",
         "Two meetings cannot share a landing page token."),
    ]

    @api.model_create_multi
    def create(self, vals_list):
        # Always our own value: a token passed in vals (RPC, import) is not
        # one this module drew. Set in SQL: the field is admin-only.
        for vals in vals_list:
            vals.pop("bf_landing_token", None)
        events = super().create(vals_list)
        # 🔴 `IS NULL`: core sends the invitation INSIDE super().create()
        # (`_send_invitation_emails`), and its .ics already drew a token through
        # `_bf_landing_token_ensure`. Replacing it here sent every guest a link
        # that answered 404.
        for event in events:
            self.env.cr.execute(
                "UPDATE calendar_event SET bf_landing_token = %s "
                "WHERE id = %s AND bf_landing_token IS NULL",
                (_new_token(), event.id))
        events.invalidate_recordset(["bf_landing_token"])
        return events

    # ------------------------------------------------------------
    # The URL
    # ------------------------------------------------------------

    @api.model
    def _bf_landing_enabled(self):
        value = self.env["ir.config_parameter"].sudo().get_param(PARAM_ENABLED)
        return str(value).strip().lower() in ("1", "true", "yes")

    def _bf_landing_token_ensure(self):
        """Token of this event, created in SQL when it has none (see module doc)."""
        self.ensure_one()
        token = self.sudo().bf_landing_token
        if token:
            return token
        token = _new_token()
        self.env.cr.execute(
            "UPDATE calendar_event SET bf_landing_token = %s "
            "WHERE id = %s AND bf_landing_token IS NULL",
            (token, self.id),
        )
        self.invalidate_recordset(["bf_landing_token"])
        # Another transaction may have won the race: read back what is stored.
        return self.sudo().bf_landing_token or token

    def _bf_landing_url(self):
        """URL of the landing page, or False when the invitation keeps the room.

        False when the page is switched off for this instance, when the event
        is not saved yet, or when it has no video-call link: a meeting held in
        an office has nothing to join, and its invitation is right as it is.
        Except a sensitive one: its agenda and report are
        read on the page, room or not.
        """
        self.ensure_one()
        if not self.id or not self._bf_landing_enabled():
            return False
        link = (self.videocall_location or "").strip()
        if not link.startswith(("http://", "https://")) and not self.sudo().bf_sensitive:
            return False
        base = (self.get_base_url() or "").rstrip("/")
        if not base:
            return False
        return f"{base}{ROUTE}{self._bf_landing_token_ensure()}"

    @api.model
    def _bf_landing_from_token(self, token):
        """Event of this token (sudo), or an empty recordset.

        Archived events are found too: the page says the meeting was cancelled
        rather than a bare 404 on a link the guest received from us.
        """
        empty = self.browse()
        if not token or not TOKEN_RE.match(token) or not self._bf_landing_enabled():
            return empty
        event = self.sudo().with_context(active_test=False).search(
            [("bf_landing_token", "=", token)], limit=1,
        )
        if not event or not hmac.compare_digest(event.bf_landing_token or "", token):
            return empty
        return event

    # ------------------------------------------------------------
    # Recurring series: the links already sent must survive an edit
    # ------------------------------------------------------------

    def _rewrite_recurrence(self, values, time_values, recurrence_values):
        """« All events »: core archives the occurrences and creates new ones."""
        siblings, last_id = self._bf_landing_before_series_edit()
        result = super()._rewrite_recurrence(values, time_values, recurrence_values)
        siblings._bf_landing_carry_tokens(last_id)
        return result

    def _update_future_events(self, values, time_values, recurrence_values):
        """« This and following events »: same archive-and-recreate."""
        siblings, last_id = self._bf_landing_before_series_edit()
        result = super()._update_future_events(values, time_values, recurrence_values)
        siblings._bf_landing_carry_tokens(last_id)
        return result

    def _bf_landing_before_series_edit(self):
        """The series as it is, and the highest event id: what comes after is new."""
        self.env.cr.execute("SELECT max(id) FROM calendar_event")
        last_id = self.env.cr.fetchone()[0] or 0
        return self.recurrence_id.calendar_event_ids | self, last_id

    def _bf_landing_carry_tokens(self, last_id):
        """Hand the tokens of occurrences archived by a series edit to their successors.

        `self` = the series as it was before the edit; `last_id` = the highest
        event id then. Without this, every invitation already sent for a moved
        series opens a page saying « cancelled » while the meeting still takes
        place.

        New occurrences: the recurring events created by the edit (id above
        `last_id`). Not read from `self.recurrence_id`: a new weekday detaches
        the base event and core builds the series on a new one.

        Matching by NEAREST START, within half the smallest gap between two new
        occurrences (at most 3.5 days), each new one used once. A new hour or
        a new weekday finds its successor; an occurrence the edit removed
        (every other week, fewer occurrences) finds none, keeps its token, and
        its page says « cancelled ». Rank matching, used first, shifted every
        link by one as soon as one occurrence had been deleted before.
        """
        before = self.with_context(active_test=False).exists()
        if not before:
            return
        before.invalidate_recordset(["active", "recurrence_id", "bf_landing_token"])
        archived = before.filtered(lambda e: not e.active and e.sudo().bf_landing_token)
        if not archived:
            return
        Event = self.env["calendar.event"].sudo().with_context(active_test=False)
        # Odoo runs REPEATABLE READ: rows other transactions commit meanwhile
        # are invisible here, so every event above `last_id` was created by
        # this edit. Its series may sit on a brand-new base event (new weekday), so neither the old base nor the old
        # recurrence, deleted by core, can be used to find it.
        new = Event.search([
            ("id", ">", last_id),
            ("active", "=", True),
            ("recurrence_id", "!=", False),
        ], order="start")
        if not new:
            return
        starts = new.mapped("start")
        gaps = [b - a for a, b in pairwise(starts) if b > a]
        window = min([g / 2 for g in gaps] + [timedelta(days=3, hours=12)])
        free = list(new)
        moves = []
        for old in archived.sorted("start"):
            best = min(free, key=lambda e: abs(e.start - old.start), default=None)
            if best is None or abs(best.start - old.start) > window:
                continue
            free.remove(best)
            moves.append((old, best))
        for old, succ in moves:
            token = old.sudo().bf_landing_token
            # Two statements: the unique constraint refuses a moment where
            # both rows hold the same value.
            self.env.cr.execute(
                "UPDATE calendar_event SET bf_landing_token = %s WHERE id = %s",
                (_new_token(), old.id))
            self.env.cr.execute(
                "UPDATE calendar_event SET bf_landing_token = %s, "
                "bf_landing_previous_id = %s WHERE id = %s",
                (token, old.id, succ.id))
        (archived | new).invalidate_recordset(
            ["bf_landing_token", "bf_landing_previous_id"])

    def _bf_landing_current(self):
        """The occurrence that replaced this one, and so on: the one whose page
        the guests hold now (sudo). Itself when nothing replaced it."""
        self.ensure_one()
        current = self.sudo().with_context(active_test=False)
        seen = current
        for _i in range(50):
            successor = current.search([("bf_landing_previous_id", "=", current.id)],
                                       limit=1)
            if not successor or successor in seen:
                break
            seen |= successor
            current = successor
        return current

    def _bf_landing_lineage(self):
        """This event and the occurrences it replaced, newest first (sudo)."""
        self.ensure_one()
        chain = self.sudo().with_context(active_test=False)
        seen = chain
        current = chain
        for _i in range(50):  # a series edited fifty times is already absurd
            previous = current.bf_landing_previous_id
            if not previous or previous in seen:
                break
            seen |= previous
            current = previous
        return seen


def _rewrite_ics(vobject, raw, room, landing):
    """The .ics with LOCATION, URL and the room in DESCRIPTION pointing at the page.

    Only the strings equal to the room are replaced: a street address in
    LOCATION stays.
    """
    text = raw.decode("utf-8") if isinstance(raw, bytes) else raw
    cal = vobject.readOne(text)
    for vevent in cal.contents.get("vevent", []):
        loc = vevent.contents.get("location")
        if loc and (loc[0].value or "").strip() == room:
            loc[0].value = landing
        # URL: only when it was the room, or empty. Another module may have
        # put something else there (bf_calendar_invite: the internal agenda).
        url = vevent.contents.get("url")
        if not url:
            vevent.add("url").value = landing
        elif (url[0].value or "").strip() == room:
            url[0].value = landing
        desc = vevent.contents.get("description")
        if desc and room in (desc[0].value or ""):
            desc[0].value = desc[0].value.replace(room, landing)
    out = cal.serialize()
    return out.encode("utf-8") if isinstance(raw, bytes) else out
