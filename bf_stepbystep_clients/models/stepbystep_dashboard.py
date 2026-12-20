import logging
from datetime import date, timedelta

from odoo import _, api, fields, models
from odoo.exceptions import AccessError, UserError

from .project_project import GROUPE_PUBLICATION

_logger = logging.getLogger(__name__)

# A project without allocated hours has no budget: no percentage, no status,
# and it stays out of the budget counters. (Before 18.0.2.4.3 a default of 40 h
# was assumed, which put every unbudgeted mandate "over budget".)
NO_BUDGET = "none"

# A project carrying this tag (project.tags) is on hold. The label carries an
# emoji and has already shifted between singular and plural, so match on the
# stable fragment rather than the exact name.
PAUSED_TAG_FRAGMENT = "en pause"


def _classify_sector(project_name):
    """Classify a project into a sector based on its name."""
    name_lower = (project_name or "").lower()
    if "cpe " in name_lower or "garderie" in name_lower:
        return "cpe"
    if any(kw in name_lower for kw in (
        "obnl", "association", "fondation", "organisme",
        "centre communautaire", "maison des jeunes",
    )):
        return "obnl"
    if any(kw in name_lower for kw in ("école", "css ", "commission scolaire")):
        return "scolaire"
    if any(kw in name_lower for kw in (
        "administration", "marketing",
        "portail", "interne",
    )):
        return "interne"
    return "entreprise"


def _abbreviate(name):
    """Abbreviate a full name: 'Marie Exemple' → 'Marie E.'"""
    if not name:
        return ""
    if ", " in name:
        name = name.split(", ", 1)[-1]
    parts = name.split()
    if len(parts) >= 2:
        return f"{parts[0]} {parts[-1][0]}."
    return name


def _budget_figures(allocated, hours):
    """Return (has_budget, budget_hours, budget_pct, budget_status)."""
    budget = allocated or 0.0
    if budget <= 0:
        return False, 0.0, 0, NO_BUDGET
    pct = round((hours / budget) * 100, 1)
    return True, budget, pct, _budget_status(pct)


def _budget_status(pct):
    if pct > 100:
        return "over"
    if pct >= 90:
        return "critical"
    if pct >= 75:
        return "warning"
    return "ok"


# Days without movement after which a mandate stops being "active", when the
# project does not say otherwise (progression_stale_days). "Slowing" lasts as
# long again; past twice the threshold the mandate is "inactive". With 7 this
# is the 7 / 14 days the dashboard always used.
STALE_DAYS_DEFAULT = 7


def _stale_days(value):
    """The mandate's threshold, never below one day."""
    return max(1, int(value or STALE_DAYS_DEFAULT))


def _activity_status(days, stale_days=STALE_DAYS_DEFAULT):
    """green up to the threshold, amber up to twice it, red beyond or never."""
    if days is None:
        return "red"
    seuil = _stale_days(stale_days)
    if days <= seuil:
        return "green"
    if days <= 2 * seuil:
        return "amber"
    return "red"


