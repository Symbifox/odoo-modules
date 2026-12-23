# -*- coding: utf-8 -*-
"""Signal collector for the Symbifox home screen.

Design constraints that shaped this file:

* **No hard dependency on the modules it reads.** The manifest depends on
  ``base``, ``web`` and ``mail`` only. Every collector declares what it needs
  through ``@needs`` and is skipped when the tenant does not carry it, so this
  installs and runs on a tenant that has three of the modules or all thirteen.
  A band with nothing to say simply does not appear, which is also the design
  rule for the screen itself.
* **One broken collector must never take down the screen.** Each is wrapped;
  a failure logs and yields nothing rather than raising into the client action.
* **Silence must be provable.** Those first two rules make a typo in a field
  name indistinguishable from a module the tenant does not have: the collector
  goes quiet either way. ``@needs`` publishes every requirement in
  ``REQUIREMENTS`` so the test suite can assert that a model which *is*
  installed carries every field we claim, and ``_diagnose()`` answers the same
  question from a shell. Four collectors shipped dormant before this existed.
* **Not yours is not broken.** ``@needs`` also asks whether the reader
  may read the model, and skips the collector when not, before anything raises.
  It used to ask only whether the model existed: a plain employee then hit an
  ``AccessError`` in nine collectors on every home load, each one written to the
  log as a traceback for a band that was never theirs to see. An
  ``AccessError`` that still gets through (a related model the guard cannot
  predict) means the same thing and is logged at debug, not as a failure.
* **Every figure carries the action that resolves it.** A row without a domain
  to open is a dead statistic, and the screen has no room for those.
"""

import functools
import logging
from datetime import datetime, time, timedelta

import pytz

from odoo import _, api, fields, models
from odoo.exceptions import AccessError

_logger = logging.getLogger(__name__)

CRIT, WARN, CALM = "crit", "warn", "calm"

#: collector name -> (model, (field, ...)). Populated by @needs at import time
#: and read back by the test suite; see the module docstring.
REQUIREMENTS = {}

#: Collectors that knowingly declare a field they cannot put in a domain, and
#: filter it in Python instead. Declared here rather than hidden in the test, so
#: the exemption is a decision on the record and not a special case nobody sees.
PYTHON_FILTERED = {"_c_hour_banks"}

#: Task states that mean "the ball is in somebody else's court". A task
#: in one of them belongs to « En attente d'eux », never to « Ce qui m'attend ».
WAITING_STATES = ("05_waiting_client", "06_waiting_external")


def may_read(env, model):
    """True when the reader holds the read right on ``model`` (ACL, not rules).

    Shared by ``bf.home`` and ``bf.dashboard``. Record rules are deliberately
    not the question: an ORM read applies them by itself and returns fewer
    rows, it does not raise. The ACL is what raises, so it is what a guard has
    to ask *before* the read — asking afterwards means an ``AccessError``, a
    traceback, and on the dashboard a tile that says « Données non
    disponibles » to somebody who was simply never meant to see it.

    An ``AbstractModel`` carries no ACL of its own, so ``has_access`` would
    answer False for everyone but the superuser. Such a service model is let
    through here; whoever declares one names the concrete model it reads.
    """
    if env.su:
        return True
    Model = env.get(model)
    if Model is None:
        return False
    if Model._abstract:
        return True
    return Model.has_access("read")


def needs(model, *fields_needed):
    """Declare the model and fields a collector reads, and guard on them.

    The declaration is the point: a guard written inline inside each collector
    works just as well at runtime but tells nobody, afterwards, what the
    collector was supposed to find.

    The guard asks two questions, in this order: does the model exist here with
    these fields, and may this reader read it. A no to either is silence, never
    a failure — the band is simply not theirs.
    """
    def deco(fn):
        REQUIREMENTS[fn.__name__] = (model, fields_needed)

        @functools.wraps(fn)
        def wrapper(self):
            if not self._readable(model, *fields_needed):
                return []
            return fn(self)

        return wrapper
    return deco


