# License AGPL-3.0 or later (https://www.gnu.org/licenses/agpl).

import logging
from datetime import timedelta

from odoo import api, fields, models

from .hosting_lang import reader_lang

_logger = logging.getLogger(__name__)


def _human_bytes(n):
    if not n:
        return "0 B"
    for unit in ("B", "KB", "MB", "GB", "TB", "PB"):
        if n < 1024.0:
            return f"{n:.2f} {unit}" if unit != "B" else f"{int(n)} {unit}"
        n /= 1024.0
    return f"{n:.2f} EB"


class HostingDashboard(models.AbstractModel):
    _name = "hosting.dashboard"
    _description = "Hosting dashboard"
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
    def get_dashboard_data(self, use_kept=False):
        """Return all dashboard data as a single dict for the OWL component.

        ``use_kept`` (the component passes it when the dashboard opens): serve
        this user's last computation if it is younger than the
        ``hosting.dashboard_keep_minutes`` setting, instead of recomputing.
        Every other caller (XML-RPC tools, the Reload button)
        gets fresh figures, as before. ``computed_at`` and ``kept`` say which
        one the caller got.
        """
        Garde = self.env["hosting.dashboard.snapshot"]
        if use_kept:
            garde = Garde._lire()
            if garde:
                return dict(
                    garde.payload,
                    computed_at=fields.Datetime.to_string(garde.computed_at),
                    kept=True,
                )
        calcule_a = self.env.cr.now()
        data = self._compute_dashboard_data()
        Garde._garder(data, calcule_a)
        return dict(data, computed_at=fields.Datetime.to_string(calcule_a), kept=False)

    @api.model
    def _compute_dashboard_data(self):
        services_flat = self._get_uptime_by_service()
        return {
            "uptime_overview": self._get_uptime_overview(),
            "uptime_by_service": services_flat,
            "uptime_by_software": self._group_by_software(services_flat),
            "alerts": self._get_alerts(),
            "expiring": self._get_expiring(),
            "maintenance": self._get_maintenance(),
            "backups": self._get_backups(),
            "services": self._get_services(),
            "domains": self._get_domains(),
            "security": self._get_security(),
        }

    # ------------------------------------------------------------------
    # Action methods — called via orm.call from the OWL component
    # ------------------------------------------------------------------

    @api.model
    def _audit_lang(self):
        """Langue du journal d'audit : il est relu par les opérateurs, pas par
        l'usager qui clique ; celle de la société si elle est installée, sinon en_US
        (une langue désactivée ferait lever `env.lang`)."""
        return reader_lang(self.env)

    @api.model
    def action_refresh_all(self):
        """Run health checks + version checks + Docker checks, return summary."""
        # Journal d'audit : relu par les opérateurs, dans la langue de la société.
        journal = self.with_context(lang=self._audit_lang())
        journal.env["hosting.audit.log"]._log_event(
            action_type="health_check",
            category="ops",
            description=journal.env._("Full dashboard refresh (health + versions + Docker)"),
            res_model=self._name,
        )
        health_check_count = 0
        health_check_errors = []
        version_check_count = 0
        version_check_errors = []

        Service = self.env["hosting.service"]
        all_services = Service.search([])

        # 1. Health checks
        services_to_check = Service.search([
            ("state", "=", "active"),
            ("server_url", "!=", False),
            # 🔴 Une fiche d'une autre nature ne se sonde PAS par un GET, même
            # si elle porte une URL : le relevé « up » qui en sortirait
            # deviendrait son dernier état et l'ancre de cadence de sa vraie
            # sonde.
            ("health_kind", "=", "http"),
        ])

        try:
            import requests
            has_requests = True
        except ImportError:
            has_requests = False
            health_check_errors.append(self.env._("The requests library is not installed."))

        if has_requests:
            for service in services_to_check:
                try:
                    response = requests.get(
                        service.server_url,
                        timeout=10,
                        allow_redirects=True,
                        headers={"User-Agent": "Odoo-Hosting-Health-Check/1.0"},
                    )
                    status = "up" if response.status_code < 400 else "degraded"
                    self.env["hosting.health.check"].create({
                        "service_id": service.id,
                        "status": status,
                        "response_time_ms": int(
                            response.elapsed.total_seconds() * 1000
                        ),
                        "http_status_code": response.status_code,
                    })
                    health_check_count += 1
                except requests.Timeout:
                    self.env["hosting.health.check"].create({
                        "service_id": service.id,
                        "status": "timeout",
                        "error_message": self.env._("The request timed out after 10 seconds"),
                    })
                    health_check_count += 1
                except requests.RequestException as e:
                    self.env["hosting.health.check"].create({
                        "service_id": service.id,
                        "status": "down",
                        "error_message": str(e)[:500],
                    })
                    health_check_count += 1
                    health_check_errors.append(
                        f"{service.name}: {str(e)[:100]}"
                    )
                except Exception as e:
                    _logger.exception(
                        "Error checking health for service %s", service.name
                    )
                    health_check_errors.append(
                        f"{service.name}: {str(e)[:100]}"
                    )

        # 2. Version checks
        Software = self.env["hosting.software"]
        software_to_check = Software.search([
            ("version_check_method", "!=", "none"),
        ])

        for software in software_to_check:
            try:
                software._check_version()
                version_check_count += 1
            except Exception as e:
                _logger.exception("Version check failed for %s", software.name)
                version_check_errors.append(
                    f"{software.name}: {str(e)[:100]}"
                )

        # 3. Docker container versions
        docker_check_count = 0
        docker_check_errors = []
        try:
            docker_results = Service._check_docker_versions()
            docker_check_count = docker_results.get("checked", 0)
            docker_check_errors = docker_results.get("errors", [])
        except Exception as e:
            _logger.exception("Docker version check failed")
            docker_check_errors.append(self.env._("Docker check error: %s", str(e)[:100]))

        # 4. Recompute stored fields
        if all_services:
            all_services.invalidate_recordset(
                ["update_available", "storage_alert", "storage_used_percent"]
            )
            for service in all_services:
                _ = service.update_available
                _ = service.storage_alert

        all_errors = (
            health_check_errors + version_check_errors + docker_check_errors
        )
        return {
            "health_check_count": health_check_count,
            "version_check_count": version_check_count,
            "docker_check_count": docker_check_count,
            "errors": all_errors,
        }

    @api.model
    def action_run_health_checks(self):
        """Run health checks on all active services with URLs."""
        journal = self.with_context(lang=self._audit_lang())
        journal.env["hosting.audit.log"]._log_event(
            action_type="health_check",
            category="ops",
            description=journal.env._("Manual health check started from the dashboard"),
            res_model=self._name,
        )
        Service = self.env["hosting.service"]
        services_to_check = Service.search([
            ("state", "=", "active"),
            ("server_url", "!=", False),
            # 🔴 Une fiche d'une autre nature ne se sonde PAS par un GET, même
            # si elle porte une URL : le relevé « up » qui en sortirait
            # deviendrait son dernier état et l'ancre de cadence de sa vraie
            # sonde.
            ("health_kind", "=", "http"),
        ])

        if not services_to_check:
            return {"checked": 0, "up": 0, "down": 0}

        try:
            import requests
        except ImportError:
            return {"error": self.env._("The requests library is not installed.")}

        checked = 0
        up_count = 0
        down_count = 0

        for service in services_to_check:
            try:
                response = requests.get(
                    service.server_url,
                    timeout=10,
                    allow_redirects=True,
                    headers={"User-Agent": "Odoo-Hosting-Health-Check/1.0"},
                )
                status = "up" if response.status_code < 400 else "degraded"
                self.env["hosting.health.check"].create({
                    "service_id": service.id,
                    "status": status,
                    "response_time_ms": int(
                        response.elapsed.total_seconds() * 1000
                    ),
                    "http_status_code": response.status_code,
                })
                if status == "up":
                    up_count += 1
                else:
                    down_count += 1
                checked += 1
            except requests.Timeout:
                self.env["hosting.health.check"].create({
                    "service_id": service.id,
                    "status": "timeout",
                    "error_message": self.env._("The request timed out after 10 seconds"),
                })
                down_count += 1
                checked += 1
            except Exception as e:
                self.env["hosting.health.check"].create({
                    "service_id": service.id,
                    "status": "down",
                    "error_message": str(e)[:500],
                })
                down_count += 1
                checked += 1

        return {"checked": checked, "up": up_count, "down": down_count}

    @api.model
    def action_check_versions(self):
        """Check for new versions on all software with auto-check enabled."""
        Software = self.env["hosting.software"]
        software_to_check = Software.search([
            ("version_check_method", "!=", "none"),
        ])

        if not software_to_check:
            return {"checked": 0, "errors": []}

        checked = 0
        errors = []

        for software in software_to_check:
            try:
                software._check_version()
                checked += 1
            except Exception as e:
                errors.append(f"{software.name}: {str(e)[:50]}")

        return {"checked": checked, "errors": errors}

    # ------------------------------------------------------------------
    # Navigation actions — return act_window dicts
    # ------------------------------------------------------------------

    @api.model
    def action_view_expiring_30(self):
        today = fields.Date.today()
        return {
            "type": "ir.actions.act_window",
            "name": self.env._("Expiring in 30 days"),
            "res_model": "hosting.service",
            "views": [[False, "list"], [False, "form"], [False, "kanban"]],
            "domain": [
                ("state", "=", "active"),
                ("date_expiration", ">", str(today)),
                ("date_expiration", "<=", str(today + timedelta(days=30))),
            ],
        }

    @api.model
    def action_view_expiring_60(self):
        today = fields.Date.today()
        return {
            "type": "ir.actions.act_window",
            "name": self.env._("Expiring in 60 days"),
            "res_model": "hosting.service",
            "views": [[False, "list"], [False, "form"], [False, "kanban"]],
            "domain": [
                ("state", "=", "active"),
                ("date_expiration", ">", str(today)),
                ("date_expiration", "<=", str(today + timedelta(days=60))),
            ],
        }

    @api.model
    def action_view_expiring_90(self):
        today = fields.Date.today()
        return {
            "type": "ir.actions.act_window",
            "name": self.env._("Expiring in 90 days"),
            "res_model": "hosting.service",
            "views": [[False, "list"], [False, "form"], [False, "kanban"]],
            "domain": [
                ("state", "=", "active"),
                ("date_expiration", ">", str(today)),
                ("date_expiration", "<=", str(today + timedelta(days=90))),
            ],
        }

    @api.model
    def action_view_updates(self):
        return {
            "type": "ir.actions.act_window",
            "name": self.env._("Available updates"),
            "res_model": "hosting.service",
            "views": [[False, "list"], [False, "form"], [False, "kanban"]],
            "domain": [
                ("state", "=", "active"),
                ("update_available", "=", True),
            ],
        }

    @api.model
    def action_view_storage_alerts(self):
        return {
            "type": "ir.actions.act_window",
            "name": self.env._("Storage alerts"),
            "res_model": "hosting.service",
            "views": [[False, "list"], [False, "form"], [False, "kanban"]],
            "domain": [
                ("state", "=", "active"),
                ("storage_alert", "=", True),
            ],
        }

    @api.model
    def action_view_health_issues(self):
        return {
            "type": "ir.actions.act_window",
            "name": self.env._("Health issues"),
            "res_model": "hosting.service",
            "views": [[False, "list"], [False, "form"], [False, "kanban"]],
            # 🔴 Juger sur l'ÉTAT, plus sur `is_service_up`. Ce booléen a
            # maintenant trois causes de fausseté : en panne, jamais mesuré
            #, ou mesuré sans réponse de l'agent. Les deux dernières
            # ne sont pas des pannes, et une liste de pannes qui les contient
            # se fait ignorer — ce qui emporte les vraies avec elles.
            # ⚠️ Et `health_coverage` : un service déclaré hors de portée
            # garde son dernier relevé, qui peut être une panne vieille de six
            # mois. Il figurerait dans cette liste pour toujours.
            "domain": [
                ("state", "=", "active"),
                ("health_coverage", "=", "probed"),
                ("last_health_status", "in", ["down", "timeout", "degraded"]),
            ],
        }

    @api.model
    def action_view_unmonitored_services(self):
        return {
            "type": "ir.actions.act_window",
            "name": self.env._("Services without a probe"),
            "res_model": "hosting.service",
            "views": [[False, "list"], [False, "form"], [False, "kanban"]],
            "domain": [
                ("state", "=", "active"),
                ("health_coverage", "=", "no_data"),
            ],
        }

    @api.model
    def action_view_active_services(self):
        return {
            "type": "ir.actions.act_window",
            "name": self.env._("Active services"),
            "res_model": "hosting.service",
            "views": [[False, "list"], [False, "form"], [False, "kanban"]],
            "domain": [("state", "=", "active")],
        }

    @api.model
    def action_view_suspended_services(self):
        return {
            "type": "ir.actions.act_window",
            "name": self.env._("Suspended services"),
            "res_model": "hosting.service",
            "views": [[False, "list"], [False, "form"], [False, "kanban"]],
            "domain": [("state", "=", "suspended")],
        }

    @api.model
    def action_view_expired_services(self):
        return {
            "type": "ir.actions.act_window",
            "name": self.env._("Expired services"),
            "res_model": "hosting.service",
            "views": [[False, "list"], [False, "form"], [False, "kanban"]],
            "domain": [("state", "=", "expired")],
        }

    @api.model
    def action_view_maintenance_overdue(self):
        today = fields.Date.today()
        return {
            "type": "ir.actions.act_window",
            "name": self.env._("Overdue maintenance"),
            "res_model": "hosting.maintenance.schedule",
            "views": [[False, "list"], [False, "form"]],
            "domain": [
                ("active", "=", True),
                ("next_due", "<", str(today)),
                *self.env["hosting.maintenance.schedule"]._target_active_domain(),
            ],
            "context": {"search_default_group_by_service": 1},
        }

    @api.model
    def action_view_maintenance_due_week(self):
        today = fields.Date.today()
        return {
            "type": "ir.actions.act_window",
            "name": self.env._("Due this week"),
            "res_model": "hosting.maintenance.schedule",
            "views": [[False, "list"], [False, "form"]],
            "domain": [
                ("active", "=", True),
                ("next_due", ">=", str(today)),
                ("next_due", "<=", str(today + timedelta(days=7))),
                *self.env["hosting.maintenance.schedule"]._target_active_domain(),
            ],
            "context": {"search_default_group_by_service": 1},
        }

    @api.model
    def action_view_maintenance_due_month(self):
        today = fields.Date.today()
        return {
            "type": "ir.actions.act_window",
            "name": self.env._("Due this month"),
            "res_model": "hosting.maintenance.schedule",
            "views": [[False, "list"], [False, "form"]],
            "domain": [
                ("active", "=", True),
                ("next_due", ">=", str(today)),
                ("next_due", "<=", str(today + timedelta(days=30))),
                *self.env["hosting.maintenance.schedule"]._target_active_domain(),
            ],
            "context": {"search_default_group_by_service": 1},
        }

    @api.model
    def action_view_backup_runs(self):
        return {
            "type": "ir.actions.act_window",
            "name": self.env._("Backup runs"),
            "res_model": "hosting.backup.run",
            "views": [[False, "list"], [False, "form"]],
            "context": {"search_default_filter_month": 1},
        }

    @api.model
    def _action_services(self, name, domain):
        return {
            "type": "ir.actions.act_window",
            "name": name,
            "res_model": "hosting.service",
            "view_mode": "list,form",
            "domain": domain,
        }

    @api.model
    def action_view_services_backup_missing(self):
        return self._action_services(
            self.env._("Services expected in the pipeline with no backup seen"),
            [("backup_status", "=", "missing")],
        )

    @api.model
    def action_view_services_backup_stale(self):
        return self._action_services(
            self.env._("Services whose last backup is older than the limit"),
            [("backup_status", "=", "stale")],
        )

    @api.model
    def action_view_services_backup_undecided(self):
        return self._action_services(
            self.env._("Services whose backup expectation is undecided"),
            [("backup_status", "=", "undecided")],
        )

    @api.model
    def action_view_discovered_repositories(self):
        return {
            "type": "ir.actions.act_window",
            "name": self.env._("Destinations discovered, not acknowledged"),
            "res_model": "hosting.backup.repository",
            "view_mode": "list,form",
            "domain": [("discovered", "=", True)],
        }

    @api.model
    def action_view_failed_backups(self):
        return {
            "type": "ir.actions.act_window",
            "name": self.env._("Failed backups"),
            "res_model": "hosting.backup.run",
            "views": [[False, "list"], [False, "form"]],
            "domain": [("state", "in", ["failed", "partial"])],
        }

    @api.model
    def action_view_restic_repositories(self):
        return {
            "type": "ir.actions.act_window",
            "name": self.env._("Restic repositories"),
            "res_model": "hosting.backup.repository",
            "views": [[False, "list"], [False, "form"]],
            "context": {"search_default_group_category": 1},
        }

    @api.model
    def action_view_restic_snapshots(self):
        return {
            "type": "ir.actions.act_window",
            "name": self.env._("Restic snapshots (24h)"),
            "res_model": "hosting.backup.snapshot",
            "views": [[False, "list"]],
            "domain": [
                (
                    "snapshot_date",
                    ">=",
                    fields.Datetime.to_string(
                        fields.Datetime.subtract(fields.Datetime.now(), hours=24)
                    ),
                )
            ],
        }

    @api.model
    def action_view_health_checks(self):
        return {
            "type": "ir.actions.act_window",
            "name": self.env._("Health checks"),
            "res_model": "hosting.health.check",
            "views": [[False, "list"], [False, "form"]],
        }

    # ------------------------------------------------------------------
    # Private helpers — build each dashboard section
    # ------------------------------------------------------------------

    @api.model
    def _get_uptime_overview(self):
        """Fleet-wide uptime %, avg response time, services down."""
        self.env.cr.execute("""
            SELECT
                COUNT(*) AS total,
                COUNT(*) FILTER (WHERE status = 'up') AS up_count,
                ROUND(AVG(response_time_ms) FILTER (
                    WHERE status = 'up' AND response_time_ms > 0
                ))::int AS avg_ms
            FROM hosting_health_check
            WHERE check_date >= NOW() - INTERVAL '24 hours'
              AND NOT excluded_from_stats
              -- `unknown` = la sonde n'a pas pu savoir (agent muet) : ni up
              -- ni down, donc hors de la moyenne.
              AND status != 'unknown'
        """)
        row = self.env.cr.dictfetchone()
        total = row["total"] or 0
        up_count = row["up_count"] or 0
        uptime_pct = round((up_count / total) * 100, 1) if total else 0.0
        avg_response_ms = row["avg_ms"] or 0

        # Current down count via lateral join (one query for all services).
        # Excluded checks are skipped so an ignored external incident doesn't
        # count a service as down.
        #
        # 🔴 La portée ne peut plus être « a une URL » : une sonde de conteneur
        # n'en a pas, et les dix-huit services qu'elle couvre seraient restés
        # hors du tableau — c'est-à-dire invisibles, exactement comme avant
        #. Elle devient « éprouvé par quelque chose, et pas
        # déclaré hors de portée ».
        # 🔴 La portée n'est PLUS « a une URL, ou n'est pas HTTP ». Mesuré sur
        # une base réelle : un PBX Asterisk est `health_kind = http` SANS
        # `server_url` et reçoit de vrais relevés d'un écrivain qui n'est pas
        # ce cron. Il tombait hors de tous les chiffres, « services en panne »
        # compris : s'il était tombé, aucun compteur ne l'aurait dit.
        #
        # Et les deux nombres doivent s'additionner : surveillés (éprouvés) +
        # sans sonde = les fiches actives qu'on prétend surveiller. Avec
        # l'ancienne portée, les dix-sept sondes de conteneur entraient dans
        # « surveillés » avant d'avoir reçu un seul dépôt.
        # ⚠️ `hs.active` : tout `search` de l'ORM écarte les archivées par
        # défaut, le SQL brut non. Dix fiches `active = false` portent encore
        # `state = 'active'` en production — elles entraient dans « surveillés »
        # et dans « sans sonde ».
        rendement = """
              AND hs.active
              AND NOT COALESCE(hs.health_exempt, false)
        """
        self.env.cr.execute("""
            SELECT COUNT(*) FROM hosting_service hs
            CROSS JOIN LATERAL (
                SELECT status FROM hosting_health_check hc
                WHERE hc.service_id = hs.id
                  AND NOT hc.excluded_from_stats
                ORDER BY hc.check_date DESC LIMIT 1
            ) latest
            WHERE hs.state = 'active'
        """ + rendement + """
              -- ⚠️ `unknown` n'est pas une panne du service : c'est la mesure
              -- qui manque. Le compter ici ferait d'une panne de l'agent une
              -- panne de dix-huit services.
              AND latest.status NOT IN ('up', 'unknown')
        """)
        down_count = self.env.cr.fetchone()[0] or 0

        # « Surveillés » = ce qui est réellement MESURÉ, pas ce qui porte une
        # URL : c'est le seul sens qui fait de « surveillés + sans sonde » le
        # parc entier.
        self.env.cr.execute(
            """SELECT COUNT(*) FROM hosting_service hs
               WHERE hs.state = 'active'
                 AND hs.health_coverage = 'probed'""" + rendement
        )
        monitored = self.env.cr.fetchone()[0] or 0

        # 🔴 Le chiffre qui manquait au tableau : « 64 services surveillés »
        # était exact pour les 64 qu'il regardait, et muet sur les 24 autres.
        # Un décompte d'angles morts qui ne s'affiche nulle part ne corrige
        # rien.
        self.env.cr.execute("""
            SELECT COUNT(*) FROM hosting_service
            WHERE state = 'active' AND active
              AND health_coverage = 'no_data'
        """)
        unmonitored = self.env.cr.fetchone()[0] or 0

        self.env.cr.execute("""
            SELECT COUNT(*) FROM hosting_service hs
            CROSS JOIN LATERAL (
                SELECT status FROM hosting_health_check hc
                WHERE hc.service_id = hs.id
                  AND NOT hc.excluded_from_stats
                ORDER BY hc.check_date DESC LIMIT 1
            ) latest
            WHERE hs.state = 'active'
        """ + rendement + """
              AND latest.status = 'unknown'
        """)
        unknown_count = self.env.cr.fetchone()[0] or 0

        return {
            "uptime_pct": uptime_pct,
            "avg_response_ms": avg_response_ms,
            "down_count": down_count,
            "total_checks_24h": total,
            "monitored_services": monitored,
            "unmonitored_services": unmonitored,
            "unknown_services": unknown_count,
        }

    @api.model
    def _uptime_rows(self):
        """Raw per-service counts behind `_get_uptime_by_service`.

        🔴 Sur un grand parc, cette requête faisait à elle seule la lenteur
        d'ouverture du tableau (des millions de relevés bruts relus à chaque
        fois). Deux causes, deux remèdes :

        - le dernier relevé par service sortait d'un `DISTINCT ON` qui parcourt
          TOUT l'index ; un `LATERAL … LIMIT 1` par service, comme dans
          `_get_uptime_overview`, le lit en quelques millisecondes ;
        - les fenêtres relisaient trente jours de brut ; elles additionnent
          maintenant les heures complètes du cumul (`hosting.health.hourly`)
          et ne lisent en brut que ce qu'il ne couvre pas : le bout d'heure au
          début de chaque fenêtre, et tout ce qui suit la couverture.

        Les chiffres sont ceux de la requête d'origine, au relevé près : une
        fenêtre commence à `maintenant - durée`, pas à une heure ronde.
        """
        from .hosting_health_hourly import RELECTURE_HEURES, heure_de, heure_suivante

        lang = self.env.lang or "en_US"
        maintenant = self.env.cr.now()
        debuts = {
            "24h": maintenant - timedelta(hours=24),
            "7d": maintenant - timedelta(days=7),
            "30d": maintenant - timedelta(days=30),
        }
        params = {"lang": lang}
        for fenetre, debut in debuts.items():
            params["s" + fenetre] = debut
            params["c" + fenetre] = heure_suivante(debut)
        # Sans cumul, la couverture se replie sur le début de la plus longue
        # fenêtre : le cumul ne fournit rien et tout se lit en brut.
        #
        # 🔴 Et jamais plus tard que les `RELECTURE_HEURES` dernières heures : une
        # transaction longue (« Tout rafraîchir ») peut valider des relevés d'une
        # heure que le cron vient de figer sans eux, et que son crochet n'a pas
        # vue couverte ; le cron ne les ramasse qu'à son passage suivant. Ces
        # heures-là se relisent donc toujours en brut. La même
        # borne neutralise une couverture dans le futur, si l'horloge reculait.
        couvert = self.env["hosting.health.hourly"]._couvert_jusqu_a()
        params["t"] = min(couvert or params["c30d"],
                          heure_de(maintenant) - timedelta(hours=RELECTURE_HEURES))

        def dans_brut(f):
            return ("hc.check_date >= %(s{f})s AND (hc.check_date < %(c{f})s"
                    " OR hc.check_date >= %(t)s)").format(f=f)

        self.env["hosting.health.check"].flush_model()
        self.env["hosting.health.hourly"].flush_model()
        self.env.cr.execute("""
            WITH brut AS (
                SELECT
                    hc.service_id,
                    COUNT(*) FILTER (WHERE """ + dans_brut("24h") + """) AS total_24h,
                    COUNT(*) FILTER (WHERE """ + dans_brut("24h") + """
                                       AND hc.status = 'up') AS up_24h,
                    COUNT(*) FILTER (WHERE """ + dans_brut("7d") + """) AS total_7d,
                    COUNT(*) FILTER (WHERE """ + dans_brut("7d") + """
                                       AND hc.status = 'up') AS up_7d,
                    COUNT(*) FILTER (WHERE """ + dans_brut("30d") + """) AS total_30d,
                    COUNT(*) FILTER (WHERE """ + dans_brut("30d") + """
                                       AND hc.status = 'up') AS up_30d,
                    SUM(hc.response_time_ms) FILTER (WHERE """ + dans_brut("30d") + """
                        AND hc.status = 'up' AND hc.response_time_ms > 0) AS rsum,
                    COUNT(*) FILTER (WHERE """ + dans_brut("30d") + """
                        AND hc.status = 'up' AND hc.response_time_ms > 0) AS rcnt
                FROM hosting_health_check hc
                WHERE hc.check_date >= %(s30d)s
                  AND (hc.check_date >= %(t)s
                       OR hc.check_date < %(c30d)s
                       OR (hc.check_date >= %(s7d)s AND hc.check_date < %(c7d)s)
                       OR (hc.check_date >= %(s24h)s AND hc.check_date < %(c24h)s))
                  AND NOT hc.excluded_from_stats
                  AND hc.status != 'unknown'
                GROUP BY hc.service_id
            ),
            cumul AS (
                SELECT
                    hh.service_id,
                    SUM(hh.check_count) FILTER (WHERE hh.hour >= %(c24h)s) AS total_24h,
                    SUM(hh.up_count) FILTER (WHERE hh.hour >= %(c24h)s) AS up_24h,
                    SUM(hh.check_count) FILTER (WHERE hh.hour >= %(c7d)s) AS total_7d,
                    SUM(hh.up_count) FILTER (WHERE hh.hour >= %(c7d)s) AS up_7d,
                    SUM(hh.check_count) AS total_30d,
                    SUM(hh.up_count) AS up_30d,
                    SUM(hh.response_sum_ms) AS rsum,
                    SUM(hh.response_count) AS rcnt
                FROM hosting_health_hourly hh
                WHERE hh.hour >= %(c30d)s AND hh.hour < %(t)s
                GROUP BY hh.service_id
            )
            SELECT
                hs.id AS service_id,
                hs.name AS service_name,
                COALESCE(hs.code, '') AS service_code,
                COALESCE(rp.name, '') AS partner_name,
                COALESCE(hs.server_url, '') AS server_url,
                hs.software_id AS software_id,
                COALESCE(sw.name->>%(lang)s, sw.name->>'en_US', '') AS software_name,
                COALESCE(lc.status, 'unknown') AS current_status,
                lc.check_date AS last_check,
                (COALESCE(b.total_24h, 0) + COALESCE(c.total_24h, 0))::int AS total_24h,
                (COALESCE(b.up_24h, 0) + COALESCE(c.up_24h, 0))::int AS up_24h,
                (COALESCE(b.total_7d, 0) + COALESCE(c.total_7d, 0))::int AS total_7d,
                (COALESCE(b.up_7d, 0) + COALESCE(c.up_7d, 0))::int AS up_7d,
                (COALESCE(b.total_30d, 0) + COALESCE(c.total_30d, 0))::int AS total_30d,
                (COALESCE(b.up_30d, 0) + COALESCE(c.up_30d, 0))::int AS up_30d,
                COALESCE(ROUND(
                    (COALESCE(b.rsum, 0) + COALESCE(c.rsum, 0))::numeric
                    / NULLIF(COALESCE(b.rcnt, 0) + COALESCE(c.rcnt, 0), 0)
                )::int, 0) AS avg_response_ms,
                COALESCE(hs.storage_used_gb, 0) AS storage_used_gb,
                COALESCE(hs.storage_quota_gb, 0) AS storage_quota_gb,
                COALESCE(hs.storage_used_percent, 0) AS storage_used_percent
            FROM hosting_service hs
            LEFT JOIN res_partner rp ON rp.id = hs.partner_id
            LEFT JOIN hosting_software sw ON sw.id = hs.software_id
            LEFT JOIN LATERAL (
                SELECT status, check_date FROM hosting_health_check hc
                WHERE hc.service_id = hs.id
                  AND NOT hc.excluded_from_stats
                ORDER BY hc.check_date DESC, hc.id DESC
                LIMIT 1
            ) lc ON true
            LEFT JOIN brut b ON b.service_id = hs.id
            LEFT JOIN cumul c ON c.service_id = hs.id
            WHERE hs.state = 'active' AND hs.active
              AND NOT COALESCE(hs.health_exempt, false)
            ORDER BY
                CASE COALESCE(lc.status, 'unknown')
                    WHEN 'down' THEN 0
                    WHEN 'timeout' THEN 1
                    WHEN 'degraded' THEN 2
                    WHEN 'up' THEN 3
                    ELSE 4
                END,
                hs.name
        """, params)
        return self.env.cr.dictfetchall()

    @api.model
    def _get_uptime_by_service(self):
        """Per-service uptime for 24h/7d/30d windows (rows from `_uptime_rows`)."""
        rows = self._uptime_rows()

        results = []
        sans_logiciel = self.env._("(No software)")
        for r in rows:
            t24 = r["total_24h"]
            t7 = r["total_7d"]
            t30 = r["total_30d"]
            results.append({
                "service_id": r["service_id"],
                "service_name": r["service_name"],
                "service_code": r["service_code"],
                "partner_name": r["partner_name"],
                "server_url": r["server_url"],
                "software_id": r["software_id"] or 0,
                "software_name": r["software_name"] or sans_logiciel,
                "current_status": r["current_status"],
                "last_check": (
                    fields.Datetime.to_string(r["last_check"])
                    if r["last_check"] else ""
                ),
                # 🔴 `0.0` pour une fenêtre VIDE se lit comme une panne
                # totale, exactement comme 100,0 se lisait comme une bonne
                # nouvelle. Aucun relevé, aucun chiffre : l'écran
                # affiche un tiret.
                #
                # 🔴 Et `False`, pas `None` : cette charge part aussi par
                # XML-RPC (les outils MCP, les skills), dont le sérialiseur
                # d'Odoo REFUSE `None` — « cannot marshal None unless
                # allow_none is enabled ». Le navigateur passe par JSON-RPC et
                # accepte `null` : un parcours au navigateur vert ne dit rien
                # du second transport. En Python, `0.0 is False` vaut faux,
                # donc l'identité distingue encore « aucune mesure » de
                # « zéro pour cent ».
                "uptime_24h": (
                    round((r["up_24h"] / t24) * 100, 1) if t24 else False
                ),
                "uptime_7d": (
                    round((r["up_7d"] / t7) * 100, 1) if t7 else False
                ),
                "uptime_30d": (
                    round((r["up_30d"] / t30) * 100, 1) if t30 else False
                ),
                "avg_response_ms": r["avg_response_ms"],
                "total_checks_30d": t30,
                "storage_used_gb": round(r["storage_used_gb"], 2),
                "storage_quota_gb": round(r["storage_quota_gb"], 2),
                "storage_used_percent": round(r["storage_used_percent"], 1),
            })
        return results

    @api.model
    def _group_by_software(self, services):
        """Aggregate per-service rows into per-software groups.

        Each group exposes a summary (counts, worst status, slowest avg,
        worst uptime/storage) plus a `has_issues` flag the frontend uses to
        auto-expand the group. Non-up status, sub-99.5% 24h uptime,
        storage ≥75%, or avg response above the configured threshold each
        flag the group as worthy of mention.
        """
        threshold = int(
            self.env["ir.config_parameter"].sudo()
            .get_param("hosting.response_time_threshold_ms", "5000")
        )
        status_rank = {
            "down": 0, "timeout": 1, "degraded": 2,
            "unknown": 3, "up": 4,
        }
        groups = {}
        for svc in services:
            key = svc["software_id"]
            g = groups.get(key)
            if not g:
                g = {
                    "software_id": key,
                    "software_name": svc["software_name"],
                    "service_count": 0,
                    "up_count": 0,
                    "degraded_count": 0,
                    "down_count": 0,
                    "timeout_count": 0,
                    "unknown_count": 0,
                    "worst_status": "up",
                    # 🔴 `False`, pas 100.0 : un groupe dont AUCUN service
                    # n'a de relevé gardait 100 % et sortait en vert. Le défaut
                    # d'origine, un étage plus haut, dans l'écran qu'on corrige.
                    # (`False` et non `None` : XML-RPC refuse `None`.)
                    "min_uptime_24h": False,
                    "max_avg_response_ms": 0,
                    "max_storage_pct": 0.0,
                    "has_issues": False,
                    "services": [],
                }
                groups[key] = g
            g["service_count"] += 1
            g["services"].append(svc)
            status = svc["current_status"]
            g[f"{status}_count" if status in ("up", "degraded", "down", "timeout", "unknown") else "unknown_count"] += 1
            if status_rank.get(status, 5) < status_rank.get(g["worst_status"], 5):
                g["worst_status"] = status
            if svc["uptime_24h"] is not False and (
                    g["min_uptime_24h"] is False
                    or svc["uptime_24h"] < g["min_uptime_24h"]):
                g["min_uptime_24h"] = svc["uptime_24h"]
            if svc["avg_response_ms"] > g["max_avg_response_ms"]:
                g["max_avg_response_ms"] = svc["avg_response_ms"]
            if svc["storage_used_percent"] > g["max_storage_pct"]:
                g["max_storage_pct"] = svc["storage_used_percent"]

        for g in groups.values():
            g["has_issues"] = (
                g["worst_status"] != "up"
                or (g["min_uptime_24h"] is not False
                    and g["min_uptime_24h"] < 99.5)
                or g["max_storage_pct"] >= 75.0
                or g["max_avg_response_ms"] > threshold
            )
            g["min_uptime_24h"] = (
                round(g["min_uptime_24h"], 1)
                if g["min_uptime_24h"] is not False else False)
            g["max_storage_pct"] = round(g["max_storage_pct"], 1)

        # Sort: issues first (by worst status), then by software name
        return sorted(
            groups.values(),
            key=lambda g: (
                0 if g["has_issues"] else 1,
                status_rank.get(g["worst_status"], 5),
                g["software_name"].lower(),
            ),
        )

    @api.model
    def _get_alerts(self):
        """Updates available, storage alerts, health issues."""
        Service = self.env["hosting.service"]
        active_domain = [("state", "=", "active")]
        return {
            "updates_available": Service.search_count(
                active_domain + [("update_available", "=", True)]
            ),
            "storage_alerts": Service.search_count(
                active_domain + [("storage_alert", "=", True)]
            ),
            "health_issues": Service.search_count(
                active_domain
                + [("health_coverage", "=", "probed"),
                   ("last_health_status", "in",
                    ["down", "timeout", "degraded"])]
            ),
            "unmonitored": Service.search_count(
                active_domain + [("health_coverage", "=", "no_data")]
            ),
        }

    @api.model
    def _get_expiring(self):
        """Services expiring in 30/60/90 days."""
        today = fields.Date.today()
        Service = self.env["hosting.service"]
        base = [("state", "=", "active"), ("date_expiration", ">", today)]
        return {
            "expiring_30": Service.search_count(
                base + [("date_expiration", "<=", today + timedelta(days=30))]
            ),
            "expiring_60": Service.search_count(
                base + [("date_expiration", "<=", today + timedelta(days=60))]
            ),
            "expiring_90": Service.search_count(
                base + [("date_expiration", "<=", today + timedelta(days=90))]
            ),
        }

    @api.model
    def _get_maintenance(self):
        """Overdue, due this week, due this month."""
        today = fields.Date.today()
        MaintenanceSchedule = self.env["hosting.maintenance.schedule"]

        return {
            "overdue": MaintenanceSchedule.search_count([
                ("active", "=", True),
                ("next_due", "<", today),
                *MaintenanceSchedule._target_active_domain(),
            ]),
            "due_week": MaintenanceSchedule.search_count([
                ("active", "=", True),
                ("next_due", ">=", today),
                ("next_due", "<=", today + timedelta(days=7)),
                *MaintenanceSchedule._target_active_domain(),
            ]),
            "due_month": MaintenanceSchedule.search_count([
                ("active", "=", True),
                ("next_due", ">=", today),
                ("next_due", "<=", today + timedelta(days=30)),
                *MaintenanceSchedule._target_active_domain(),
            ]),
        }

    @api.model
    def _get_backups(self):
        """Backup run statistics (legacy keys + Restic extension)."""
        BackupRun = self.env["hosting.backup.run"]
        last_run = BackupRun.search([], order="run_date desc", limit=1)

        today = fields.Date.today()
        first_of_month = today.replace(day=1)
        runs_this_month = BackupRun.search_count([
            ("run_date", ">=", first_of_month),
        ])

        # Backward-compat keys for the existing JS dashboard
        if last_run:
            base = {
                "last_run_date": fields.Datetime.to_string(last_run.run_date),
                "last_run_state": last_run.state,
                "success_count": last_run.success_count,
                "failed_count": last_run.failed_count,
                "runs_this_month": runs_this_month,
            }
        else:
            base = {
                "last_run_date": False,
                "last_run_state": False,
                "success_count": 0,
                "failed_count": 0,
                "runs_this_month": runs_this_month,
            }

        # Restic extension
        Repo = self.env["hosting.backup.repository"]
        Snapshot = self.env["hosting.backup.snapshot"]
        BucketSnap = self.env["hosting.backup.bucket.snapshot"]

        active_repos = Repo.search([("active", "=", True)])
        stale_repos = active_repos.filtered(lambda r: r.is_stale)
        total_size = sum(active_repos.mapped("size_bytes"))
        last_restic = BackupRun.search(
            [("report_type", "=", "restic")], order="run_date desc", limit=1
        )
        snapshots_24h = Snapshot.search_count([
            (
                "snapshot_date",
                ">=",
                fields.Datetime.subtract(fields.Datetime.now(), hours=24),
            )
        ])
        latest_bucket = BucketSnap.search([], order="collected_at desc", limit=1)

        base.update({
            "restic_repo_count": len(active_repos),
            "restic_stale_count": len(stale_repos),
            "restic_total_size_human": _human_bytes(total_size),
            "restic_last_run_state": last_restic.state if last_restic else False,
            "restic_last_run_date": (
                fields.Datetime.to_string(last_restic.run_date)
                if last_restic
                else False
            ),
            "restic_snapshots_24h": snapshots_24h,
            "bucket_total_human": (
                _human_bytes(latest_bucket.total_bytes) if latest_bucket else "0 B"
            ),
            "bucket_collected_at": (
                fields.Datetime.to_string(latest_bucket.collected_at)
                if latest_bucket
                else False
            ),
        })
        base.update(self._get_backup_coverage())
        return base

    @api.model
    def _get_backup_coverage(self):
        """How many active services are actually covered, and by what.

        The Restic tile counts repositories, which says nothing about the
        services that have none. This counts services.
        """
        Service = self.env["hosting.service"]
        Repo = self.env["hosting.backup.repository"]
        services = Service.search([("state", "in", Service._BACKUP_LIVE_STATES)])
        buckets = {"ok": 0, "stale": 0, "missing": 0, "exempt": 0, "undecided": 0}
        for svc in services:
            status = svc.backup_status
            if status in buckets:
                buckets[status] += 1
        # Le dénominateur est ce qu'on ATTEND de notre chaîne, pas le parc entier :
        # « 0 / 80 » le premier jour se lirait comme un parc non sauvegardé alors
        # que personne n'a encore tranché pour aucun service.
        return {
            "coverage_total": len(services),
            "coverage_expected": buckets["ok"] + buckets["stale"] + buckets["missing"],
            "coverage_ok": buckets["ok"],
            "coverage_stale": buckets["stale"],
            "coverage_missing": buckets["missing"],
            "coverage_exempt": buckets["exempt"],
            "coverage_undecided": buckets["undecided"],
            "coverage_discovered_repos": Repo.search_count([
                ("discovered", "=", True),
            ]),
        }

    @api.model
    def _get_services(self):
        """Active/suspended/expired counts."""
        Service = self.env["hosting.service"]
        return {
            "active": Service.search_count([("state", "=", "active")]),
            "suspended": Service.search_count([("state", "=", "suspended")]),
            "expired": Service.search_count([("state", "=", "expired")]),
        }

    @api.model
    def _get_domains(self):
        """Domain counts for dashboard."""
        Domain = self.env["hosting.domain"]
        today = fields.Date.today()
        return {
            "total": Domain.search_count([("state", "!=", "transferred")]),
            "expiring_30": Domain.search_count([
                ("state", "in", ("active", "expiring_soon")),
                ("date_expiration", "<=", today + timedelta(days=30)),
                ("date_expiration", ">=", today),
            ]),
            "ssl_expiring": Domain.search_count([
                ("ssl_type", "!=", "none"),
                ("ssl_expiry_date", "<=", today + timedelta(days=30)),
                ("ssl_expiry_date", ">=", today),
            ]),
            "no_auto_renew": Domain.search_count([
                ("state", "in", ("active", "expiring_soon")),
                ("auto_renew", "=", False),
            ]),
        }

    @api.model
    def _get_security(self):
        """Audit log and security event counts for dashboard."""
        AuditLog = self.env["hosting.audit.log"]
        SecurityEvent = self.env["hosting.security.event"]
        now = fields.Datetime.now()
        day_ago = now - timedelta(hours=24)
        week_ago = now - timedelta(days=7)

        return {
            "audit_24h": AuditLog.sudo().search_count([
                ("event_date", ">=", day_ago),
            ]),
            "audit_7d": AuditLog.sudo().search_count([
                ("event_date", ">=", week_ago),
            ]),
            "critical_7d": AuditLog.sudo().search_count([
                ("event_date", ">=", week_ago),
                ("severity", "=", "critical"),
            ]),
            "incidents_open": SecurityEvent.search_count([
                ("state", "not in", ("resolved", "false_positive")),
            ]),
        }

    # Domain navigation actions
    @api.model
    def action_view_domains(self):
        return {
            "type": "ir.actions.act_window",
            "name": self.env._("Domains"),
            "res_model": "hosting.domain",
            "views": [[False, "list"], [False, "form"]],
            "domain": [("state", "!=", "transferred")],
        }

    @api.model
    def action_view_domains_expiring(self):
        today = fields.Date.today()
        return {
            "type": "ir.actions.act_window",
            "name": self.env._("Expiring domains (30d)"),
            "res_model": "hosting.domain",
            "views": [[False, "list"], [False, "form"]],
            "domain": [
                ("state", "in", ("active", "expiring_soon")),
                ("date_expiration", "<=", str(today + timedelta(days=30))),
                ("date_expiration", ">=", str(today)),
            ],
        }

    @api.model
    def action_view_ssl_expiring(self):
        today = fields.Date.today()
        return {
            "type": "ir.actions.act_window",
            "name": self.env._("Expiring SSL (30d)"),
            "res_model": "hosting.domain",
            "views": [[False, "list"], [False, "form"]],
            "domain": [
                ("ssl_type", "!=", "none"),
                ("ssl_expiry_date", "<=", str(today + timedelta(days=30))),
                ("ssl_expiry_date", ">=", str(today)),
            ],
        }

    @api.model
    def action_view_domains_no_auto_renew(self):
        return {
            "type": "ir.actions.act_window",
            "name": self.env._("Domains without auto-renewal"),
            "res_model": "hosting.domain",
            "views": [[False, "list"], [False, "form"]],
            "domain": [
                ("state", "in", ("active", "expiring_soon")),
                ("auto_renew", "=", False),
            ],
        }

    # Security / Audit navigation actions
    @api.model
    def action_view_audit_log(self):
        return {
            "type": "ir.actions.act_window",
            "name": self.env._("Audit log"),
            "res_model": "hosting.audit.log",
            "views": [[False, "list"], [False, "form"]],
        }

    @api.model
    def action_view_audit_log_24h(self):
        return {
            "type": "ir.actions.act_window",
            "name": self.env._("Audit (24h)"),
            "res_model": "hosting.audit.log",
            "views": [[False, "list"], [False, "form"]],
            "context": {"search_default_filter_today": 1},
        }

    @api.model
    def action_view_audit_log_7d(self):
        return {
            "type": "ir.actions.act_window",
            "name": self.env._("Audit (7 days)"),
            "res_model": "hosting.audit.log",
            "views": [[False, "list"], [False, "form"]],
            "context": {"search_default_filter_week": 1},
        }

    @api.model
    def action_view_audit_critical_7d(self):
        return {
            "type": "ir.actions.act_window",
            "name": self.env._("Critical (7 days)"),
            "res_model": "hosting.audit.log",
            "views": [[False, "list"], [False, "form"]],
            "context": {
                "search_default_filter_week": 1,
                "search_default_filter_critical": 1,
            },
        }

    @api.model
    def action_view_security_events_open(self):
        return {
            "type": "ir.actions.act_window",
            "name": self.env._("Open incidents"),
            "res_model": "hosting.security.event",
            "views": [[False, "list"], [False, "form"]],
            "context": {"search_default_filter_active": 1},
        }
