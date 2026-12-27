# -*- coding: utf-8 -*-
"""Ce qui va mal dans le parc, réduit à ce qu'une bannière de téléphone porte.

La collecte vit ici plutôt que dans le contrôleur, pour deux raisons. D'abord
les droits : lue par ``self.env``, elle passe par les ACL et les règles
d'enregistrement de l'appelant, donc la bannière ne peut pas divulguer le parc
d'une autre société — un ``sudo()`` dans un contrôleur aurait l'air aussi juste
et ne le serait pas. Ensuite l'épreuve : une méthode de modèle s'exécute dans la
suite de tests, alors qu'une route demanderait un jeton d'appareil, donc un
autre module installé, pour être seulement appelée.
"""

from datetime import timedelta

from odoo import _, api, fields, models

# Au-delà, la bannière ne se lit plus : elle compte. Le total, lui, reste juste.
MAX_ALERTS = 25

# Le seuil des sauvegardes Restic n'est plus une constante : il se lit dans
# ``hosting.backup_stale_hours``, le même paramètre que ``is_stale`` et la
# couverture de ``hosting_management`` (``_backup_stale_hours``). Le 27 h codé
# ici a allumé 49 dépôts en orange le 2026-11-11 alors que les sauvegardes de
# la nuit avaient réussi : le relevé de 6 h 30 n'avait pas encore poussé les
# dates. Le seuil est passé à 36 h le 2026-11-12.

# Une VRAIE lenteur (le service répond « up », mais au-delà de
# ``hosting.response_time_threshold_ms``) ne monte au téléphone, en orange,
# qu'après autant de relevés lents de suite (arbitré le 2026-10-12). Mesuré
# sur un parc réel du 8 au 12 octobre 2026 : 37 relevés lents,
# tous isolés.
SLOW_STREAK = 5

# ⚠️ ``degraded`` n'est PAS une lenteur : c'est une réponse HTTP ≥ 400 hors des
# codes acceptés (``_do_health_check`` de ``hosting_management``). Les 179
# relevés ``degraded`` de la même mesure étaient 154 erreurs 502 et 24 erreurs
# 503, en moins de 1,7 s. Une erreur, une coupure ou un délai dépassé restent
# des pannes (rouge), mais seulement après ``hosting.health_alert_min_consecutive``
# relevés de suite (2 par défaut) : la règle même de ntfy et du courriel. 95 des
# 131 épisodes de la mesure tenaient en un seul relevé.
DEFAULT_MIN_CONSECUTIVE = 2