class BfHome(models.AbstractModel):
    _name = "bf.home"
    _description = "Symbifox home screen"

    # ------------------------------------------------------------------ utils
    @api.model
    def _has(self, model, *fields_needed):
        """True when the model exists on this tenant and carries every field.

        Guards against both "module not installed" and "installed but an older
        version without this field", which is the case that actually bites when
        tenants upgrade at different times.
        """
        Model = self.env.get(model)
        if Model is None:
            return False
        try:
            return all(f in Model._fields for f in fields_needed)
        except Exception:  # noqa: BLE001 - a broken model must not break the page
            return False

    @api.model
    def _may_read(self, model):
        """True when the reader may read ``model``; see :func:`may_read`.

        Kept apart from ``_has`` on purpose. ``_has`` answers a question about
        the tenant (is the module there, in a version with this field), and
        ``_diagnose`` and the feature probes depend on it meaning exactly that.
        """
        return may_read(self.env, model)

    @api.model
    def _readable(self, model, *fields_needed):
        """The guard for anything this screen reads: present, and the reader's to read."""
        return self._has(model, *fields_needed) and self._may_read(model)

    @api.model
    def _diagnose(self):
        """Why a band is quiet: absent module, missing field, no right, or nothing to say.

        Underscore-prefixed on purpose - this is a shell affordance, not RPC
        surface. The rights verdict is the calling user's: run it with
        ``with_user()`` to answer for somebody else.
        """
        out = []
        for name, (model, flds) in sorted(REQUIREMENTS.items()):
            Model = self.env.get(model)
            if Model is None:
                out.append((name, model, "module absent"))
                continue
            missing = [f for f in flds if f not in Model._fields]
            if missing:
                verdict = "champ absent : %s" % ", ".join(missing)
            elif not self._may_read(model):
                verdict = "hors des droits de %s" % self.env.user.login
            else:
                verdict = "actif"
            out.append((name, model, verdict))
        return out

    @api.model
    def _row(self, sev, icon, title, sub, age, cta, model=None, domain=None, res_id=None):
        return {
            "sev": sev, "icon": icon, "title": title, "sub": sub,
            "age": age, "cta": cta, "model": model or False,
            # False, not None: Odoo's own convention, and it keeps the payload
            # marshalable over XML-RPC, which is how this gets verified on a
            # production tenant where session auth by API key is refused.
            "domain": domain or [], "res_id": res_id or False,
        }

    def _day_bounds(self, day=None):
        """A calendar day in the reader's timezone, as the UTC the ORM compares to.

        Datetime columns are stored and filtered in UTC. Building the window from
        a naive ``date.today()`` therefore asked for a *UTC* day, which in
        Montreal starts at 20:00 the previous evening: an 8 p.m. meeting never
        appeared on the day it happened, then turned up the next morning labelled
        "aujourd'hui". The display side already went through
        ``context_timestamp``, which is exactly what made the mismatch invisible.
        """
        day = day or fields.Date.context_today(self)
        tz = pytz.timezone(self.env.context.get("tz") or self.env.user.tz or "UTC")
        first = tz.localize(datetime.combine(day, time.min)).astimezone(pytz.utc)
        last = tz.localize(datetime.combine(day, time.max)).astimezone(pytz.utc)
        return (fields.Datetime.to_string(first.replace(tzinfo=None)),
                fields.Datetime.to_string(last.replace(tzinfo=None)))

    def _days_since(self, value):
        """Age in days, counted between the reader's calendar days, not the server's."""
        if not value:
            return 0
        if isinstance(value, datetime):        # a datetime is naive UTC out of the ORM
            value = fields.Datetime.context_timestamp(self, value).date()
        return (fields.Date.context_today(self) - value).days

    @staticmethod
    def _pct(part, whole):
        return int(round(100.0 * part / whole)) if whole else 0

    def _safe(self, fn):
        """Run a collector; whatever it raises costs its rows, never the screen.

        Two outcomes that must not be confused. An ``AccessError`` means the
        rows were not the reader's: the guard covers the model a collector
        declares, but not every related model it touches, and what slips
        through is the same answer — silence, at debug, because it repeats on
        every load for every such reader. Anything else is a real failure and
        keeps its traceback.

        The savepoint is the one ``bf.dashboard`` already had to learn: an
        exception raised *inside* a query leaves the transaction aborted, and
        without it every collector after the broken one fails as well.
        """
        name = getattr(fn, "__name__", fn)
        try:
            with self.env.cr.savepoint():
                return fn() or []
        except AccessError:
            _logger.debug("bf_home: collector %s is outside the rights of uid %s",
                          name, self.env.uid)
            return []
        except Exception:  # noqa: BLE001
            _logger.exception("bf_home: collector %s failed", name)
            return []

    # -------------------------------------------------------------- collectors
    @needs("mail.activity", "date_deadline", "user_id")
    def _c_activities(self):
        """Overdue activities assigned to me."""
        Act = self.env["mail.activity"]
        # Due today counts as much as overdue: an activity planned for this
        # morning is the work, not a warning about the past.
        dom = [("user_id", "=", self.env.uid),
               ("date_deadline", "<=", fields.Date.context_today(self))]
        n = Act.search_count(dom)
        if not n:
            return []
        oldest = Act.search(dom, order="date_deadline asc", limit=1)
        late = self._days_since(oldest.date_deadline)
        return [self._row(
            CRIT if late >= 7 else WARN, "bf_bloc_notes",
            _("%s activity(ies) to handle") % n,
            _("The oldest is %s days old") % late if late > 1
            else (_("The oldest was due yesterday") if late == 1 else _("Planned for today")),
            str(n), _("Handle"), "mail.activity", dom)]

    @needs("calendar.event", "start", "partner_ids", "allday", "show_as")
    def _c_meetings(self):
        """Today's meetings, coloured by whether they are actually prepared.

        A meeting with a confirmed or sent agenda needs nothing from you, so it
        reads calm. Amber is reserved for the ones still missing one — otherwise
        the colour says "attention" on a morning where nothing is wrong, and
        stops meaning anything by the second week.

        Scoped to meetings the reader actually attends. ``partner_ids`` was
        declared here from the first version and never put in the domain, so the
        band showed every event on the tenant. On a single-operator tenant that
        reads correct and stays wrong; the guard apparatus above catches a
        misspelled field and an unsearchable one, but not a declared field that
        no domain ever uses. ``test_declared_fields_are_used`` now does.

        Only actual meetings. An all-day event has no hour to show, an
        event marked free does not take the reader's time, and an event with
        nobody but the reader is a reminder or a work block: none of them has an
        agenda to prepare. All three used to read « aucun ordre du jour ·
        Préparer », down to an anniversary.
        """
        start, end = self._day_bounds()
        me = self.env.user.partner_id
        dom = [("start", ">=", start), ("start", "<=", end),
               ("partner_ids", "in", me.ids),
               ("allday", "=", False), ("show_as", "!=", "free")]
        events = self.env["calendar.event"].search(dom, order="start asc", limit=20)
        events = events.filtered(lambda ev: ev.partner_ids - me)[:4]
        knows_agendas = self._has("calendar.event", "meeting_agenda_ids")
        rows = []
        for ev in events:
            # The clock reads "9 h 05" in French and "9:05" in English.
            when = _("Today at %s") % fields.Datetime.context_timestamp(
                self, ev.start).strftime(_("%-H:%M"))
            ready, why = True, when
            if knows_agendas:
                skipped = "bf_skip_agenda" in ev._fields and ev.bf_skip_agenda
                prepared = any(
                    a.sent_date or a.state in ("confirmed", "done")
                    for a in ev.meeting_agenda_ids
                )
                ready = bool(skipped or prepared)
                why = "%s · %s" % (when, _("agenda ready") if ready
                                   else _("no agenda"))
            rows.append(self._row(
                CALM if ready else WARN, "bf_meeting", ev.name or _("Meeting"),
                why, "", _("Open") if ready else _("Prepare"),
                "calendar.event", [("id", "=", ev.id)], ev.id))
        return rows

    @needs("meeting.record", "report_state", "date")
    def _c_meeting_reports(self):
        """Reports written but never sent.

        A successful send leaves no trace by design, so the only reliable
        reading of "has it gone out" is the state on the record itself. Bounded
        to a recent window: a two-year-old draft is history, not a task.
        """
        Rec = self.env["meeting.record"]
        states = dict(Rec._fields["report_state"].selection or [])
        unsent = [s for s in ("draft", "reviewed") if s in states]
        if not unsent:
            return []
        since, _end = self._day_bounds(fields.Date.context_today(self) - timedelta(days=45))
        dom = [("report_state", "in", unsent), ("date", ">=", since)]
        recs = Rec.search(dom, order="date asc")
        if not recs:
            return []
        d = self._days_since(recs[0].date)
        return [self._row(
            CRIT if d >= 7 else WARN, "bf_meeting",
            _("%s report(s) not sent") % len(recs),
            recs[0].display_name or "", _("%s d ago") % d,
            _("Send"), "meeting.record", dom)]

    @needs("account.analytic.line", "date", "user_id", "unit_amount")
    def _c_timesheet_gap(self):
        """Yesterday had no timesheet line."""
        y = fields.Date.context_today(self) - timedelta(days=1)
        if y.weekday() >= 5:                      # nobody owes a Saturday
            return []
        dom = [("user_id", "=", self.env.uid), ("date", "=", y)]
        hours = sum(self.env["account.analytic.line"].search(dom).mapped("unit_amount"))
        if hours:
            return []
        return [self._row(
            CALM, "bf_timesheet_timer", _("No hours logged yesterday"),
            _("Nothing on %s") % y.strftime(_("%m/%d")), "0 h", _("Log"),
            "account.analytic.line", [("user_id", "=", self.env.uid)])]

    @needs("project.task", "date_deadline", "user_ids", "state")
    def _c_tasks(self):
        """My tasks, split so the backlog cannot drown today.

        Listing every overdue task would put 253 rows on a screen meant to be
        read in ten seconds. Today's deadlines are the work; everything older is
        one summary line that opens the full list when you want it.
        """
        Task = self.env["project.task"]
        # Closed tasks are not work, and waiting ones are not *mine* to move:
        # they live in « En attente d'eux » (a task waiting on the
        # client used to sit in both bands at once). A task blocked by another
        # task (04) is not actionable today either: it waits on other work.
        states = dict(Task._fields["state"].selection or [])
        excluded = [s for s in ("1_done", "1_canceled", "1_cancelled", "04_waiting_normal")
                    + WAITING_STATES if s in states]
        mine = [("user_ids", "in", [self.env.uid]), ("state", "not in", excluded)]
        start, end = self._day_bounds()

        rows = []
        due = mine + [("date_deadline", ">=", start), ("date_deadline", "<=", end)]
        n_due = Task.search_count(due)
        if n_due:
            first = Task.search(due, order="priority desc, id asc", limit=1)
            rows.append(self._row(
                WARN, "project", _("%s task(s) due today") % n_due,
                first.name or "", str(n_due), _("Open"), "project.task", due))

        late = mine + [("date_deadline", "<", start), ("date_deadline", "!=", False)]
        n_late = Task.search_count(late)
        if n_late:
            oldest = Task.search(late, order="date_deadline asc", limit=1)
            when = fields.Datetime.context_timestamp(self, oldest.date_deadline)
            rows.append(self._row(
                CALM, "project",
                _("%s tasks past their deadline") % n_late if n_late > 1
                else _("One task past its deadline"),
                _("The oldest dates from %s") % when.strftime(_("%m/%d/%Y")),
                str(n_late), _("Triage"), "project.task", late))
        return rows

    @needs("mail.message", "needaction")
    def _c_inbox(self):
        """Odoo's own inbox: messages addressed to me and still unread.

        No longer called "la boîte de réception". It counts mentions and
        followed records, which is not what anybody who owns a mailbox means by
        the word, and ``_c_email`` below now sits next to it counting real mail.
        Two different figures under one name is how a screen stops being
        believed. This row is Discussion; that one is the mailbox.
        """
        n = self.env["mail.message"].search_count([("needaction", "=", True)])
        if not n:
            return []
        return [self._row(
            WARN, "mail", _("%s unread message(s) in Discuss") % n,
            _("Mentions and follow-ups addressed to you"), str(n),
            _("Read"), "mail.message", [("needaction", "=", True)])]

    @needs("bf.email", "user_id", "is_handled", "imap_in_inbox", "source", "date")
    def _c_email(self):
        """Real email still waiting, read from bf.email rather than from IMAP.

        "Combien de courriels m'attendent" has three possible answers on an Odoo
        tenant and only one of them is worth a row. Odoo's own inbox is not it:
        it counts chatter. The mail server is not it either — Odoo cannot see it
        without fetchmail, and standing up a second ingestion path for a counter
        would be an odd way to spend a morning. ``bf.email`` already mirrors the
        mailbox, IMAP rows and chatter and gateway alike, so the figure is one
        domain away and stays true without new plumbing.

        The definition of "boîte de réception" is asked of bf_email_management
        when it publishes one. The systray badge, the list action and the phone
        filter already had to agree on that vocabulary; a fourth private copy
        here is precisely how four counters end up counting four things. The
        literal below is the fallback for a tenant carrying ``bf.email`` without
        the inbox layer, and it is what the other three say today.

        Scoped to the reader. Operators in the "tous les courriels" group carry
        a ``(1=1)`` record rule, so without the owner leaf this screen would
        report the whole company's backlog as their personal morning — nine rows
        instead of two, on the tenant this was written against.
        """
        Email = self.env["bf.email"]
        dom = None
        folder_defs = getattr(Email, "_inbox_folder_defs", None)
        if folder_defs:
            try:
                dom = next((d["domain"] for d in folder_defs()
                            if d.get("key") == "inbox"), None)
            except Exception:  # noqa: BLE001 - a changed shape costs no row
                dom = None
        if dom is None:
            dom = [("is_handled", "=", False),
                   "|", ("imap_in_inbox", "=", True),
                   ("source", "in", ("chatter", "gateway"))]
        # A leaf in front of a prefix domain is always safe: the remaining terms
        # keep their own operators and the top level ANDs them together.
        dom = [("user_id", "=", self.env.uid)] + dom
        n = Email.search_count(dom)
        if not n:
            return []
        oldest = Email.search(dom, order="date asc", limit=1)
        late = self._days_since(oldest.date)
        return [self._row(
            CRIT if late >= 7 else WARN, "bf_email_management",
            _("%s email(s) in the inbox") % n,
            _("The oldest has waited %s days") % late if late > 1
            else (_("The oldest arrived yesterday") if late == 1 else _("Arrived today")),
            str(n), _("Handle"), "bf.email", dom)]

    #: Distinct clients shown in the waiting band before the overflow row.
    WAITING_CLIENTS = 3

    @needs("project.task", "state", "user_ids", "activity_ids")
    def _c_waiting(self):
        """Tasks parked on somebody else. The band nobody else surfaces.

        One row per client, then a row for everything that did not fit. Taking
        the three oldest per state instead put the same client in three of four
        slots — dozens of tasks across a dozen clients reduced to one name
        repeated — and the rest had no route off this screen at all. Picking the oldest
        task *per client* keeps the ranking honest and spends each slot on a
        different conversation; the overflow row carries the full domain, so the
        rest is one click away instead of invisible.

        Three rules, each one against a row that asked for nothing:

        * **Scoped to the reader.** The band read every waiting task on the
          tenant; it is « en attente d'eux » for *me*.
        * **A planned follow-up is an answer.** A task carrying an activity due
          today or later, or one of mine, already has its next step on
          somebody's calendar (mine surfaces in « Ce qui m'attend »). Offering
          « Relancer » on it as well put the most pressing slot of the screen on
          a follow-up booked for next month. Such tasks stay in the overflow
          count. A colleague's overdue activity plans nothing, so it hides nothing.
        * **The age is the wait, not the last edit.** ``write_date`` moves on any
          write, a bulk script included: a whole batch of waiting tasks can share
          one minute, and a months-old wait can read « 21 j ». The age
          now runs from the tracked change into the current state.
        """
        Task = self.env["project.task"]
        # Labels in the reader's language: `.selection` holds the source labels.
        states = dict(Task._fields["state"]._description_selection(self.env))
        waiting = [s for s in WAITING_STATES if s in states]
        if not waiting:
            return []
        dom = [("state", "in", waiting), ("user_ids", "in", [self.env.uid])]
        total = Task.search_count(dom)
        if not total:
            return []

        # A follow-up counts as planned when an activity on the task falls today
        # or later, or is mine (then it surfaces in « activités à traiter »). A
        # colleague's activity a month overdue plans nothing: hiding the task on
        # it took it off both bands at once.
        today = fields.Date.context_today(self)
        planned_dom = dom + ["|", ("activity_ids.date_deadline", ">=", today),
                             ("activity_ids.user_id", "=", self.env.uid)]
        planned_ids = Task.search(planned_dom).ids
        # Bounded: a reader's own waiting queue, not the tenant's backlog.
        open_ = Task.search(dom + [("id", "not in", planned_ids)], limit=500)
        since = self._waiting_since(open_)
        rows, seen = [], set()
        for t in open_.sorted(lambda t: (since[t.id], t.id)):
            # Tasks with no client key on their project, so two unrelated
            # internal projects do not collapse into a single "(sans client)".
            key = t.partner_id.id or ("project", t.project_id.id)
            if key in seen:
                continue
            seen.add(key)
            d = self._days_since(since[t.id])
            rows.append(self._row(
                CRIT if d >= 10 else WARN, "bf_helpdesk", t.name,
                "%s · %s" % (t.partner_id.display_name or t.project_id.display_name or "",
                             states[t.state]),
                _("%s d ago") % d, _("Follow up"), "project.task",
                [("id", "=", t.id)], t.id))
            if len(rows) >= self.WAITING_CLIENTS:
                break

        rows = sorted(rows, key=lambda r: r["sev"] != CRIT)
        rest = total - len(rows)
        if rest > 0:
            # Counted over the whole domain, not over the rows shown: a subtitle
            # that says "3 dossiers" because three rows fit is not a fact.
            clients = len(Task._read_group(dom, ["partner_id"]))
            planned = len(planned_ids)
            sub = [_("Across %s clients") % clients] if clients > 1 else []
            if planned:
                sub.append(_("%s with a follow-up planned") % planned)
            # « autres » only when rows above it exist to be other than, and in
            # the singular when there is one: « 1 autres tâches » reads wrong.
            if not rows:
                title = _("%s task(s) waiting") % rest
            elif rest == 1:
                title = _("One other task waiting")
            else:
                title = _("%s other tasks waiting") % rest
            rows.append(self._row(
                CALM, "bf_helpdesk", title,
                " · ".join(sub), str(rest), _("See all"), "project.task", dom))
        return rows

    def _waiting_since(self, tasks):
        """When each task entered the state it is in now: {id: datetime}.

        Read from the state tracking. ``mail.tracking.value`` is readable by
        system users only, so the read goes through sudo — limited to the ids
        of ``tasks``, which the reader has already been allowed to see, and
        returning nothing but a date. A task that never changed state (created
        directly in waiting) falls back to its creation date.

        Only a change *into* the current state dates the wait. The last change
        of any kind is not it: a task waiting for months that went 05 → 04
        (tracked) and back 04 → 05 (not tracked) read « 17 j » instead of its
        real wait. The tracking stores the state's *label*, in
        the writer's language, so the label is matched in every active
        language, plus the source labels (an API write without ``lang``).
        Without such an entry, the last tracked change still beats the creation
        date.

        Dated by the message's ``date``, not the tracking's ``create_date``: a
        demo refresh that moves dates forward shifts ``mail_message.date`` and
        never a ``create_date``, so the tracking's own date made every demo
        wait grow at each shift. On a live database the two agree.
        """
        since = {t.id: t.create_date for t in tasks}
        field = self.env["ir.model.fields"].sudo()._get("project.task", "state")
        if not tasks or not field:
            return since
        Track = self.env["mail.tracking.value"].sudo()
        base = [("field_id", "=", field.id),
                ("mail_message_id.model", "=", "project.task"),
                ("mail_message_id.res_id", "in", tasks.ids)]
        last_change = {}
        for msg, _n in Track._read_group(base, ["mail_message_id"], ["__count"]):
            date = msg.date
            if date and date > last_change.get(msg.res_id, datetime.min):
                last_change[msg.res_id] = date
        # label (source, then every active language) -> state key
        keys = {}
        for key, label in self.env["project.task"]._fields["state"].selection or []:
            keys.setdefault(label, set()).add(key)
        for code in self.env["res.lang"].get_installed():
            env = self.env(context=dict(self.env.context, lang=code[0]))
            sel = env["project.task"]._fields["state"]._description_selection(env)
            for key, label in sel:
                keys.setdefault(label, set()).add(key)
        state_of = {t.id: t.state for t in tasks}
        entered = {}
        for msg, label, _n in Track._read_group(
                base + [("new_value_char", "in", list(keys))],
                ["mail_message_id", "new_value_char"], ["__count"]):
            date = msg.date
            if date and state_of.get(msg.res_id) in keys.get(label, ()):
                if date > entered.get(msg.res_id, datetime.min):
                    entered[msg.res_id] = date
        for res_id, date in last_change.items():
            since[res_id] = entered.get(res_id, date)
        return since

    @needs("bf.sign.request", "state")
    def _c_signatures(self):
        """Signature requests sent and still unsigned."""
        Req = self.env["bf.sign.request"]
        states = dict(Req._fields["state"].selection or [])
        pending = [s for s in ("sent", "in_progress", "pending") if s in states]
        if not pending:
            return []
        dom = [("state", "in", pending)]
        n = Req.search_count(dom)
        if not n:
            return []
        oldest = Req.search(dom, order="create_date asc", limit=1)
        d = self._days_since(oldest.create_date)
        return [self._row(
            CRIT if d >= 7 else WARN, "bf_sign",
            _("%s signature(s) pending") % n,
            oldest.display_name or "", _("%s d ago") % d,
            _("Resend"), "bf.sign.request", dom)]

    @needs("secure.transfer", "expiry_date", "state")
    def _c_transfers(self):
        """Live deposits about to expire without being collected."""
        Tr = self.env["secure.transfer"]
        _first, soon = self._day_bounds(fields.Date.context_today(self) + timedelta(days=3))
        dom = [("state", "=", "active"), ("expiry_date", "<=", soon),
               ("expiry_date", ">=", fields.Datetime.now())]
        n = Tr.search_count(dom)
        if not n:
            return []
        return [self._row(
            CRIT, "bf_securetransfer", _("%s transfer(s) expiring soon") % n,
            _("The link will stop working"), _("≤ 3 d"),
            _("Extend"), "secure.transfer", dom)]

    @needs("bf.outreach.target", "next_action_date")
    def _c_outreach(self):
        dom = [("next_action_date", "<=", fields.Date.context_today(self))]
        n = self.env["bf.outreach.target"].search_count(dom)
        if not n:
            return []
        return [self._row(
            CALM, "bf_outreach",
            _("%s targets to follow up") % n if n > 1 else _("One target to follow up"),
            _("Follow-up due"), str(n), _("Open"), "bf.outreach.target", dom)]

    #: Floor used only for a bank that alerts but gives no readable balance
    #: threshold of its own. Not a policy — a last resort, and it says so.
    DEFAULT_BANK_FLOOR = 10.0

    @needs("hour.bank.client", "current_balance")
    def _c_hour_banks(self):
        """Hour banks under the threshold *they* declare, not one this screen invents.

        ``bf_hour_bank`` already carries the decision: ``threshold_mode`` per
        bank, and ``balance_floor`` lines holding the hours at which that client
        should be looked at (−12 h on a postpaid account, 5,2 h on a prepaid
        one). A flat ten-hour floor here ignored all of it and fired on four
        banks out of four, two of which have alerting explicitly *disabled* —
        so the band was permanently red, which is the same as being off, and it
        overruled a setting somebody had chosen on purpose.

        Modes other than ``balance_floor`` (``budget_pct``, ``unbilled``) count
        something this row cannot render as a balance. Rather than drop those
        banks into silence — the failure this module exists to prevent — they
        keep the default floor, and the subtitle says which reading applied.
        """
        Bank = self.env["hour.bank.client"]
        # current_balance is computed and NOT stored, so it cannot go in a
        # domain. Read the banks and filter in Python; the set is small by
        # nature, and the resulting domain resolves by id.
        banks = Bank.search([("active", "=", True)] if "active" in Bank._fields else [])
        knows_thresholds = self._has("hour.bank.client", "threshold_mode", "threshold_line_ids")

        low, defaulted = self.env["hour.bank.client"], False
        for bank in banks:
            floor, own = self.DEFAULT_BANK_FLOOR, False
            if knows_thresholds:
                if bank.threshold_mode == "disabled":
                    continue                  # the operator opted out; respect it
                floors = bank.threshold_line_ids.filtered(
                    lambda line: line.active and line.mode == "balance_floor").mapped("value")
                if floors:
                    # Highest floor = the first tier the balance crosses on its
                    # way down, which is the one worth warning about.
                    floor, own = max(floors), True
            if (bank.current_balance or 0) <= floor:
                low |= bank
                defaulted = defaulted or not own
        if not low:
            return []

        names = ", ".join(low[:2].mapped("display_name"))
        age = _("below the set threshold") if not defaulted else _("≤ %g h") % self.DEFAULT_BANK_FLOOR
        return [self._row(
            CRIT, "bf_hour_bank", _("%s hour bank(s) to watch") % len(low),
            names, age, _("Invoice"), "hour.bank.client", [("id", "in", low.ids)])]

    # _c_unbilled removed in 18.0.1.1.0. It counted analytic lines with no
    # timesheet_invoice_id, which reads as "hours nobody has billed" only on a
    # tenant that bills *through* Odoo's timesheet-invoicing link. Where billing
    # runs on hour banks instead, that field is never set: every line over the
    # window matched, the row printed the whole timesheet as if it were a debt,
    # and the band it lived in was permanently amber because of it. A warning
    # that fires on all of the data is a label, not a signal. The hour-bank
    # collector above is the honest version of the same question. Restoring this
    # row means first finding the field that separates billed from unbilled here.

    @needs("privacy.consent", "expires_at", "active", "status")
    def _c_privacy(self):
        """Consents about to lapse, and consents that already have.

        Two rows, not one: a consent that expired last week used to be
        counted as « échéance dans les 30 jours », which understates a
        compliance hole as a reminder.

        Only consents somebody can still renew. A refusal is an answer, and
        « Renouveler » on it would ask the person again; a draft or pending
        consent was never given; a consent already renewed is handled (and
        ``action_renew`` refuses it). The expiry cron of privacy_consent
        warns on ``granted`` only, for the same reason.
        """
        Consent = self.env["privacy.consent"]
        now = fields.Datetime.now()
        _first, soon = self._day_bounds(fields.Date.context_today(self) + timedelta(days=30))
        base = [("active", "=", True), ("expires_at", "!=", False)]
        if "renewed_to_id" in Consent._fields:
            # Aligned on privacy_consent's ``action_renew``, which refuses any
            # consent already renewed, whatever became of the successor: a
            # « Renouveler » it would refuse asks for nothing.
            base += [("renewed_to_id", "=", False)]
        rows = []
        # « expired » is what the status becomes once the date has passed.
        lapsed = base + [("status", "in", ("granted", "expired")), ("expires_at", "<", now)]
        n = Consent.search_count(lapsed)
        if n:
            oldest = Consent.search(lapsed, order="expires_at asc", limit=1)
            d = self._days_since(oldest.expires_at)
            rows.append(self._row(
                CRIT, "privacy_consent", _("%s consent(s) expired") % n,
                _("Expired for %s days") % d if d > 1
                else (_("Expired yesterday") if d == 1 else _("Expired today")),
                str(n), _("Renew"), "privacy.consent", lapsed))
        dom = base + [("status", "=", "granted"),
                      ("expires_at", ">=", now), ("expires_at", "<=", soon)]
        n = Consent.search_count(dom)
        if n:
            rows.append(self._row(
                WARN, "privacy_consent", _("%s consent(s) to renew") % n,
                _("Due within 30 days"), str(n),
                _("Review"), "privacy.consent", dom))
        return rows

    @needs("hosting.service", "last_health_status", "state")
    def _c_hosting(self):
        Svc = self.env["hosting.service"]
        dom = [("state", "=", "active"),
               ("last_health_status", "in", ["down", "timeout", "degraded"])]
        n = Svc.search_count(dom)
        if not n:
            return []
        worst = Svc.search(dom, limit=2)
        return [self._row(
            CRIT, "hosting_management", _("%s service(s) with issues") % n,
            ", ".join(worst.mapped("name")), str(n),
            _("Diagnose"), "hosting.service", dom)]

    @needs("bf.cx.feedback", "score")
    def _c_cx(self):
        Fb = self.env["bf.cx.feedback"]
        dom = [("score", "<=", 6), ("score", ">", 0)]
        if "state" in Fb._fields:
            states = dict(Fb._fields["state"].selection or [])
            open_states = [s for s in states if s not in ("done", "closed", "resolved")]
            if open_states:
                dom.append(("state", "in", open_states))
        n = Fb.search_count(dom)
        if not n:
            return []
        return [self._row(
            CALM, "bf_cx", _("%s detractor(s) without follow-up") % n,
            _("Score of 6 or less, loop still open"), str(n),
            _("Call back"), "bf.cx.feedback", dom)]

    # ------------------------------------------------------------------ panels
    # The three dashboards this screen replaces, reduced to the figures a person
    # actually reads on a Tuesday. Deliberately not the whole dashboard: what is
    # kept here is background, and anything that demands an action belongs in a
    # band above, where it can be clicked and resolved.

    def _p_meetings(self):
        if not self._readable("meeting.record", "date", "report_state"):
            return []
        Rec = self.env["meeting.record"]
        total = Rec.search_count([])
        if not total:
            return []
        first_of_month, _end = self._day_bounds(
            fields.Date.context_today(self).replace(day=1))
        month = Rec.search_count([("date", ">=", first_of_month)])
        sent = Rec.search_count([("report_state", "=", "sent")])
        pct = self._pct(sent, total)
        return [{
            "key": "panel_meetings", "icon": "bf_meeting", "title": _("Meetings"),
            "model": "meeting.record",
            "stats": [
                {"k": _("Recorded"), "v": total},
                {"k": _("This month"), "v": month},
                {"k": _("Reports sent"), "v": "%s %%" % pct, "meter": pct},
            ],
        }]

    def _p_knowledge(self):
        stats = []
        # Each figure follows the right on its own model: Documents opens the
        # first two, not the credentials or the matrices beside them.
        if self._readable("project.document", "active", "is_review_due"):
            Doc = self.env["project.document"]
            stats.append({"k": _("Active documents"),
                          "v": Doc.search_count([("active", "=", True)])})
            stats.append({"k": _("Overdue reviews"),
                          "v": Doc.search_count([("active", "=", True),
                                                 ("is_review_due", "=", True)])})
        if self._readable("project.credential", "state"):
            stats.append({"k": _("Credentials to renew"),
                          "v": self.env["project.credential"].search_count(
                              [("state", "in", ["expiring", "expired"])])})
        if self._readable("project.knowledge.matrix", "completed_count", "item_count"):
            Mat = self.env["project.knowledge.matrix"]
            dom = [("is_template", "=", False)] if "is_template" in Mat._fields else []
            mats = Mat.search(dom)
            items = sum(mats.mapped("item_count"))
            if items:
                pct = self._pct(sum(mats.mapped("completed_count")), items)
                stats.append({"k": _("Matrix progress"), "v": "%s %%" % pct,
                              "meter": pct})
        if not stats:
            return []
        # The panel opens the first list the reader can actually open: a click
        # into a model they have no right on is an error dialog, not a list.
        model = next((m for m in ("project.document", "project.knowledge.matrix",
                                  "project.credential") if self._readable(m)),
                     "project.knowledge.matrix")
        return [{"key": "panel_knowledge", "icon": "project_knowledge_matrix",
                 "title": _("Knowledge"), "model": model, "stats": stats}]

    def _p_hosting(self):
        # ⚠️ `health_coverage` entre dans la garde : le domaine le lit
        # maintenant, et bf_home s'installe aussi sur des bases dont
        # hosting_management est resté à une version antérieure : le
        # bandeau y lèverait `Invalid field` et `_safe` l'avalerait, le
        # bandeau DISPARAÎTRAIT en silence.
        if not self._readable("hosting.service", "last_health_status",
                              "state", "health_coverage"):
            return []
        Svc = self.env["hosting.service"]
        # 🔴 « Surveillé » veut dire MESURÉ. Un service que rien ne sonde
        # porte `no_data` au lieu de rien du tout : avec `!= False`,
        # tous les angles morts seraient entrés dans le
        # dénominateur et la disponibilité affichée aurait chuté sans qu'aucune
        # panne existe. `unknown` (agent muet) sort pour la même raison.
        base = [("state", "=", "active"),
                ("health_coverage", "=", "probed"),
                ("last_health_status", "in",
                 ["up", "down", "timeout", "degraded"])]
        watched = Svc.search_count(base)
        if not watched:
            return []
        # Availability is read from the stored verdict on each service, never by
        # aggregating hosting.health.check: that table carries over a million
        # rows and this screen loads on every login.
        pct = self._pct(Svc.search_count(base + [("last_health_status", "=", "up")]), watched)
        stats = [
            {"k": _("Availability"), "v": "%s %%" % pct, "meter": pct},
            {"k": _("Monitored services"), "v": watched},
        ]
        if "update_available" in Svc._fields:
            stats.append({"k": _("Updates available"),
                          "v": Svc.search_count([("state", "=", "active"),
                                                 ("update_available", "=", True)])})
        if self._readable("hosting.maintenance.schedule", "next_due"):
            # Compared against next_due rather than the is_overdue flag: that
            # flag is a stored computed field that is not refreshed daily, so it
            # still reads False on schedules whose date passed days ago. The
            # date is the fact; the flag is a cache of it.
            Sched = self.env["hosting.maintenance.schedule"]
            dom = [("next_due", "<", fields.Date.context_today(self)),
                   ("next_due", "!=", False)]
            if "active" in Sched._fields:
                dom.append(("active", "=", True))
            stats.append({"k": _("Overdue maintenance"), "v": Sched.search_count(dom)})
        if self._readable("hosting.backup.run", "run_date", "state"):
            last = self.env["hosting.backup.run"].search([], order="run_date desc", limit=1)
            if last and last.run_date:
                label = dict(last._fields["state"]._description_selection(self.env)).get(
                    last.state, last.state)
                stats.append({"k": _("Last backup"),
                              "v": "%s · %s" % (last.run_date.strftime(_("%m/%d")), label)})
        return [{"key": "panel_hosting", "icon": "hosting_management", "title": _("Hosting"),
                 "model": "hosting.service", "stats": stats}]

    # -------------------------------------------------------------------- main
    @api.model
    def get_home_data(self):
        bands = [
            {"key": "today", "title": _("What's waiting for me"), "q": _("today"),
             "rows": self._safe(self._c_meetings) + self._safe(self._c_activities)
                     + self._safe(self._c_tasks) + self._safe(self._c_inbox)
                     + self._safe(self._c_email)
                     + self._safe(self._c_meeting_reports) + self._safe(self._c_timesheet_gap)},
            {"key": "them", "title": _("Waiting on them"),
             "q": _("the ball is not in your court"),
             "rows": self._safe(self._c_waiting) + self._safe(self._c_signatures)
                     + self._safe(self._c_transfers) + self._safe(self._c_outreach)},
            {"key": "money", "title": _("Money"), "q": _("what leaks "
                                                            "if nobody "
                                                            "looks"),
             "rows": self._safe(self._c_hour_banks)},
            {"key": "risk", "title": _("Risk"), "q": _("compliance "
                                                            "and "
                                                            "operations"),
             "rows": self._safe(self._c_privacy) + self._safe(self._c_hosting)
                     + self._safe(self._c_cx)},
        ]
        # An empty band disappears. A quiet morning gives a short screen, not a
        # wall of reassuring zeros nobody reads after the first week.
        bands = [b for b in bands if b["rows"]]
        for b in bands:
            sev = {r["sev"] for r in b["rows"]}
            b["sev"] = CRIT if CRIT in sev else (WARN if WARN in sev else CALM)
            b["count"] = len(b["rows"])

        panels = (self._safe(self._p_meetings) + self._safe(self._p_knowledge)
                  + self._safe(self._p_hosting))

        return {
            "user": self.env.user.name.split(" ")[0],
            "date": fields.Date.context_today(self).strftime(_("%m/%d/%Y")),
            "headline": self._headline(bands),
            "bands": bands,
            "panels": panels,
            "all_clear": not bands,
        }

    def _headline(self, bands):
        """One sentence naming the single most important thing.

        Deliberately not a chat box: GenFox earns its place by writing the line
        a person would write, from the same data, rather than by occupying a
        corner of the screen waiting to be asked something.

        The reader's own work comes first. Picking the first critical
        band put « En attente d'eux » ahead of « Ce qui m'attend » whenever a
        client had been slow for ten days, so the sentence named a task the
        reader could not move. « Ce qui m'attend » leads now, whatever its
        colour; a wait leads only when nothing else is on.

        The row is the most severe of its band, then the first. Only a generated
        title has its first letter lowered: ``.lower()`` on the whole title
        turned « Orvane » into « orvane », and a record's own name (a meeting,
        a task) is left exactly as written.
        """
        if not bands:
            return _("Nothing needs your attention this morning.")
        rank = {CRIT: 0, WARN: 1, CALM: 2}

        def best(band):
            # Severity first, then the band's own order. Taking ``rows[0]`` when
            # nothing was red named the first meeting of the day, agenda ready,
            # ahead of the activities and tasks due.
            return min(band["rows"], key=lambda r: rank.get(r["sev"], 3))

        # « Ce qui m'attend » first; then the other bands the reader acts on;
        # « En attente d'eux » only when it is all there is.
        today = [b for b in bands if b["key"] == "today"]
        acts = [b for b in bands if b["key"] not in ("today", "them")]
        first = best(today[0]) if today else None
        if first is None or first["sev"] == CALM:
            # A calm « today » does not outrank an amber or red row the reader can
            # act on (a service down, consents to renew).
            other = [best(b) for b in acts if b["sev"] != CALM]
            if other:
                first = min(other, key=lambda r: rank.get(r["sev"], 3))
        if first is None:
            first = best(min(acts or bands, key=lambda b: rank.get(b["sev"], 3)))
        title = first["title"]
        if not first.get("res_id"):
            # A generated title (« 4 activités à traiter ») reads mid-sentence in
            # lower case. A record's own name (a meeting, a task) is left as
            # written: lowering « Ottoline Varga's Farewell » names nobody.
            title = title[:1].lower() + title[1:]
        rest = sum(b["count"] for b in bands) - 1
        if rest <= 0:
            return _("Just one thing this morning: %s.") % title
        if rest == 1:
            # « 1 autres éléments attendent » : one is not plural.
            return _("Most pressing: %s. One other item is waiting.") % title
        return _("Most pressing: %s. %s other items are waiting.") % (title, rest)