class BfStepbystepDashboard(models.AbstractModel):
    _name = "bf.stepbystep.dashboard"
    _description = "Step-by-Step dashboard (client engagement tracking)"
    # `AbstractModel` : ce modèle n'a ni champ ni table, il ne sert que de point
    # d'entrée RPC pour le composant OWL. Déclaré `models.Model` + `_auto = False`,
    # il entrait dans `Registry.check_tables_exist()`, qui ne dispense que
    # `_abstract` et les modèles à `_table_query` — d'où un `ERROR
    # odoo.modules.registry: Model <ce modèle> has no table.` journalisé à chaque
    # passe du chargeur sur une base neuve.

    # ------------------------------------------------------------------
    # Public API — called from OWL client action
    # ------------------------------------------------------------------

    @api.model
    def _check_project_user(self):
        """Both public methods (callable over RPC by any user, portal included)
        read projects, clients, tasks and hours in raw SQL: project users only."""
        if not self.env.su and not self.env.user.has_group("project.group_project_user"):
            raise AccessError(_("The progression dashboard is reserved to project users."))

    @api.model
    def get_dashboard_data(self):
        """Return all dashboard data for the OWL component."""
        self._check_project_user()
        today = date.today()

        projects = self._get_projects()
        # The SQL above ignores record rules: keep only the projects this user
        # can read in Project (a private project they do not follow is left out).
        readable = set(self.env["project.project"].search(
            [("id", "in", [p["id"] for p in projects])]).ids)
        projects = [p for p in projects if p["id"] in readable]
        hours_map = self._get_hours_by_project()
        activity_map = self._get_last_activity_by_project([p["id"] for p in projects])
        task_count_map = self._get_task_counts_by_project()
        step_progress_map = self._get_step_progress_by_project()
        next_deadline_map = self._get_next_deadline_by_project()

        project_list = []
        summary = {
            "total_projects": 0,
            "total_hours": 0.0,
            "over_budget": 0,
            "critical_budget": 0,
            "warning_budget": 0,
            "inactive_count": 0,
            "stale_count": 0,
            "completed_count": 0,
            "paused_count": 0,
        }

        for proj in projects:
            pid = proj["id"]
            name = proj["name"] or ""
            is_paused = bool(proj.get("is_paused"))
            hours = hours_map.get(pid, 0.0)
            has_budget, budget, budget_pct, b_status = _budget_figures(
                proj.get("allocated_hours"), hours)

            activity = activity_map.get(pid, {})
            last_date = activity.get("date")
            last_user = activity.get("user", "")
            # Opening the mandate is its first movement: creating a task, or
            # duplicating a template, leaves no trace that counts, and a mandate
            # opened yesterday would otherwise be "inactive" today. Its start
            # date, when set and already reached, plays the same part.
            ouvertures = [d for d in (proj.get("created_on"), proj.get("date_start"))
                          if d and d <= today]
            ouverture = max(ouvertures) if ouvertures else None
            if ouverture and (not last_date or ouverture > last_date):
                last_date, last_user = ouverture, _("Mandate opened")
            if last_date:
                lat_days = max((today - last_date).days, 0)
            else:
                lat_days = -1
            stale_days = _stale_days(proj.get("stale_days"))
            a_status = _activity_status(
                lat_days if lat_days >= 0 else None, stale_days)
            # A mandate that has not started yet cannot be late.
            not_started = bool(proj.get("date_start") and proj["date_start"] > today)
            if not_started:
                a_status = "green"

            task_count = task_count_map.get(pid, 0)
            step_progress = step_progress_map.get(pid, {})

            d_start = proj.get("date_start")
            d_end = proj.get("date_end")
            timeline_pct = 0
            if d_start and d_end:
                total_days = (d_end - d_start).days
                elapsed = (today - d_start).days
                if total_days > 0:
                    timeline_pct = min(100, round((elapsed / total_days) * 100))

            # Current step = lowest step number that is not 100% done.
            # Global progress = average of step percentages (steps with tasks).
            current_step_label = ""
            global_progress = 0
            step_count = 0
            for step_num in sorted(step_progress.keys()):
                step = step_progress[step_num]
                if step["total"] <= 0:
                    continue
                step_count += 1
                global_progress += step["pct"]
                if step["pct"] < 100 and not current_step_label:
                    label = step.get("name") or _("Step %s", step_num)
                    current_step_label = (
                        _("Step %(num)s: %(label)s", num=step_num, label=label)
                        if step.get("name") else _("Step %s", step_num)
                    )

            if step_count > 0:
                global_progress = round(global_progress / step_count, 0)

            # A mandate is "complete" when every progression step that has tasks
            # is fully done (avg of step pcts == 100). Completed projects are
            # pulled out of the at-risk buckets (Inactifs / Ralentis) below: a
            # finished mandate naturally has no recent timesheets, so it would
            # otherwise be mislabelled as inactive.
            is_complete = bool(step_count > 0 and global_progress >= 100)

            # A paused mandate belongs to its own category, not to the sector
            # inferred from its name. Like completed mandates, it is kept out of
            # the at-risk buckets below: a mandate on hold has no recent
            # timesheets and a frozen budget, so it would sit in Inactifs (and
            # possibly a budget alert) forever.
            sector = "pause" if is_paused else _classify_sector(name)

            nxt = next_deadline_map.get(pid, {})
            nxt_date = nxt.get("date")
            nxt_days = (nxt_date - today).days if nxt_date else -1
            nxt_label = nxt.get("label", "")

            project_list.append({
                "id": pid,
                "name": name,
                "partner_name": proj.get("partner_name", ""),
                "partner_id": proj.get("partner_id") or 0,
                "sector": sector,
                "hours_consumed": round(hours, 2),
                "has_budget": has_budget,
                "budget_hours": budget,
                "budget_pct": budget_pct,
                "budget_status": b_status,
                "last_activity_date": str(last_date) if last_date else "",
                "last_activity_user": last_user,
                "last_activity_days": lat_days,
                "activity_status": a_status,
                "stale_days": stale_days,
                # The flag of the daily list: past the mandate's own
                # threshold, still running (neither paused nor complete).
                "stale_flag": bool(
                    a_status != "green" and not is_paused and not is_complete
                    and not not_started),
                "task_count": task_count,
                "current_module": current_step_label,
                "progress_pct": int(global_progress),
                "completed": is_complete,
                "paused": is_paused,
                "date_start": str(proj.get("date_start") or ""),
                "date_end": str(proj.get("date_end") or ""),
                "timeline_pct": timeline_pct,
                "next_deadline_date": str(nxt_date) if nxt_date else "",
                "next_deadline_days": nxt_days,
                "next_deadline_label": nxt_label,
                "portal_published": bool(proj.get("portal_published")),
            })

            summary["total_projects"] += 1
            summary["total_hours"] += hours

            if is_paused:
                summary["paused_count"] += 1
                continue

            if b_status == "over":
                summary["over_budget"] += 1
            elif b_status == "critical":
                summary["critical_budget"] += 1
            elif b_status == "warning":
                summary["warning_budget"] += 1
            if is_complete:
                summary["completed_count"] += 1
            elif a_status == "red":
                summary["inactive_count"] += 1
            elif a_status == "amber":
                summary["stale_count"] += 1

        summary["total_hours"] = round(summary["total_hours"], 1)

        return {
            "summary": summary,
            "projects": project_list,
            # Le bouton de la page client ne paraît qu'à qui peut publier : son
            # adresse porte le jeton privé du client. Le serveur refait la garde.
            "can_view_client_portal": self._peut_voir_la_page_client(),
        }

    @api.model
    def _stale_mandates(self):
        """The running mandates past their own threshold, for the daily list:
        the cards of the dashboard that carry `stale_flag`, the one
        that never moved first, then the longest still. Same reading rights as
        the dashboard: a user who is not a project user gets none."""
        if not self.env.su and not self.env.user.has_group("project.group_project_user"):
            return []
        cartes = [p for p in self.get_dashboard_data()["projects"] if p["stale_flag"]]
        return sorted(cartes, key=lambda p: (
            -(p["last_activity_days"] if p["last_activity_days"] >= 0 else 10 ** 6),
            p["name"]))

    @api.model
    def get_client_detail(self, project_id):
        """Return detailed data for a single client project."""
        self._check_project_user()
        today = date.today()

        Project = self.env["project.project"]
        proj = Project.browse(project_id)
        if not proj.exists():
            return {"error": "Project not found"}
        # Enforce read access (record rules + company scope) before the raw
        # SQL below, so an arbitrary project_id can't exfiltrate another
        # company's / user's mandate detail.
        try:
            proj.check_access("read")
        except Exception:
            return {"error": "Project not found"}
        # The task queries below are raw SQL: restrict them to the tasks the
        # user may read (company rules included), archived ones kept for the
        # chatter history.
        task_ids = self.env["project.task"].with_context(active_test=False).search(
            [("project_id", "=", project_id)]).ids


        self.env.cr.execute("""
            SELECT COALESCE(SUM(unit_amount), 0)
            FROM account_analytic_line
            WHERE project_id = %s
        """, (project_id,))
        hours = self.env.cr.fetchone()[0] or 0.0
        has_budget, budget, budget_pct, b_status = _budget_figures(
            proj.allocated_hours, hours)

        date_start = proj.date_start
        date_end = proj.date
        timeline_pct = 0
        if date_start and date_end:
            total_days = (date_end - date_start).days
            elapsed = (today - date_start).days
            if total_days > 0:
                timeline_pct = min(100, round((elapsed / total_days) * 100, 1))

        # Step progress: read progression_step_number / progression_step_name
        # directly from project.task.type. No more hardcoded keyword map.
        self.env.cr.execute("""
            SELECT
                ptt.progression_step_number AS step_num,
                COALESCE(ptt.progression_step_name->>%(lang)s,
                         ptt.progression_step_name->>'en_US',
                         ptt.progression_step_name #>> '{}',
                         ptt.name->>%(lang)s,
                         ptt.name->>'en_US',
                         '') AS step_name,
                pt.state,
                COUNT(*) AS cnt
            FROM project_task pt
            JOIN project_task_type ptt ON ptt.id = pt.stage_id
            WHERE pt.project_id = %(project_id)s
              AND pt.id = ANY(%(task_ids)s::int[])
              AND pt.active = true
              AND ptt.progression_step_number > 0
            GROUP BY ptt.progression_step_number, ptt.progression_step_name,
                     ptt.name, pt.state
            ORDER BY ptt.progression_step_number
        """, {"lang": self._display_lang(), "project_id": project_id,
              "task_ids": task_ids})
        rows = self.env.cr.dictfetchall()

        step_data = {}
        for row in rows:
            step_num = row["step_num"]
            if step_num is None or step_num <= 0:
                continue
            if step_num not in step_data:
                step_data[step_num] = {
                    "total": 0,
                    "completed": 0,
                    "name": row["step_name"] or _("Step %s", step_num),
                }
            step_data[step_num]["total"] += row["cnt"]
            if row["state"] in ("1_done", "1_canceled"):
                step_data[step_num]["completed"] += row["cnt"]

        modules = []
        for step_num in sorted(step_data.keys()):
            data = step_data[step_num]
            total = data["total"]
            completed = data["completed"]
            pct = round((completed / total) * 100) if total > 0 else 0

            if pct >= 100:
                status = "done"
            elif pct > 0:
                status = "current"
            elif total > 0:
                status = "pending"
            else:
                status = "upcoming"

            modules.append({
                "number": step_num,
                "name": data["name"],
                "total_tasks": total,
                "completed_tasks": completed,
                "progress_pct": pct,
                "status": status,
            })

        # Overdue tasks
        self.env.cr.execute("""
            SELECT pt.id, pt.name, pt.date_deadline,
                   COALESCE(ptt.name->>%(lang)s, ptt.name->>'en_US', '') AS stage_name
            FROM project_task pt
            LEFT JOIN project_task_type ptt ON ptt.id = pt.stage_id
            WHERE pt.project_id = %(project_id)s
              AND pt.id = ANY(%(task_ids)s::int[])
              AND pt.active = true
              AND pt.state NOT IN ('1_done', '1_canceled')
              AND pt.date_deadline < %(today)s
            ORDER BY pt.date_deadline
            LIMIT 20
        """, {"lang": self._display_lang(), "project_id": project_id,
              "today": str(today), "task_ids": task_ids})
        overdue_tasks = [
            {
                "id": r["id"],
                "name": r["name"],
                "deadline": str(r["date_deadline"]),
                "stage": r["stage_name"],
            }
            for r in self.env.cr.dictfetchall()
        ]

        # Upcoming tasks (next 60 days)
        future = today + timedelta(days=60)
        self.env.cr.execute("""
            SELECT pt.id, pt.name, pt.date_deadline,
                   COALESCE(ptt.name->>%(lang)s, ptt.name->>'en_US', '') AS stage_name
            FROM project_task pt
            LEFT JOIN project_task_type ptt ON ptt.id = pt.stage_id
            WHERE pt.project_id = %(project_id)s
              AND pt.id = ANY(%(task_ids)s::int[])
              AND pt.active = true
              AND pt.state NOT IN ('1_done', '1_canceled')
              AND pt.date_deadline >= %(today)s
              AND pt.date_deadline <= %(future)s
            ORDER BY pt.date_deadline
            LIMIT 20
        """, {
            "lang": self._display_lang(), "project_id": project_id,
            "today": str(today), "future": str(future), "task_ids": task_ids,
        })
        upcoming_tasks = [
            {
                "id": r["id"],
                "name": r["name"],
                "deadline": str(r["date_deadline"]),
                "stage": r["stage_name"],
            }
            for r in self.env.cr.dictfetchall()
        ]

        # Recent activity: timesheets + chatter messages.
        # Timesheet lines go through the ORM so the timesheet record rules
        # apply: a user allowed only their own timesheets must not read their
        # colleagues' entries here.
        Line = self.env["account.analytic.line"]
        lines = Line.browse()
        if Line.has_access("read"):
            lines = Line.search(
                [("project_id", "=", project_id)], order="date desc, id desc", limit=10)
        ts_rows = [
            {
                "activity_date": str(line.date) if line.date else "",
                "user_name": line.employee_id.name or "",
                "description": line.task_id.name or "",
                "hours": line.unit_amount or 0.0,
            }
            for line in lines.sudo()
        ]

        self.env.cr.execute("""
            SELECT mm.date::date::text AS activity_date,
                   COALESCE(rp.name, '') AS user_name,
                   COALESCE(mm.subject, COALESCE(pt.name, '')) AS description,
                   0 AS hours,
                   mm.message_type AS activity_type
            FROM mail_message mm
            JOIN project_task pt ON pt.id = mm.res_id
                AND mm.model = 'project.task'
            LEFT JOIN res_partner rp ON rp.id = mm.author_id
            WHERE pt.project_id = %s
              AND pt.id = ANY(%s::int[])
              AND mm.message_type IN ('email', 'comment')
            ORDER BY mm.date DESC
            LIMIT 10
        """, (project_id, task_ids))
        msg_rows = self.env.cr.dictfetchall()

        all_activity = []
        for r in ts_rows:
            all_activity.append({
                "date": r["activity_date"],
                "hours": round(r["hours"], 2),
                "employee": r["user_name"],
                "task": r["description"],
                "type": "timesheet",
            })
        for r in msg_rows:
            all_activity.append({
                "date": r["activity_date"],
                "hours": 0,
                "employee": _abbreviate(r["user_name"]),
                "task": r["description"] or "",
                "type": r["activity_type"],
            })
        all_activity.sort(key=lambda x: x["date"], reverse=True)
        recent_activity = all_activity[:15]

        return {
            "project": {
                "id": project_id,
                "name": proj.name,
                "partner_id": proj.partner_id.id if proj.partner_id else 0,
                "partner_name": proj.partner_id.name if proj.partner_id else "",
                "date_start": str(date_start) if date_start else "",
                "date_end": str(date_end) if date_end else "",
                "timeline_pct": timeline_pct,
                "hours_consumed": round(hours, 2),
                "has_budget": has_budget,
                "budget_hours": budget,
                "budget_pct": budget_pct,
                "budget_status": b_status,
                "remaining_hours": round(max(0, budget - hours), 2) if has_budget else 0,
                "portal_published": bool(proj.progression_portal_published),
                "can_view_client_portal": self._peut_voir_la_page_client(),
            },
            "modules": modules,
            "overdue_tasks": overdue_tasks,
            "upcoming_tasks": upcoming_tasks,
            "recent_activity": recent_activity,
        }

    # ------------------------------------------------------------------
    # Navigation actions
    # ------------------------------------------------------------------

    @api.model
    def action_open_project(self, project_id):
        return {
            "type": "ir.actions.act_window",
            "name": _("Project tasks"),
            "res_model": "project.task",
            "views": [[False, "list"], [False, "form"], [False, "kanban"]],
            "domain": [("project_id", "=", project_id)],
            "context": {"default_project_id": project_id},
        }

    @api.model
    def _peut_voir_la_page_client(self):
        return bool(self.env.su or self.env.user.has_group(GROUPE_PUBLICATION))

    @api.model
    def _projet_a_page_client(self, project_id):
        """Le projet, si l'usager a le droit de publier SON portail et que la
        page est publiée. La même garde que « Copier le lien » de la fiche."""
        self._check_project_user()
        projet = self.env["project.project"].browse(int(project_id)).exists()
        if not projet:
            raise UserError(_("Project not found."))
        projet._progression_exiger_le_droit_de_publier()
        if not projet.active or not projet.progression_portal_published:
            raise UserError(_("The client page of this project is not published."))
        return projet

    @api.model
    def action_open_client_portal(self, project_id):
        """Ouvre l'APERÇU interne de la page client, dans un nouvel onglet.

        🔴 Jamais l'adresse à jeton : sur un mandat à code, son premier
        chargement envoie un courriel au client, et ses formulaires déposent
        au nom du client. L'aperçu ne fait ni l'un ni l'autre.
        """
        projet = self._projet_a_page_client(project_id)
        return {
            "type": "ir.actions.act_url",
            "url": "/progression/preview/%s" % projet.id,
            "target": "new",
        }

    @api.model
    def get_client_portal_url(self, project_id):
        """L'adresse à transmettre au client, pour le presse-papiers."""
        projet = self._projet_a_page_client(project_id)
        projet._progression_assurer_le_jeton()
        return projet._progression_portal_url()

    @api.model
    def action_open_task(self, task_id):
        return {
            "type": "ir.actions.act_window",
            "res_model": "project.task",
            "res_id": task_id,
            "views": [[False, "form"]],
        }

    @api.model
    def action_open_partner(self, partner_id):
        return {
            "type": "ir.actions.act_window",
            "res_model": "res.partner",
            "res_id": partner_id,
            "views": [[False, "form"]],
        }

    # ------------------------------------------------------------------
    # Private helpers
    # ------------------------------------------------------------------

    @api.model
    def _display_lang(self):
        """The key read first in translated names (stages, projects, activity types)."""
        return self.env.lang or "en_US"

    @api.model
    def _get_projects(self):
        """Active client mandates: projects with a configured progression.

        A project counts as a client mandate when at least one of its stages
        carries a progression step number and is visible on the client portal.
        Internal projects, hour banks, templates and personal projects have no
        such stage and stay off the dashboard (18.0.2.4.6). A project that has
        such stages but is checked "Hidden from the progression dashboard" (a
        template to duplicate, a test project) stays off too (18.0.2.10.0).
        """
        # Le SQL brut ne voit pas une écriture encore en cache dans la même
        # transaction (une case cochée juste avant, un essai).
        self.env["project.project"].flush_model()
        self.env.cr.execute("""
            SELECT pp.id,
                   COALESCE(pp.name->>%(lang)s, pp.name->>'en_US',
                            pp.name #>> '{}') AS name,
                   COALESCE(rp.name, '') AS partner_name,
                   pp.partner_id,
                   pp.date_start, pp.date AS date_end,
                   COALESCE(pp.allocated_hours, 0) AS allocated_hours,
                   COALESCE(pp.progression_portal_published, false) AS portal_published,
                   pp.progression_stale_days AS stale_days,
                   pp.create_date::date AS created_on,
                   EXISTS (
                       SELECT 1
                       FROM project_project_project_tags_rel rel
                       JOIN project_tags pt ON pt.id = rel.project_tags_id
                       WHERE rel.project_project_id = pp.id
                         AND lower(COALESCE(pt.name->>'fr_CA',
                                            pt.name->>'en_US',
                                            pt.name #>> '{}', '')) LIKE %(paused)s
                   ) AS is_paused
            FROM project_project pp
            LEFT JOIN res_partner rp ON rp.id = pp.partner_id
            WHERE pp.active = true
              AND NOT COALESCE(pp.progression_dashboard_hidden, false)
              AND (pp.date IS NULL OR pp.date >= CURRENT_DATE)
              AND (pp.company_id IS NULL OR pp.company_id = ANY(%(companies)s))
              AND EXISTS (
                  SELECT 1
                  FROM project_task_type_rel rel_type
                  JOIN project_task_type ptt ON ptt.id = rel_type.type_id
                  WHERE rel_type.project_id = pp.id
                    AND ptt.progression_step_number > 0
                    AND ptt.progression_client_visible
              )
            ORDER BY COALESCE(pp.name->>%(lang)s, pp.name->>'en_US')
        """, {
            "lang": self._display_lang(), "paused": f"%{PAUSED_TAG_FRAGMENT}%",
            "companies": self.env.companies.ids,
        })
        return self.env.cr.dictfetchall()

    @api.model
    def _get_hours_by_project(self):
        self.env.cr.execute("""
            SELECT project_id, SUM(unit_amount) AS total_hours
            FROM account_analytic_line
            WHERE project_id IS NOT NULL
            GROUP BY project_id
        """)
        return {r["project_id"]: r["total_hours"] for r in self.env.cr.dictfetchall()}

    @api.model
    def _get_last_activity_by_project(self, project_ids=None):
        """Last movement per project, and who made it.

        A movement is what moves the mandate itself:
          - a timesheet line on the project;
          - a message on the project or on one of its tasks that leaves the
            team: an email, received or sent, or a message posted to the
            followers. An email counts even when it was filed in the chatter
            as a note (a client's reply often is). An INTERNAL NOTE
            written in the chatter does not count, whoever wrote it: the notes
            are mostly housekeeping (a scripted pass once touched nine
            mandates in one minute), and they hid the mandates that had stood
            still for weeks;
          - a task changing stage or state (closed, reopened, moved on),
            unless the change was made by a batch processing account named
            in the settings, or by OdooBot: a scripted pass closing tasks
            says nothing of the mandate. What those accounts send to the
            client or the followers still counts;
          - the client depositing a document on the progression page, or
            declaring they have nothing to provide.

        `project_ids` bounds every query to the mandates asked for: on a large
        base, reading every message of every task took seconds.
        """
        # Raw SQL below: what is still in the ORM cache of this transaction (a
        # timesheet, a message dated, a task closed just before) must be written.
        self.env.flush_all()
        if project_ids is None:
            self.env.cr.execute("SELECT id FROM project_project")
            project_ids = [r[0] for r in self.env.cr.fetchall()]
        if not project_ids:
            return {}
        ids = list(project_ids)
        # The two tracked fields that count, read once instead of joined.
        self.env.cr.execute("""
            SELECT id FROM ir_model_fields
            WHERE model = 'project.task' AND name IN ('stage_id', 'state')
        """)
        champs_suivis = [r[0] for r in self.env.cr.fetchall()]
        # Who runs batches: OdooBot, always, and the accounts each company
        # names. Read from the relation table, by the task's company
        # (it follows the project's); a task without a company follows every list.
        odoobot = self.env.ref("base.partner_root").id
        candidats = []

        self.env.cr.execute("""
            SELECT DISTINCT ON (aal.project_id)
                aal.project_id,
                aal.date AS activity_date,
                COALESCE(rp.name, '') AS user_name
            FROM account_analytic_line aal
            LEFT JOIN res_users ru ON ru.id = aal.user_id
            LEFT JOIN res_partner rp ON rp.id = ru.partner_id
            WHERE aal.project_id = ANY(%(ids)s)
            ORDER BY aal.project_id, aal.date DESC, aal.id DESC
        """, {"ids": ids})
        candidats += self.env.cr.dictfetchall()

        # Messages on the tasks and on the project itself. An email always
        # counts, and so does an automatic email to the client (a stage's
        # template, a rating request: `auto_comment`), whoever triggered it.
        # A comment counts unless it is internal: `is_internal` is the
        # message's own flag, `mms.internal` the note subtype's. A tracking
        # message counts only for a change of stage or state: the deadline or
        # the assignees moving is housekeeping, not the mandate moving.
        self.env.cr.execute("""
            WITH taches AS (
                SELECT id, project_id, company_id FROM project_task
                WHERE project_id = ANY(%(ids)s)
            ), messages AS (
                SELECT t.project_id, mm.date, mm.id, mm.author_id
                FROM mail_message mm
                JOIN taches t ON t.id = mm.res_id
                LEFT JOIN mail_message_subtype mms ON mms.id = mm.subtype_id
                WHERE mm.model = 'project.task'
                  AND (mm.message_type IN ('email', 'email_outgoing', 'auto_comment')
                       OR (mm.message_type = 'comment'
                           AND NOT COALESCE(mm.is_internal, false)
                           AND NOT COALESCE(mms.internal, false)))
                UNION ALL
                SELECT mm.res_id, mm.date, mm.id, mm.author_id
                FROM mail_message mm
                LEFT JOIN mail_message_subtype mms ON mms.id = mm.subtype_id
                WHERE mm.model = 'project.project'
                  AND mm.res_id = ANY(%(ids)s)
                  AND (mm.message_type IN ('email', 'email_outgoing', 'auto_comment')
                       OR (mm.message_type = 'comment'
                           AND NOT COALESCE(mm.is_internal, false)
                           AND NOT COALESCE(mms.internal, false)))
                UNION ALL
                SELECT t.project_id, mm.date, mm.id, mm.author_id
                FROM mail_message mm
                JOIN taches t ON t.id = mm.res_id
                WHERE mm.model = 'project.task'
                  AND mm.message_type = 'notification'
                  AND EXISTS (
                      SELECT 1 FROM mail_tracking_value mtv
                      WHERE mtv.mail_message_id = mm.id
                        AND mtv.field_id = ANY(%(champs)s)
                  )
                  AND mm.author_id IS DISTINCT FROM %(odoobot)s
                  AND NOT EXISTS (
                      SELECT 1
                      FROM res_company_progression_batch_user_rel lot
                      JOIN res_users ru_lot ON ru_lot.id = lot.user_id
                      WHERE ru_lot.partner_id = mm.author_id
                        AND (t.company_id IS NULL OR lot.company_id = t.company_id)
                  )
            )
            SELECT DISTINCT ON (m.project_id)
                m.project_id,
                m.date::date AS activity_date,
                COALESCE(rp.name, '') AS user_name
            FROM messages m
            LEFT JOIN res_partner rp ON rp.id = m.author_id
            ORDER BY m.project_id, m.date DESC, m.id DESC
        """, {"ids": ids, "champs": champs_suivis, "odoobot": odoobot})
        candidats += self.env.cr.dictfetchall()

        # What the client did on the progression page. Named "Client", not after
        # the project's partner: on a mandate paid by one company for another
        # (a funding body for the beneficiary), that partner is not who deposited.
        self.env.cr.execute("""
            WITH gestes AS (
                SELECT project_id, deposited_at AS date, id
                FROM bf_progression_deposit
                WHERE project_id = ANY(%(ids)s) AND deposited_at IS NOT NULL
                UNION ALL
                SELECT project_id, declared_at, id
                FROM bf_progression_waiver
                WHERE project_id = ANY(%(ids)s) AND declared_at IS NOT NULL
            )
            SELECT DISTINCT ON (g.project_id)
                g.project_id,
                g.date::date AS activity_date
            FROM gestes g
            ORDER BY g.project_id, g.date DESC, g.id DESC
        """, {"ids": ids})
        client = _("Client")
        candidats += [dict(r, label=client) for r in self.env.cr.dictfetchall()]

        result = {}
        for r in candidats:
            quand = r["activity_date"]
            if not quand:
                continue
            existant = result.get(r["project_id"])
            if not existant or quand > existant["date"]:
                result[r["project_id"]] = {
                    "date": quand,
                    "user": r.get("label") or _abbreviate(r.get("user_name")),
                }
        return result

    @api.model
    def _get_task_counts_by_project(self):
        self.env.cr.execute("""
            SELECT project_id, COUNT(*) AS cnt
            FROM project_task
            WHERE active = true
            GROUP BY project_id
        """)
        return {r["project_id"]: r["cnt"] for r in self.env.cr.dictfetchall()}

    @api.model
    def _get_step_progress_by_project(self):
        """Per-project step progress, keyed by step number.

        Reads progression_step_number / progression_step_name directly from
        project.task.type. Stages with progression_step_number = 0 are
        excluded from the progression visualization.
        """
        self.env.cr.execute("""
            SELECT
                pt.project_id,
                ptt.progression_step_number AS step_num,
                COALESCE(ptt.progression_step_name->>%(lang)s,
                         ptt.progression_step_name->>'en_US',
                         ptt.progression_step_name #>> '{}',
                         ptt.name->>%(lang)s,
                         ptt.name->>'en_US',
                         '') AS step_name,
                pt.state,
                COUNT(*) AS cnt
            FROM project_task pt
            JOIN project_task_type ptt ON ptt.id = pt.stage_id
            WHERE pt.active = true
              AND ptt.progression_step_number > 0
            GROUP BY pt.project_id, ptt.progression_step_number,
                     ptt.progression_step_name, ptt.name, pt.state
        """, {"lang": self._display_lang()})

        result = {}
        for row in self.env.cr.dictfetchall():
            pid = row["project_id"]
            step_num = row["step_num"]
            if step_num is None or step_num <= 0:
                continue

            if pid not in result:
                result[pid] = {}
            if step_num not in result[pid]:
                result[pid][step_num] = {
                    "total": 0,
                    "completed": 0,
                    "pct": 0,
                    "name": row["step_name"] or _("Step %s", step_num),
                }

            result[pid][step_num]["total"] += row["cnt"]
            if row["state"] in ("1_done", "1_canceled"):
                result[pid][step_num]["completed"] += row["cnt"]

        for pid in result:
            for step_num in result[pid]:
                step = result[pid][step_num]
                if step["total"] > 0:
                    step["pct"] = round((step["completed"] / step["total"]) * 100)

        return result

    @api.model
    def _get_next_deadline_by_project(self):
        """Soonest upcoming deadline per project — activities + task deadlines."""
        today_str = str(date.today())

        self.env.cr.execute("""
            SELECT DISTINCT ON (pt.project_id)
                pt.project_id,
                ma.date_deadline,
                COALESCE(mat.name->>%(lang)s, mat.name->>'en_US',
                         mat.name #>> '{}', '') AS type_name,
                COALESCE(ma.summary, '') AS summary
            FROM mail_activity ma
            JOIN project_task pt ON pt.id = ma.res_id
                AND ma.res_model = 'project.task'
            LEFT JOIN mail_activity_type mat ON mat.id = ma.activity_type_id
            WHERE pt.project_id IS NOT NULL
              AND ma.date_deadline >= %(today)s
            ORDER BY pt.project_id, ma.date_deadline
        """, {"lang": self._display_lang(), "today": today_str})
        result = {}
        for r in self.env.cr.dictfetchall():
            label = r["summary"] or r["type_name"] or _("Activity")
            result[r["project_id"]] = {
                "date": r["date_deadline"],
                "label": label,
            }

        self.env.cr.execute("""
            SELECT DISTINCT ON (pt.project_id)
                pt.project_id,
                pt.date_deadline::date AS date_deadline,
                pt.name AS task_name
            FROM project_task pt
            WHERE pt.active = true
              AND pt.state NOT IN ('1_done', '1_canceled')
              AND pt.date_deadline >= %s
              AND pt.project_id IS NOT NULL
            ORDER BY pt.project_id, pt.date_deadline::date
        """, (today_str,))
        for r in self.env.cr.dictfetchall():
            pid = r["project_id"]
            existing = result.get(pid)
            if not existing or r["date_deadline"] < existing["date"]:
                result[pid] = {
                    "date": r["date_deadline"],
                    "label": r["task_name"] or _("Task"),
                }

        return result