class HostingService(models.Model):
    _inherit = "hosting.service"

    @api.model
    def _mobile_alert_ms(self, value):
        return int(fields.Datetime.to_datetime(value).timestamp() * 1000) if value else 0

    @api.model
    def _mobile_label(self, service):
        client = service.partner_id.name or ""
        return "%s — %s" % (service.name, client) if client else service.name

    @api.model
    def _mobile_recent_checks(self, services, limit):
        """Les ``limit`` derniers relevés de chaque service, du plus récent au
        plus ancien : ``{service_id: [(status, response_time_ms, check_date,
        http_status_code)]}``.

        Une seule requête pour tout le parc (LATERAL, même forme que
        ``_compute_health_status``) plutôt qu'une recherche par service. Les
        services viennent d'une recherche faite sous les règles de l'appelant ;
        l'ACL de lecture des relevés est vérifiée avant le SQL, qui ne lit que
        ces services-là.
        """
        if not services:
            return {}
        self.env["ir.model.access"].check("hosting.health.check", "read")
        self.env["hosting.health.check"].flush_model(
            ["service_id", "status", "response_time_ms", "check_date", "http_status_code"])
        self.env.cr.execute(
            """
            SELECT s.id, hc.status, hc.response_time_ms, hc.check_date,
                   hc.http_status_code
            FROM (SELECT unnest(%s::integer[]) AS id) s
            CROSS JOIN LATERAL (
                SELECT status, response_time_ms, check_date, http_status_code
                FROM hosting_health_check
                WHERE service_id = s.id
                ORDER BY check_date DESC, id DESC
                LIMIT %s
            ) hc
            """,
            (list(services.ids), limit),
        )
        recent = {}
        for service_id, status, response_ms, check_date, code in self.env.cr.fetchall():
            recent.setdefault(service_id, []).append((status, response_ms, check_date, code))
        return recent

    @api.model
    def _mobile_min_consecutive(self):
        value = self.env["ir.config_parameter"].sudo().get_param(
            "hosting.health_alert_min_consecutive", str(DEFAULT_MIN_CONSECUTIVE))
        try:
            return max(int(value), 1)
        except (TypeError, ValueError):
            return DEFAULT_MIN_CONSECUTIVE

    @api.model
    def _mobile_health_silenced(self, services, in_window=None):
        """Les services dont les alertes de SANTÉ sont tues, comme pour ntfy et
        le courriel (arbitré le 2026-10-12) : tous pendant
        la fenêtre de maintenance (``_is_in_maintenance_window``), et ceux sous
        silence de pose (``health_silence_until``, posé par l'outil de déploiement
        pendant nos déploiements). Ne touche que ``down`` et ``slow`` : un
        disque plein ou une sauvegarde en retard ne se taisent pas.

        ``in_window`` : la fenêtre déjà lue par ``mobile_alerts``, une fois pour
        toute la requête (``_is_in_maintenance_window`` journalise à chaque
        appel). ``None`` la relit, pour un appel isolé.
        """
        if in_window is None:
            in_window = self._is_in_maintenance_window()
        if in_window:
            return services
        now = fields.Datetime.now()
        return services.filtered(
            lambda s: s.health_silence_until and s.health_silence_until > now)

    @api.model
    def _mobile_alerts_down(self, in_window=None):
        """Les pannes : erreur HTTP (``degraded``), coupure ou délai dépassé,
        seulement quand les ``min_consecutive`` derniers relevés sont tous hors
        « up ». Un relevé isolé (un 502 le temps qu'un conteneur redémarre) ne
        monte pas au téléphone, comme il ne part ni sur ntfy ni par courriel.
        """
        statuses = dict(self._fields["last_health_status"]._description_selection(self.env))
        # 🔴 Juger sur l'ÉTAT, plus sur `is_service_up` : désormais ce
        # booléen est faux aussi pour un service que rien ne mesure et pour un
        # service dont l'agent de conteneurs ne dit plus rien.
        services = self.search(
            [("state", "=", "active"),
             ("health_coverage", "=", "probed"),
             ("last_health_status", "in", ["down", "timeout", "degraded"])],
            order="write_date desc",
        )
        services -= self._mobile_health_silenced(services, in_window)
        need = self._mobile_min_consecutive()
        recent = self._mobile_recent_checks(services, need)
        alerts = []
        for service in services:
            checks = recent.get(service.id, [])
            # ⚠️ Deux pièges dans la même ligne, et ils tirent en sens
            # inverse. `all(c != "up")` laissait passer une série de relevés
            # « on ne sait pas » (agent muet) : dix-sept alertes au téléphone
            # pour UNE panne de l'agent. Mais EXIGER que tous soient des
            # défauts fait taire le téléphone pendant que le courriel alerte,
            # parce que `_sante_enregistrer` EXCLUT les `unknown` de sa fenêtre
            # au lieu de s'y arrêter. On exclut donc, comme lui, puis on
            # redemande la série de défauts : les deux règles coïncident.
            mesures = [c for c in checks if c[0] != "unknown"]
            if len(mesures) < need or not all(c[0] != "up" for c in mesures):
                continue
            # ``degraded`` s'affiche « Erreur HTTP 502 », pas « Dégradé » : c'est
            # ce libellé qui l'avait fait lire comme une lenteur (relecture
            # adverse, tours 1 et 2).
            if service.last_health_status == "degraded":
                code = checks[0][3]
                detail = (_("Erreur HTTP %s") % code) if code else _("Erreur HTTP")
            else:
                detail = statuses.get(service.last_health_status, _("Hors ligne"))
            alerts.append({
                "kind": "down",
                "id": service.id,
                "service": self._mobile_label(service),
                "detail": detail,
                "since_ms": self._mobile_alert_ms(service.last_health_check),
            })
        return alerts

    @api.model
    def _mobile_alerts_slow(self, in_window=None):
        """Les vraies lenteurs qui durent : un avertissement, jamais du rouge.

        Les ``SLOW_STREAK`` derniers relevés sont tous « up » ET plus lents que
        ``hosting.response_time_threshold_ms`` — la règle de ``services_slow``
        dans le courriel de santé, tenue dans la durée. ``since_ms`` est le plus
        ancien des ``SLOW_STREAK`` relevés lus : le début de cette fenêtre, pas
        celui d'une lenteur plus longue (l'app ne le lit pas aujourd'hui).
        """
        threshold = int(self.env["ir.config_parameter"].sudo().get_param(
            "hosting.response_time_threshold_ms", "5000") or 5000)
        # ⚠️ Les sondes par dépôt ne mesurent AUCUNE latence : elles sont
        # déjà hors du courriel « lent » par `_est_lent`, mais la garde doit
        # vivre aux DEUX endroits. Une seule garde, c'est une garde qu'un
        # correctif futur peut retirer sans que rien ne le dise.
        services = self.search(
            [("state", "=", "active"), ("is_service_up", "=", True),
             ("health_kind", "not in", ["docker", "container_agent"]),
             ("last_health_check", "!=", False)],
            order="write_date desc",
        )
        services -= self._mobile_health_silenced(services, in_window)
        recent = self._mobile_recent_checks(services, SLOW_STREAK)
        alerts = []
        for service in services:
            checks = recent.get(service.id, [])
            if len(checks) < SLOW_STREAK or not all(
                    c[0] == "up" and (c[1] or 0) > threshold for c in checks):
                continue
            alerts.append({
                "kind": "slow",
                "id": service.id,
                "service": self._mobile_label(service),
                "detail": _("Lent : plus de %d s par réponse") % (threshold // 1000),
                "since_ms": self._mobile_alert_ms(checks[-1][2]),
            })
        return alerts

    @api.model
    def _mobile_alerts_storage(self):
        return [{
            "kind": "storage",
            "id": service.id,
            "service": self._mobile_label(service),
            "detail": _("Disque à %.0f %%") % (service.storage_used_percent or 0.0),
            "since_ms": self._mobile_alert_ms(service.storage_last_check),
        } for service in self.search(
            [("state", "=", "active"), ("storage_alert", "=", True)],
            order="storage_used_percent desc",
        )]

    @api.model
    def _mobile_alerts_backup(self):
        """Dépôts Restic sans snapshot récent.

        ⚠️ La péremption est recalculée à partir de ``latest_snapshot_date``, et
        NON lue dans ``hosting.backup.repository.is_stale``. Ce champ est un
        calcul stocké qui ne dépend que de la date du dernier snapshot : un
        dépôt qui devient périmé parce que le TEMPS passe ne le voit jamais
        bouger. Le lire ferait une bannière qui reste éteinte au seul moment où
        elle sert.
        """
        hours = self._backup_stale_hours()
        threshold = fields.Datetime.now() - timedelta(hours=hours)
        return [{
            "kind": "backup",
            "id": repo.id,
            "service": repo.name,
            "detail": _("Aucune sauvegarde depuis plus de %d h") % hours,
            "since_ms": self._mobile_alert_ms(repo.latest_snapshot_date),
        } for repo in self.env["hosting.backup.repository"].search(
            [("latest_snapshot_date", "!=", False),
             ("latest_snapshot_date", "<", threshold)],
            order="latest_snapshot_date asc",
        )]

    @api.model
    def _mobile_alerts_maintenance(self):
        # Le filtre de cible vient du modèle : une maintenance
        # qui vise une machine n'a pas de service, et l'ancien filtre
        # ("service_id.state", "=", "active") la taisait sur le téléphone.
        today = fields.Date.today()
        Sched = self.env["hosting.maintenance.schedule"]
        return [{
            "kind": "maintenance",
            "id": schedule.id,
            "service": (self._mobile_label(schedule.service_id)
                        if schedule.service_id else schedule._target_display()[0]),
            "detail": _("Entretien dû le %s") % schedule.next_due,
            "since_ms": 0,
        } for schedule in Sched.search(
            [("active", "=", True), ("next_due", "<", today),
             *Sched._target_active_domain()],
            order="next_due asc",
        )]

    @api.model
    def _mobile_alerts_summary(self, alerts):
        """Une seule ligne — c'est tout ce qu'une bannière peut porter."""
        counts = {}
        for alert in alerts:
            counts[alert["kind"]] = counts.get(alert["kind"], 0) + 1
        parts = []
        for kind, singular, plural in (
            ("down", _("service hors ligne"), _("services hors ligne")),
            ("slow", _("service lent"), _("services lents")),
            ("storage", _("disque plein"), _("disques pleins")),
            ("backup", _("sauvegarde en retard"), _("sauvegardes en retard")),
            ("maintenance", _("entretien en retard"), _("entretiens en retard")),
        ):
            n = counts.get(kind, 0)
            if n:
                parts.append("%d %s" % (n, singular if n == 1 else plural))
        return ", ".join(parts)

    @api.model
    def mobile_alerts(self, kinds=None):
        """Le parc qui ne va pas, du plus grave au moins grave.

        Un service à terre rend ``severity`` ``down`` — c'est le rouge. Une
        vraie lenteur qui dure, un disque plein, une sauvegarde en retard ou un
        entretien dépassé rendent ``warning`` : ce sont des choses à surveiller
        ou à faire, pas des pannes, et les peindre en rouge finirait par rendre
        le rouge illisible.

        ``kinds`` restreint la collecte ; ``None`` veut dire « tout ». Une app
        d'avant ``slow`` (3.22.0 et moins) qui nomme ses genres ne le demande
        pas et ne le reçoit donc pas ; ses pannes, elles, restent dans
        ``down``. Le tri se fait ICI plutôt que dans
        l'app : le résumé (« 2 services hors ligne, 1 disque plein ») est une
        phrase accordée en français, et la filtrer côté client obligerait à
        réécrire cet accord dans une seconde langue de programmation — deux
        endroits à corriger le jour où la formulation change.

        ⚠️ Une panne (``degraded`` = erreur HTTP, ``down``, ``timeout``) ne sort
        qu'après ``hosting.health_alert_min_consecutive`` relevés de suite, et
        une vraie lenteur (``slow``) qu'après ``SLOW_STREAK`` relevés lents de
        suite. Voir les constantes en tête du fichier.
        """
        wanted = set(kinds) if kinds else None

        def keep(kind):
            return wanted is None or kind in wanted

        # La fenêtre de maintenance, lue UNE fois par requête et seulement si
        # un genre de santé est demandé (relecture adverse, tour 3).
        in_window = (self._is_in_maintenance_window()
                     if keep("down") or keep("slow") else False)
        alerts = []
        if keep("down"):
            alerts += self._mobile_alerts_down(in_window)
        if keep("slow"):
            alerts += self._mobile_alerts_slow(in_window)
        if keep("storage"):
            alerts += self._mobile_alerts_storage()
        if keep("backup"):
            alerts += self._mobile_alerts_backup()
        if keep("maintenance"):
            alerts += self._mobile_alerts_maintenance()
        severity = "none"
        if any(a["kind"] == "down" for a in alerts):
            severity = "down"
        elif alerts:
            severity = "warning"
        return {
            "ok": True,
            "enabled": True,
            "severity": severity,
            # Tronquée pour la charge utile, jamais pour le compte : `count`
            # reste le vrai total, sinon « 3 alertes » sur une liste coupée
            # ferait croire que le reste est réglé.
            "count": len(alerts),
            "summary": self._mobile_alerts_summary(alerts),
            "alerts": alerts[:MAX_ALERTS],
        }
