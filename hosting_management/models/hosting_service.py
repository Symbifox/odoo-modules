# License AGPL-3.0 or later (https://www.gnu.org/licenses/agpl).

import ipaddress
import logging
import re
import threading
import time
from datetime import timedelta
from urllib.parse import urlparse

from markupsafe import Markup, escape as _esc

from odoo import api, fields, models
from odoo.exceptions import ValidationError
from odoo.service.model import PG_CONCURRENCY_EXCEPTIONS_TO_RETRY

from .assignee import assignee_vivant

_logger = logging.getLogger(__name__)

# Les sondes qui ne font aucune requête : elles relisent des champs déposés par
# l'agent de l'hôte. Deux conséquences, et les deux se paient si on les oublie :
# elles ne mesurent AUCUNE latence (un chiffre mis dans `response_time_ms` y
# serait du bruit traité comme une lenteur), et une reprise rapprochée ne peut
# rien confirmer puisqu'elle relit les mêmes octets.
SONDES_PAR_DEPOT = ("docker", "container_agent")

# Combien de contrôles relire, au plus, pour compter les relevés d'une série non
# verte d'une sonde par dépôt : la fenêtre est d'une heure et le cron bat à la
# minute, donc soixante suffisent ; le double laisse du jeu.
SERIE_DEPOT_MAX = 120

# Les sondes qu'une reprise rapprochee ne peut pas confirmer. Les sondes par
# depot y sont parce qu'elles relisent les memes octets. `oci_image` y est
# pour deux raisons mesurees : a l'echelle d'un age en jours, dix secondes ne
# changent rien, et sa cadence d'une heure fait que neuf passes sur dix
# relisent sa mesure en cache — 400 s de sommeil par heure dans un cron qui
# bat a la minute. Elle reprend elle-meme,
# et seulement les lectures qui ont echoue.
# ⚠️ Tuple SEPARE de SONDES_PAR_DEPOT, qui sert aussi a `_est_lent` : celle-ci
# mesure bien une latence, et sa lenteur merite d'etre dite.
SONDES_SANS_REPRISE = SONDES_PAR_DEPOT + ("oci_image",)

# Intervalle minimal entre deux VRAIES mesures de la sonde du réveil softphone.
# Le cron de santé bat à la minute ; cette sonde-là n'a pas besoin de ce rythme
# et sortirait 1 440 fois par jour vers l'extérieur. Voir _do_softphone_wake_check.
CADENCE_REVEIL_S = 15 * 60
# Le contrôle des avis de rendez-vous sort vers Nextcloud et juge une question
# qui se pose à la journée : la mesurer 1 440 fois par jour ne la précise pas.
CADENCE_AVIS_S = 24 * 60 * 60
# La sonde des images publiees sort vers un registre public et juge une
# question qui se compte en JOURS : une chaine gelee peut le rester des
# semaines. Une mesure a l'heure la voit avec neuf jours d'avance sur le
# plafond, et laisse le registre tranquille. Voir _do_oci_image_check.
CADENCE_IMAGE_S = 60 * 60
# Au-dela de ce silence du registre, « on ne sait pas » devient un constat.
# Six fois la cadence : passe ce delai, ce n'est plus un hoquet. Sans ce
# second plafond, un registre muet se lisait `unknown` — qui n'alerte pas et
# ne compte pas dans la disponibilite — jusqu'a ce que l'age de CONSTRUCTION
# franchisse le sien, soit pres de huit jours de silence.
AGE_MAX_LECTURE_H = 6
# Tentatives d'écriture d'une mesure heurtée par une écriture concurrente sur la
# fiche du service. Voir _sante_enregistrer_avec_reprise.
SANTE_TENTATIVES = 3

# Priorités ntfy, de la plus discrète à la plus forte (« urgent » = max, le seul
# niveau qui traverse le mode Ne pas déranger).
NTFY_PRIORITES = ("min", "low", "default", "high", "urgent")
NTFY_RANG = {p: i for i, p in enumerate(NTFY_PRIORITES)}
# L'ALERTE et le RÉTABLI des services portent la même séquence
# ntfy. Chaque avis remplace le précédent au téléphone (sans quoi chaque paire
# panne-rétabli restait affichée) ; il dit donc TOUT l'état courant :
# le lot de l'événement, puis les services encore hors ligne hors du lot.
# Suffixée du nom de la base : une réplique de test ou une démo qui publierait sur le
# même sujet ne remplace pas l'avis de la production.
NTFY_SEQUENCE_SANTE = "hebergement-etat-services"
NTFY_ENCORE_MAX = 15

try:
    import pytz
except ImportError:
    pytz = None


class HostingService(models.Model):
    _name = "hosting.service"
    _description = "Hosting service"
    _order = "code"
    _inherit = ["mail.thread", "mail.activity.mixin"]

    name = fields.Char(
        string="Service name",
        required=True,
        tracking=True,
    )
    code = fields.Char(
        string="Reference",
        readonly=True,
        copy=False,
        default="New",
    )
    partner_id = fields.Many2one(
        comodel_name="res.partner",
        string="Client",
        required=True,
        tracking=True,
        domain="[('is_company', '=', True)]",
    )
    user_id = fields.Many2one(
        comodel_name="res.users",
        string="Assignee",
        # 🔴 Pas `self.env.user` : la route de provisionnement tourne en
        # `request.env(user=1)` et crée le service SANS `user_id`
        # (controllers/provisioning_api.py), donc ce défaut posait l'uid 1 — archivé
        # dans toute base Odoo — comme responsable. C'est la cause des 4 services à
        # l'uid 1 du ménage du 2026-11-13, dont 3 portent une pièce
        # `provisioning-*.log`. ⚠️ Et depuis que le repli des avis choisit un compte
        # vivant, plus aucun constat ne signale la recontamination : seul le
        # générateur fermé tarit le chemin.
        default=lambda self: assignee_vivant(self.env),
        tracking=True,
    )
    software_id = fields.Many2one(
        comodel_name="hosting.software",
        string="Software",
        required=True,
        tracking=True,
    )
    software_versionless = fields.Boolean(
        related="software_id.versionless",
    )
    installed_version_id = fields.Many2one(
        comodel_name="hosting.software.version",
        string="Installed version",
        domain="[('software_id', '=', software_id)]",
        tracking=True,
    )
    target_version_id = fields.Many2one(
        comodel_name="hosting.software.version",
        string="Target version",
        domain="[('software_id', '=', software_id)]",
        help="Version to update to",
    )
    version_policy = fields.Selection(
        selection=[
            ("latest", "Always latest"),
            ("lts", "LTS only"),
            ("manual", "Manual updates"),
            ("frozen", "Frozen (no updates)"),
        ],
        string="Version policy",
        default="manual",
        required=True,
        tracking=True,
    )
    version_notes = fields.Text(
        string="Release notes",
        help="Reason for the frozen version, or special instructions",
    )
    update_available = fields.Boolean(
        string="Update available",
        compute="_compute_update_available",
        store=True,
    )

    # Environnement
    environment = fields.Selection(
        selection=[
            ("production", "Production"),
            ("staging", "Staging"),
            ("development", "Development"),
            ("testing", "Test"),
        ],
        string="Environment",
        default="production",
        required=True,
        tracking=True,
    )
    # Ce que la panne de CE service vaut en poussée ntfy. Le courriel d'alerte,
    # lui, part toujours. Avant, toute panne partait en « urgent » : le banc de
    # préproduction et un relais IMAP IDLE, qui ne fait que hâter une ingestion
    # qui tourne de toute façon
    # aux cinq minutes, sonnaient comme une prod client tombée.
    health_ntfy_priority = fields.Selection(
        selection=[
            ("auto", "By environment"),
            ("urgent", "Urgent push"),
            ("high", "High push"),
            ("default", "Normal push"),
            ("low", "Silent push"),
            ("none", "No push (email only)"),
        ],
        string="Outage push (ntfy)",
        default="auto",
        required=True,
        tracking=True,
        help="Priority of the ntfy push when this service goes down. The alert "
             "email is always sent. \"By environment\": urgent in production, "
             "silent for staging, development and test. Below urgent, a "
             "failed night repair does not wake anyone either.",
    )
    linked_production_id = fields.Many2one(
        comodel_name="hosting.service",
        string="Linked production",
        domain="[('environment', '=', 'production'), ('software_id', '=', software_id), ('partner_id', '=', partner_id)]",
        help="Link staging or development to the production service",
    )

    # Connexion
    server_url = fields.Char(
        string="Service URL",
        tracking=True,
    )
    accepted_http_code_ids = fields.Many2many(
        comodel_name="hosting.accepted.http.code",
        string="Accepted HTTP codes",
        help="HTTP codes (e.g. 404) treated as 'up' for this service.",
    )
    # 🔴 Toutes les pannes ne se voient pas dans un code HTTP.
    #
    # Le réveil par push du softphone a répondu « 200 {"ok": true, "sent": 0} »
    # pendant huit jours : une sonde qui regarde le
    # statut serait restée verte du premier au dernier jour. Un service peut
    # être PARFAITEMENT VIVANT et ne plus rien faire.
    #
    # Ce champ dit donc COMMENT éprouver, pas seulement OÙ. Tout le reste de la
    # boucle — reprises rapprochées, amortissement des battements entre cycles,
    # alerte à la transition, historique, tableau de bord — vaut pour les deux
    # natures sans une ligne de plus.
    health_kind = fields.Selection(
        selection=[
            ("http", "HTTP request"),
            ("softphone_wake", "Softphone push wake-up"),
            ("calendar_notices", "Appointment change notice"),
            ("docker", "Docker container state"),
            ("container_agent", "Container agent freshness"),
            ("oci_image", "Published image freshness"),
        ],
        string="Check type",
        default="http",
        required=True,
        help="\"HTTP request\" queries the URL and judges by the status "
             "code. \"Softphone push wake-up\" tests the wake-up chain "
             "end to end (switch, registered devices, token and ntfy "
             "server) without ringing any phone. \"Appointment change "
             "notice\" checks every day that everything due to go out to "
             "guests did go out, on both sides: the Odoo register and the "
             "copy in the remote calendar. \"Docker container state\" judges "
             "the facts the host agent reports about the container, for a "
             "service with nothing to query over HTTP. \"Container agent "
             "freshness\" is the canary of that agent: it watches the age of "
             "the readings instead of a service. \"Published image freshness\" "
             "reads what each published image says about itself in its "
             "registry, and judges the age of the OLDEST of them: it "
             "watches the artefact a publishing chain produces, not the "
             "chain.",
    )
    domain_id = fields.Many2one(
        comodel_name="hosting.domain",
        string="Domain",
        tracking=True,
    )
    domain_name = fields.Char(
        string="Domain name",
    )

    # Serveur / Docker
    server_id = fields.Many2one(
        comodel_name="hosting.server",
        string="Server",
        tracking=True,
        help="Server this service is hosted on",
    )
    docker_host = fields.Char(
        string="Docker host",
        compute="_compute_docker_host",
        store=True,
        help="Server hostname (computed from the server)",
    )
    docker_container = fields.Char(
        string="Container name",
        help="Docker container name (e.g. vaultwarden-myorg)",
    )

    # Stockage
    storage_quota_gb = fields.Float(
        string="Storage quota (GB)",
        digits=(10, 2),
    )
    storage_used_gb = fields.Float(
        string="Storage used (GB)",
        digits=(10, 2),
    )
    storage_used_percent = fields.Float(
        string="Storage used (%)",
        compute="_compute_storage_percent",
        store=True,
    )
    storage_alert = fields.Boolean(
        string="Storage alert",
        compute="_compute_storage_alert",
        store=True,
        help="True if storage usage exceeds the threshold",
    )
    storage_alert_threshold = fields.Float(
        string="Alert threshold (%)",
        default=80.0,
    )

    # Configuration de mesure de stockage
    storage_check_type = fields.Selection(
        selection=[
            ("none", "None"),
            ("nextcloud_db", "Nextcloud database (filecache)"),
            ("postgres", "PostgreSQL database"),
            ("mariadb", "MariaDB database"),
            ("container_directory", "Container directory"),
            ("docker_volume", "Docker volume"),
            ("host_directory", "Host directory"),
        ],
        string="Measurement type",
        default="none",
    )
    storage_check_path = fields.Char(
        string="Measurement path",
        help="Path of the directory to measure (container, volume or host)",
    )
    storage_check_db_name = fields.Char(
        string="Database name",
        help="Database name for the PostgreSQL/MariaDB/Nextcloud measurement",
    )
    storage_check_db_user = fields.Char(
        string="DB user",
        help="Database user for the measurement",
    )
    storage_last_check = fields.Datetime(
        string="Last measurement",
        readonly=True,
    )

    # Dates
    date_start = fields.Date(
        string="Start date",
        default=fields.Date.today,
        tracking=True,
    )
    date_expiration = fields.Date(
        string="Expiry date",
        tracking=True,
    )
    days_until_expiration = fields.Integer(
        string="Days until expiry",
        compute="_compute_days_until_expiration",
    )
    expiration_activity_created = fields.Boolean(
        string="Expiry activity created",
        default=False,
        copy=False,
        help="Flag that prevents duplicate expiry activities",
    )
    disconnect_acknowledged_date = fields.Date(
        string="Non-renewal acknowledgment date",
        readonly=True,
        copy=False,
        tracking=True,
        help="Date the service non-renewal was confirmed with the client.",
    )
    disconnect_reason = fields.Char(
        string="Non-renewal reason",
        copy=False,
        tracking=True,
        help="Short context: migration to X, client decision, end of "
             "contract, etc.",
    )

    # État
    state = fields.Selection(
        selection=[
            ("draft", "Draft"),
            ("active", "Active"),
            ("to_disconnect", "To disconnect"),
            ("expired", "Expired"),
            ("suspended", "Suspended"),
            ("cancelled", "Canceled"),
        ],
        string="State",
        default="draft",
        required=True,
        tracking=True,
    )

    # Étiquettes
    tag_ids = fields.Many2many(
        comodel_name="hosting.service.tag",
        relation="hosting_service_tag_rel",
        column1="service_id",
        column2="tag_id",
        string="Tags",
    )

    # Historique de mise à jour
    update_log_ids = fields.One2many(
        comodel_name="hosting.update.log",
        inverse_name="service_id",
        string="Update log",
    )

    # Vérification de santé
    health_check_ids = fields.One2many(
        comodel_name="hosting.health.check",
        inverse_name="service_id",
        string="Health checks",
    )
    health_daily_snapshot_ids = fields.One2many(
        comodel_name="hosting.health.daily.snapshot",
        inverse_name="service_id",
        string="Daily snapshots (>30d)",
    )

    # Planifications de maintenance
    maintenance_schedule_ids = fields.One2many(
        comodel_name="hosting.maintenance.schedule",
        inverse_name="service_id",
        string="Maintenance schedules",
    )
    maintenance_schedule_count = fields.Integer(
        string="Maintenance tasks",
        compute="_compute_maintenance_schedule_count",
    )
    maintenance_overdue_count = fields.Integer(
        string="Overdue maintenance",
        compute="_compute_maintenance_schedule_count",
    )
    last_health_status = fields.Selection(
        selection=[
            ("up", "Online"),
            ("degraded", "Degraded"),
            ("down", "Offline"),
            ("timeout", "Timed out"),
            ("unknown", "Unknown"),
            ("no_data", "No reading"),
        ],
        string="Health status",
        compute="_compute_health_status",
        store=True,
    )
    last_health_check = fields.Datetime(
        string="Last health check",
        compute="_compute_health_status",
        store=True,
    )
    is_service_up = fields.Boolean(
        string="Service online",
        compute="_compute_health_status",
        store=True,
    )
    uptime_30d = fields.Float(
        string="30d uptime (%)",
        compute="_compute_uptime_30d",
        digits=(5, 2),
        help="Only meaningful when Monitoring is \"Probed\": a service with "
             "no reading has no uptime, and this field then reads 0.",
    )
    # 🔴 Un Float ne sait pas être vide : 100,0 sans un seul relevé s'est lu
    # comme une bonne nouvelle pendant que le service de réunion d'un client
    # était à terre. L'écran lit donc cette
    # chaîne, qui sait dire « non surveillé », et le nombre reste pour les
    # calculs.
    uptime_30d_display = fields.Char(
        string="30d uptime",
        compute="_compute_uptime_30d",
    )
    health_check_count = fields.Integer(
        string="Health check count",
        compute="_compute_health_check_count",
    )
    health_alert_active = fields.Boolean(
        string="Health alert active",
        default=False,
        help="Shows that an outage alert was sent and the service is not "
             "restored yet.",
    )
    # Une pose recrée le conteneur : deux à cinq minutes de 502 attendus, qui
    # franchissaient le seuil de deux échecs et partaient en courriel et en ntfy
    #. Les contrôles
    # continuent d'être enregistrés pendant le silence : s'il expire sur une
    # panne, les échecs déjà comptés font partir l'alerte au cycle suivant.
    health_silence_until = fields.Datetime(
        string="Alerts suspended until",
        copy=False,
        help="During this period, the probe records its checks without "
             "sending outage alerts. Set by the update tool before the "
             "container stops, lifted when the service responds again.",
    )

    # ── Dépôt de l'agent de conteneurs ──────────────────────
    # 🔴 Dix-sept services actifs n'étaient sondés par RIEN : ni URL publique,
    # ni port publié, ni réseau Docker commun avec le conteneur Odoo — il n'y a
    # littéralement rien à interroger en HTTP. Et le conteneur Odoo n'a ni
    # socket Docker ni clé SSH, par décision : la machine parle, le
    # centre écoute.
    #
    # L'agent dépose donc des FAITS, jamais un verdict : c'est `_do_docker_check`
    # qui juge, au même endroit que les sondes HTTP. Deux juges finiraient par
    # dire deux choses de la même panne.
    agent_report_at = fields.Datetime(
        string="Agent reading",
        readonly=True,
        copy=False,
        help="When the host agent last reported this container.",
    )
    agent_container_running = fields.Boolean(
        string="Container running",
        readonly=True,
        copy=False,
    )
    agent_container_health = fields.Selection(
        selection=[
            ("healthy", "Healthy"),
            ("unhealthy", "Unhealthy"),
            ("starting", "Starting"),
            ("none", "No internal probe"),
        ],
        string="Docker probe",
        readonly=True,
        copy=False,
        help="What the container's own HEALTHCHECK says. \"No internal "
             "probe\" means the image declares none: the reading then only "
             "proves the container is running, nothing about what it serves.",
    )
    agent_restart_count = fields.Integer(
        string="Restart count",
        readonly=True,
        copy=False,
    )
    agent_detail = fields.Char(
        string="Agent detail",
        readonly=True,
        copy=False,
    )

    # ⚠️ Un service qu'aucune sonde ne peut éprouver ne doit pas se compter
    # parmi les angles morts : il se nomme, avec son motif. Sans ce champ, la
    # liste des services sans sonde garde un résidu qu'on finit par ignorer —
    # et un angle mort qu'on ignore vaut un angle mort invisible.
    health_exempt = fields.Boolean(
        string="Monitoring not applicable",
        default=False,
        tracking=True,
        help="This service cannot be probed as it stands (no container, no "
             "endpoint, external provider). It leaves the blind-spot count "
             "and never claims an uptime.",
    )
    health_exempt_reason = fields.Char(
        string="Why not monitored",
        tracking=True,
    )
    health_coverage = fields.Selection(
        selection=[
            ("probed", "Probed"),
            ("no_data", "No reading"),
            ("exempt", "Not applicable"),
        ],
        string="Monitoring",
        compute="_compute_health_status",
        store=True,
        help="\"No reading\" means nothing has ever measured this service: "
             "its uptime and its online flag say nothing at all.",
    )

    active = fields.Boolean(
        string="Active",
        default=True,
    )

    # ── Sauvegardes Restic ────────────────────────────────────────────────
    restic_repository_ids = fields.Many2many(
        comodel_name="hosting.backup.repository",
        relation="hosting_service_backup_repository_rel",
        column1="service_id",
        column2="repository_id",
        string="Restic repositories",
        help="Restic repositories that hold this service's backups",
    )
    restic_snapshot_count = fields.Integer(
        string="Restic snapshots",
        compute="_compute_restic_summary",
    )
    restic_last_backup = fields.Datetime(
        string="Last Restic backup",
        compute="_compute_restic_summary",
    )
    restic_is_stale = fields.Boolean(
        string="Stale Restic backup",
        compute="_compute_restic_summary",
        help="True if at least one linked repository is stale (>27 h)",
    )

    @api.depends(
        "restic_repository_ids.snapshot_count",
        "restic_repository_ids.latest_snapshot_date",
        "restic_repository_ids.is_stale",
    )
    def _compute_restic_summary(self):
        for s in self:
            repos = s.restic_repository_ids
            s.restic_snapshot_count = sum(repos.mapped("snapshot_count"))
            dates = [d for d in repos.mapped("latest_snapshot_date") if d]
            s.restic_last_backup = max(dates) if dates else False
            s.restic_is_stale = any(repos.mapped("is_stale"))

    # ── Sauvegarde infonuagique (produit tiers) ───────────────────────────
    # La sonde HTTP dit que la console répond. Elle ne dit pas que la
    # sauvegarde a tourné : un service peut être parfaitement vivant et ne plus
    # rien faire. Ces trois champs portent la seule question qui compte pour un
    # client, « est-ce que ma sauvegarde a tourné cette nuit, et bien ? ».
    saas_backup_ref = fields.Char(
        string="Cloud backup identifier",
        index=True,
        copy=False,
        help="The organization's identifier at the backup product (a UUID "
             "at CubeBackup). It is the key that ties incoming runs to "
             "this service. Without it, runs are kept but orphaned.",
    )
    saas_backup_last_date = fields.Datetime(
        string="Last cloud backup",
        readonly=True,
        copy=False,
        help="Set when each run arrives. Reads the most recent one by "
             "start date, not the last one received: a catch-up arrives "
             "out of order.",
    )
    saas_backup_last_result = fields.Selection(
        selection=[
            ("succeeded", "Successful"),
            ("with_errors", "Successful with errors"),
            ("canceled", "Canceled"),
            ("failed", "Failed"),
            ("unknown", "Undetermined"),
        ],
        string="Last backup result",
        readonly=True,
        copy=False,
    )
    saas_backup_run_count = fields.Integer(
        string="Cloud runs",
        compute="_compute_saas_backup_run_count",
    )

    def _compute_saas_backup_run_count(self):
        Run = self.env["hosting.saas.backup.run"]
        if not self.ids:
            for s in self:
                s.saas_backup_run_count = 0
            return
        grouped = Run._read_group(
            [("service_id", "in", self.ids)], ["service_id"], ["__count"],
        )
        counts = {svc.id: n for svc, n in grouped}
        for s in self:
            s.saas_backup_run_count = counts.get(s.id, 0)

    def action_view_saas_backup_runs(self):
        self.ensure_one()
        return {
            "type": "ir.actions.act_window",
            "name": self.env._("Cloud backups"),
            "res_model": "hosting.saas.backup.run",
            "view_mode": "list,form",
            "domain": [("service_id", "=", self.id)],
            "context": {"default_service_id": self.id},
        }

    # ── Backup coverage ───────────────────────────────────────
    # Three screens used to answer the same question with silence: a service
    # with no linked repository showed an empty date and "Stale: no", which
    # reads exactly like a service backed up an hour ago. Coverage separates
    # what we expect (a written decision) from what we observe (snapshots
    # that actually landed), so "not backed up" can never look like "fine".
    # Les seuls états où un verdict de sauvegarde veut dire quelque chose. Une
    # fiche brouillon, suspendue, expirée ou annulée n'attend aucune sauvegarde :
    # un badge rouge sur elle entraîne à ignorer le badge, qui est tout l'intérêt.
    _BACKUP_LIVE_STATES = ("active", "to_disconnect")

    backup_expectation = fields.Selection(
        selection=[
            ("undecided", "Not decided yet"),
            ("pipeline", "Backed up by our pipeline"),
            ("provider", "Backed up by its provider"),
            ("stateless", "Nothing to back up"),
            ("rebuilt", "Rebuilt from an image"),
        ],
        string="Backup expectation",
        default="undecided",
        required=True,
        tracking=True,
        help="What we decided about this service, never what the code "
             "guessed. 'Not decided yet' is a visible gap, not a default "
             "that hides one.",
    )
    backup_expectation_reason = fields.Char(
        string="Expectation reason",
        tracking=True,
        help="Why this service needs no backup of ours, or where its "
             "backup lives. Required for every expectation other than "
             "our pipeline.",
    )
    backup_snapshot_ids = fields.One2many(
        comodel_name="hosting.backup.snapshot",
        inverse_name="service_id",
        string="Snapshots",
        readonly=True,
    )
    backup_last_snapshot = fields.Datetime(
        string="Last backup seen",
        compute="_compute_backup_observed",
        store=True,
        help="Most recent of: a snapshot tied to this service's container, "
             "a linked Restic repository, a cloud backup run.",
    )
    backup_last_source = fields.Selection(
        selection=[
            ("snapshot", "Snapshot of its container"),
            ("repository", "Linked repository"),
            ("provider", "Provider run"),
        ],
        string="Backup evidence",
        compute="_compute_backup_observed",
        store=True,
    )
    backup_status = fields.Selection(
        selection=[
            ("ok", "Backed up"),
            ("stale", "Stale"),
            ("missing", "Not backed up"),
            ("exempt", "Out of scope"),
            ("undecided", "To be decided"),
        ],
        string="Backup status",
        compute="_compute_backup_status",
        search="_search_backup_status",
        help="Crosses the written expectation with what was observed. Not "
             "stored: staleness depends on the clock, and a stored value "
             "would go on saying 'Backed up' long after it stopped being "
             "true.",
    )
    backup_status_message = fields.Char(
        string="Backup status detail",
        compute="_compute_backup_status",
    )

    @api.model
    def _backup_stale_hours(self):
        """Hours after which an observed backup stops counting as current."""
        raw = self.env["ir.config_parameter"].sudo().get_param(
            "hosting.backup_stale_hours", "27"
        )
        try:
            hours = int(float(raw))
        except (TypeError, ValueError):
            hours = 27
        return hours if hours > 0 else 27

    @api.depends(
        "backup_snapshot_ids.snapshot_date",
        "restic_repository_ids.latest_snapshot_date",
        "saas_backup_last_date",
        "saas_backup_last_result",
    )
    def _compute_backup_observed(self):
        # Le one2many reste en dépendance (c'est lui qui invalide), mais la
        # lecture passe par un regroupement : `mapped` chargerait toute la table
        # des snapshots dans le cache, et c'est le travailleur qui sert la route
        # de sauvegarde qui paierait.
        latest_snapshot = {}
        if self.ids:
            grouped = self.env["hosting.backup.snapshot"].sudo()._read_group(
                [("service_id", "in", self.ids)],
                ["service_id"],
                ["snapshot_date:max"],
            )
            latest_snapshot = {svc.id: date for svc, date in grouped}
        for s in self:
            candidates = []
            snapshot_date = latest_snapshot.get(s.id)
            if snapshot_date:
                candidates.append((snapshot_date, "snapshot"))
            # 🔴 Le lien de dépôt n'est pas une preuve propre à ce service : il
            # est posé par heuristique de nom et un même dépôt couvre plusieurs
            # services. Si le conteneur de l'un cesse d'être sauvegardé, le
            # dépôt continue de recevoir ceux du voisin et sa date rendrait un
            # vert éternel. Dès qu'un service a sa propre preuve, par son
            # conteneur, elle seule tranche. Le dépôt ne sert plus qu'aux
            # services sans résolution possible (conteneur partagé, pas de
            # conteneur du tout). 
            if not snapshot_date:
                repo_dates = [
                    d
                    for d in s.restic_repository_ids.mapped("latest_snapshot_date")
                    if d
                ]
                if repo_dates:
                    candidates.append((max(repo_dates), "repository"))
            # B3 : une exécution infonuagique ratée porte une date, elle ne prouve
            # rien. `_sync_service_state` écrit `saas_backup_last_date` quel que
            # soit le résultat, donc le résultat doit être lu ici.
            if s.saas_backup_last_date and s.saas_backup_last_result in (
                "succeeded",
                "with_errors",
            ):
                candidates.append((s.saas_backup_last_date, "provider"))
            if candidates:
                date, source = max(candidates, key=lambda c: c[0])
                s.backup_last_snapshot = date
                s.backup_last_source = source
            else:
                s.backup_last_snapshot = False
                s.backup_last_source = False

    @api.depends(
        "backup_expectation",
        "backup_expectation_reason",
        "backup_last_snapshot",
        "state",
    )
    def _compute_backup_status(self):
        stale_hours = self._backup_stale_hours()
        threshold = fields.Datetime.subtract(
            fields.Datetime.now(), hours=stale_hours
        )
        for s in self:
            if s.state not in self._BACKUP_LIVE_STATES:
                s.backup_status = False
                s.backup_status_message = False
                continue
            suivi_fournisseur = (
                s.backup_expectation == "provider"
                and (s.saas_backup_ref or s.saas_backup_last_date)
            )
            if (
                s.backup_expectation in ("stateless", "rebuilt", "provider")
                and not suivi_fournisseur
            ):
                s.backup_status = "exempt"
                labels = {
                    "provider": self.env._("Backed up by its provider"),
                    "stateless": self.env._("Nothing to back up"),
                    "rebuilt": self.env._("Rebuilt from an image"),
                }
                label = labels[s.backup_expectation]
                reason = (s.backup_expectation_reason or "").strip()
                s.backup_status_message = f"{label}: {reason}" if reason else label
                continue
            if s.backup_expectation == "undecided":
                s.backup_status = "undecided"
                s.backup_status_message = self.env._(
                    "Nobody has decided whether this service must be backed "
                    "up. Until then, its backup state means nothing."
                )
                continue
            if not s.backup_last_snapshot:
                s.backup_status = "missing"
                # Un fournisseur qu'on suit et dont la dernière exécution a
                # échoué tombe ici : sa date existe mais ne prouve rien, et
                # « hors périmètre » l'aurait peint en gris.
                s.backup_status_message = (
                    self.env._(
                        "Its provider is tracked here and its last run did "
                        "not succeed (%(result)s).",
                        result=s.saas_backup_last_result or "unknown",
                    )
                    if suivi_fournisseur
                    else self.env._(
                        "Expected in our pipeline, but no snapshot, repository "
                        "or provider run was ever seen for it."
                    )
                )
            elif s.backup_last_snapshot < threshold:
                s.backup_status = "stale"
                s.backup_status_message = self.env._(
                    "Last backup seen %(hours)s h ago, over the %(limit)s h "
                    "limit.",
                    hours=int(
                        (
                            fields.Datetime.now() - s.backup_last_snapshot
                        ).total_seconds()
                        // 3600
                    ),
                    limit=stale_hours,
                )
            else:
                s.backup_status = "ok"
                s.backup_status_message = ""

    def _search_backup_status(self, operator, value):
        """Chercher sur le statut sans jamais recopier le seuil ailleurs.

        Le seuil vit dans un paramètre système : un domaine de vue qui le
        recopierait (27 h en dur dans un filtre) renverrait une liste vide
        pendant que les badges disent « périmé ». Les filtres de la vue de
        recherche et les tuiles du tableau de bord passent donc tous par ici.
        """
        if operator not in ("=", "!=", "in", "not in"):
            # Un filtre bâti à la main (« contient ») ne doit pas rendre une
            # trace 500 : il ne trouve rien, et le journal le dit.
            _logger.warning(
                "backup_status: unsupported operator %r, no record matched",
                operator,
            )
            return [("id", "=", False)]
        wanted = value if isinstance(value, (list, tuple)) else [value]
        negative = operator in ("!=", "not in")
        # `= False` et `!= False` parlent des fiches SANS verdict (brouillon,
        # suspendue, annulée), pas d'un statut inconnu.
        if set(wanted) <= {False, None, ""}:
            sans_verdict = [("state", "not in", list(self._BACKUP_LIVE_STATES))]
            ids = self.sudo().search(sans_verdict).ids
            return [("id", "not in" if negative else "in", sorted(ids))]
        threshold = fields.Datetime.subtract(
            fields.Datetime.now(), hours=self._backup_stale_hours()
        )
        live = [("state", "in", list(self._BACKUP_LIVE_STATES))]
        # Ce qui reçoit un verdict : notre chaîne, plus un fournisseur qu'on
        # suit vraiment (une référence ou une exécution déjà reçue).
        suivis = [
            "|",
            ("backup_expectation", "=", "pipeline"),
            "&", "|",
            ("saas_backup_ref", "!=", False),
            ("saas_backup_last_date", "!=", False),
            ("backup_expectation", "=", "provider"),
        ]
        per_status = {
            "exempt": live + [
                "|",
                ("backup_expectation", "in", ("stateless", "rebuilt")),
                "&", "&",
                ("backup_expectation", "=", "provider"),
                ("saas_backup_ref", "=", False),
                ("saas_backup_last_date", "=", False),
            ],
            "undecided": live + [("backup_expectation", "=", "undecided")],
            "missing": live + suivis + [("backup_last_snapshot", "=", False)],
            "stale": live + suivis + [
                ("backup_last_snapshot", "!=", False),
                ("backup_last_snapshot", "<", threshold),
            ],
            "ok": live + suivis + [("backup_last_snapshot", ">=", threshold)],
        }
        ids = set()
        for status in wanted:
            domain = per_status.get(status)
            if domain is None:
                continue
            ids.update(self.sudo().search(domain).ids)
        return [("id", "not in" if negative else "in", sorted(ids))]

    @api.constrains("backup_expectation", "backup_expectation_reason")
    def _check_backup_expectation_reason(self):
        """An exemption is a decision, and a decision carries its reason."""
        for s in self:
            if s.backup_expectation in (
                "provider",
                "stateless",
                "rebuilt",
            ) and not (s.backup_expectation_reason or "").strip():
                raise ValidationError(
                    self.env._(
                        "Say why %(service)s needs no backup of ours: an "
                        "exemption without a reason is how a real gap gets "
                        "closed by mistake.",
                        service=s.display_name,
                    )
                )

    def action_view_backup_snapshots(self):
        self.ensure_one()
        return {
            "type": "ir.actions.act_window",
            "name": self.env._("Snapshots"),
            "res_model": "hosting.backup.snapshot",
            "view_mode": "list,form",
            "domain": [("service_id", "=", self.id)],
        }

    def action_request_backup_now(self):
        """Demander une sauvegarde de ce service, sans rien exécuter ici.

        Odoo écrit une demande ; un agent minuté sur l'hôte vient la chercher et
        résout lui-même quel script lancer. Voir `hosting.backup.request`, dont le
        `create` porte tous les refus (groupe, service hors chaîne, demande déjà
        vivante, délai de garde) : ce bouton ne fait que les déclencher, et les
        laisse parler plutôt que de les redire d'une autre façon.
        """
        self.ensure_one()
        demande = self.env["hosting.backup.request"].create({"service_id": self.id})
        return {
            "type": "ir.actions.act_window",
            "name": self.env._("Backup request"),
            "res_model": "hosting.backup.request",
            "res_id": demande.id,
            "view_mode": "form",
            "target": "new",
        }

    def action_view_backup_requests(self):
        self.ensure_one()
        return {
            "type": "ir.actions.act_window",
            "name": self.env._("Backup requests"),
            "res_model": "hosting.backup.request",
            "view_mode": "list,form",
            "domain": [("service_id", "=", self.id)],
        }

    _sql_constraints = [
        ("code_uniq", "UNIQUE(code)", "The service reference must be unique!"),
    ]

    def _hosting_ops_env(self):
        """Env dans la langue des opérateurs, pour ce qui s'écrit hors de leur requête.

        Journal d'audit, constats des sondes, alertes courriel et ntfy : relus par
        l'équipe d'exploitation, donc dans la langue de la société (son partenaire),
        sinon celle du contexte. Une langue inactive retombe sur le contexte
        (`env.lang` lèverait sur une langue inactive).
        """
        lang = self.env.company.partner_id.lang
        if not lang or lang not in dict(self.env["res.lang"].get_installed()):
            lang = self.env.context.get("lang")
        return self.with_context(lang=lang).env

    @api.constrains("server_url")
    def _check_server_url(self):
        """Reject URLs pointing to private/internal networks (SSRF prevention)."""
        for record in self:
            url = record.server_url
            if not url:
                continue
            parsed = urlparse(url)
            if parsed.scheme not in ("http", "https"):
                raise ValidationError(record.env._(
                    "The service URL must use http:// or https:// (received: %(scheme)s://)",
                    scheme=parsed.scheme,
                ))
            hostname = parsed.hostname or ""
            if hostname in ("localhost", "127.0.0.1", "::1", "0.0.0.0"):
                raise ValidationError(record.env._(
                    "The service URL cannot point to localhost."
                ))
            try:
                addr = ipaddress.ip_address(hostname)
                if addr.is_private or addr.is_loopback or addr.is_link_local:
                    raise ValidationError(record.env._(
                        "The service URL cannot point to a private address (%(host)s).",
                        host=hostname,
                    ))
            except ValueError:
                pass  # hostname is not an IP literal — that's normal (domain name)
            if hostname.endswith(".internal") or hostname.endswith(".local"):
                raise ValidationError(record.env._(
                    "The service URL cannot point to an internal domain (%(host)s).",
                    host=hostname,
                ))

    @api.model_create_multi
    def create(self, vals_list):
        for vals in vals_list:
            if vals.get("code", "New") == "New":
                vals["code"] = self.env["ir.sequence"].next_by_code(
                    "hosting.service"
                ) or "New"
        records = super().create(vals_list)
        AuditLog = self.env["hosting.audit.log"]
        # Journal d'audit : relu par les opérateurs, dans la langue de la société.
        ops = self._hosting_ops_env()
        for rec in records:
            AuditLog._log_event(
                action_type="create",
                category="ops",
                description=ops._("Service created: %(name)s (%(code)s)",
                                  name=rec.name, code=rec.code),
                res_model=self._name,
                res_id=rec.id,
                res_name=rec.display_name,
                service_id=rec.id,
                server_id=rec.server_id.id if rec.server_id else None,
            )
        return records

    def write(self, vals):
        # Capture state changes before write
        if "state" in vals:
            # Libellés traduits (pas la source) et phrase dans le MÊME env épinglé :
            # celui des opérateurs, qui relisent le journal d'audit.
            ops = self._hosting_ops_env()
            state_labels = dict(self._fields["state"]._description_selection(ops))
            for rec in self:
                old_state = rec.state
                new_state = vals["state"]
                if old_state != new_state:
                    severity = (
                        "warning"
                        if new_state in ("suspended", "expired", "cancelled")
                        else "info"
                    )
                    self.env["hosting.audit.log"]._log_event(
                        action_type="state_change",
                        category="ops",
                        description=ops._(
                            "Service %(name)s state: %(old)s → %(new)s",
                            name=rec.name,
                            old=state_labels.get(old_state, old_state),
                            new=state_labels.get(new_state, new_state),
                        ),
                        res_model=self._name,
                        res_id=rec.id,
                        res_name=rec.display_name,
                        service_id=rec.id,
                        server_id=rec.server_id.id if rec.server_id else None,
                        field_name="state",
                        old_value=old_state,
                        new_value=new_state,
                        severity=severity,
                    )
        return super().write(vals)

    def unlink(self):
        AuditLog = self.env["hosting.audit.log"]
        ops = self._hosting_ops_env()
        for rec in self:
            AuditLog._log_event(
                action_type="unlink",
                category="ops",
                description=ops._("Service deleted: %(name)s (%(code)s)",
                                  name=rec.name, code=rec.code),
                res_model=self._name,
                res_id=rec.id,
                res_name=rec.display_name,
                service_id=rec.id,
                server_id=rec.server_id.id if rec.server_id else None,
                severity="warning",
            )
        return super().unlink()

    @api.depends(
        "installed_version_id",
        "installed_version_id.version",
        "software_id.latest_version",
        "software_id.version_ids",
        "software_id.version_ids.is_lts",
        "software_id.version_ids.version",
        "version_policy",
    )
    def _compute_update_available(self):
        """A service is "update_available" if its installed version is older
        than the policy-appropriate target.

        - frozen: never flag
        - lts: target = highest `is_lts=True` version of the software
        - latest/manual: target = software.latest_version (the upstream stable)
        """
        for record in self:
            if record.version_policy == "frozen":
                record.update_available = False
                continue
            if not record.installed_version_id:
                record.update_available = False
                continue

            target = record._compute_update_target()
            if not target:
                record.update_available = False
                continue
            installed = record.installed_version_id.version
            record.update_available = self._is_version_older(installed, target)

    def _compute_update_target(self):
        """Return the version string the service should compare against,
        respecting `version_policy`. Returns None if no target exists.
        """
        self.ensure_one()
        if self.version_policy == "lts":
            lts_versions = self.software_id.version_ids.filtered(
                lambda v: v.is_lts and v.version
            )
            if not lts_versions:
                return None
            # Highest parsed semver among LTS versions
            ranked = []
            for v in lts_versions:
                parsed = self._parse_version(v.version)
                if parsed:
                    ranked.append((parsed, v.version))
            if not ranked:
                return None
            ranked.sort(reverse=True)
            return ranked[0][1]
        # latest / manual / (anything else): track upstream stable
        return self.software_id.latest_version or None

    @staticmethod
    def _parse_version(version_str):
        """Analyser une chaîne de version en composants comparables.

        Gère les formats comme :
        - "25.04.8.1" -> (25, 4, 8, 1)
        - "7.4.2" -> (7, 4, 2)
        - "18.0-20260131" -> (18, 0, 20260131)
        - "v1.2.3" -> (1, 2, 3)

        Retourne un tuple d'entiers pour la comparaison, ou None si non analysable.
        """
        if not version_str:
            return None

        # Retirer les préfixes communs
        version_str = version_str.lstrip("v").lstrip("V")

        # Séparer par points ou tirets
        import re
        parts = re.split(r"[.\-]", version_str)

        try:
            return tuple(int(p) for p in parts if p.isdigit() or p.lstrip("-").isdigit())
        except (ValueError, TypeError):
            return None

    @classmethod
    def _is_version_older(cls, installed, latest):
        """Vérifier si la version installée est plus ancienne que la dernière version.

        Retourne True si installée < dernière (mise à jour disponible).
        Retourne False si installée >= dernière (aucune mise à jour nécessaire).
        """
        if installed == latest:
            return False

        installed_parsed = cls._parse_version(installed)
        latest_parsed = cls._parse_version(latest)

        if installed_parsed and latest_parsed:
            max_len = max(len(installed_parsed), len(latest_parsed))
            installed_padded = installed_parsed + (0,) * (max_len - len(installed_parsed))
            latest_padded = latest_parsed + (0,) * (max_len - len(latest_parsed))
            return installed_padded < latest_padded

        # If either version can't be parsed, we can't determine update status
        # Don't flag as needing update based on string inequality alone
        return False

    @api.depends("storage_quota_gb", "storage_used_gb")
    def _compute_storage_percent(self):
        for record in self:
            if record.storage_quota_gb > 0:
                record.storage_used_percent = (
                    record.storage_used_gb / record.storage_quota_gb
                ) * 100
            else:
                record.storage_used_percent = 0.0

    @api.depends("storage_used_percent", "storage_alert_threshold", "storage_quota_gb")
    def _compute_storage_alert(self):
        for record in self:
            threshold = record.storage_alert_threshold or 80.0
            if record.storage_quota_gb and record.storage_quota_gb > 0:
                record.storage_alert = record.storage_used_percent >= threshold
            else:
                record.storage_alert = False

    @api.depends("date_expiration")
    def _compute_days_until_expiration(self):
        today = fields.Date.today()
        for record in self:
            if record.date_expiration:
                delta = record.date_expiration - today
                record.days_until_expiration = delta.days
            else:
                record.days_until_expiration = 0

    @api.depends("server_id", "server_id.hostname")
    def _compute_docker_host(self):
        for record in self:
            record.docker_host = record.server_id.hostname if record.server_id else False

    @api.depends("health_check_ids", "health_check_ids.status",
                 "health_check_ids.check_date", "health_exempt")
    def _compute_health_status(self):
        # LATERAL JOIN: one indexed lookup per service via
        # (service_id, check_date DESC). DISTINCT ON would still scan every
        # row in each service's history because Postgres has no skip-scan.
        latest_by_service = {}
        if self.ids:
            self.env.cr.execute(
                """
                SELECT s.id, hc.status, hc.check_date, mes.oui
                FROM (SELECT unnest(%s::integer[]) AS id) s
                LEFT JOIN LATERAL (
                    SELECT status, check_date
                    FROM hosting_health_check
                    WHERE service_id = s.id
                    ORDER BY check_date DESC
                    LIMIT 1
                ) hc ON TRUE
                -- ⚠️ La couverture se juge sur l'existence d'une MESURE, dans
                -- la même fenêtre que `uptime_30d` et avec les mêmes
                -- exclusions. Sans ça, dix-sept fiches dont l'agent ne dit
                -- encore rien portaient un badge vert « Éprouvé », une barre
                -- de progression à zéro, et cachaient la mention
                -- « Non surveillé » : deux champs de la même idée, commutés
                -- par deux conditions différentes.
                --
                -- 🔴 AUCUN signe de pourcentage dans cette requête, pas même
                -- dans un commentaire : psycopg2 interpole la chaîne entière et
                -- lit un pourcent suivi d'une lettre comme un format, donc
                -- « tuple index out of range » — sur un commentaire.
                LEFT JOIN LATERAL (
                    SELECT TRUE AS oui
                    FROM hosting_health_check
                    WHERE service_id = s.id
                      AND status != 'unknown'
                      AND COALESCE(excluded_from_stats, false) = false
                      AND check_date >= NOW() - INTERVAL '30 days'
                    LIMIT 1
                ) mes ON TRUE
                """,
                (list(self.ids),),
            )
            latest_by_service = {
                row[0]: (row[1], row[2], row[3]) for row in self.env.cr.fetchall()
            }
        for record in self:
            status, check_date, mesure = latest_by_service.get(
                record.id, (None, None, None))
            if status:
                record.last_health_status = status
                record.last_health_check = check_date
                record.is_service_up = status == "up"
                record.health_coverage = (
                    "exempt" if record.health_exempt
                    else "probed" if mesure else "no_data"
                )
            else:
                # 🔴 Rendre « En ligne » sans un seul relevé, c'est le mensonge
                # qui a coûté la panne du 2026-11-06 : la fiche rassurait
                # pendant que le service était à terre. Aucune
                # mesure ne vaut pas une bonne nouvelle.
                #
                # ⚠️ Les quatre lecteurs qui prennent `is_service_up = False`
                # pour « ce service est en panne » (le filtre « Service
                # offline », `action_view_health_issues` et `_get_alerts` du
                # tableau de bord, la section santé du digest) exigent en plus
                # `health_coverage = 'probed'` : sans ça, ce correctif
                # déplacerait le mensonge au lieu de le lever.
                record.last_health_status = "no_data"
                record.last_health_check = False
                record.is_service_up = False
                record.health_coverage = (
                    "exempt" if record.health_exempt else "no_data"
                )

    def _compute_uptime_30d(self):
        """Calculer le pourcentage de disponibilité des 30 derniers jours.

        Exclut les vérifications marquées `excluded_from_stats` (pannes
        tributaires de causes externes) pour éviter de biaiser la moyenne.
        """
        stats = {}
        if self.ids:
            thirty_days_ago = fields.Datetime.now() - timedelta(days=30)
            self.env.cr.execute(
                """
                SELECT service_id,
                       COUNT(*) FILTER (WHERE status = 'up') AS up_count,
                       COUNT(*) AS total_count
                FROM hosting_health_check
                WHERE service_id IN %s
                  AND check_date >= %s
                  AND COALESCE(excluded_from_stats, false) = false
                  -- ⚠️ `unknown` veut dire « la sonde n'a pas pu savoir »
                  -- (agent muet). Le compter en panne ferait d'une panne de
                  -- la surveillance une panne du service ; le compter en
                  -- marche rassurerait sans mesure. Il ne compte pas.
                  AND status != 'unknown'
                GROUP BY service_id
                """,
                (tuple(self.ids), thirty_days_ago),
            )
            stats = {row[0]: (row[1], row[2]) for row in self.env.cr.fetchall()}
        for record in self:
            up, total = stats.get(record.id, (0, 0))
            record.uptime_30d = (up / total) * 100 if total else 0.0
            if total:
                record.uptime_30d_display = "%.1f %%" % record.uptime_30d
            elif record.health_exempt:
                record.uptime_30d_display = self.env._("Not applicable")
            else:
                record.uptime_30d_display = self.env._("Not monitored")

    def _compute_health_check_count(self):
        counts = {}
        if self.ids:
            self.env.cr.execute(
                """
                SELECT service_id, COUNT(*)
                FROM hosting_health_check
                WHERE service_id IN %s
                GROUP BY service_id
                """,
                (tuple(self.ids),),
            )
            counts = dict(self.env.cr.fetchall())
        for record in self:
            record.health_check_count = counts.get(record.id, 0)

    def _compute_maintenance_schedule_count(self):
        today = fields.Date.today()
        for record in self:
            active_schedules = record.maintenance_schedule_ids.filtered(
                lambda s: s.active
            )
            record.maintenance_schedule_count = len(active_schedules)
            # Comparer next_due directement : is_overdue est un calculé stocké
            # que seul le cron de rafraîchissement réécrit, donc s'y fier ici ferait
            # afficher 0 tant que la tâche n'a pas été remarquée faite.
            record.maintenance_overdue_count = len(
                active_schedules.filtered(
                    lambda s: s.next_due and s.next_due < today
                )
            )

    def action_view_maintenance_schedules(self):
        """Voir les planifications de maintenance pour ce service."""
        self.ensure_one()
        return {
            "type": "ir.actions.act_window",
            "name": self.env._("Maintenance - %(name)s", name=self.name),
            "res_model": "hosting.maintenance.schedule",
            "views": [[False, "list"], [False, "kanban"], [False, "form"]],
            "domain": [("service_id", "=", self.id)],
            "context": {"default_service_id": self.id},
        }

    def action_activate(self):
        """Activer le service et créer les planifications de maintenance depuis les modèles."""
        self.write({"state": "active"})
        for service in self:
            service._create_maintenance_from_templates()

    def action_acknowledge_disconnect(self):
        """Ouvrir l'assistant qui acte la non-reconduction du service."""
        self.ensure_one()
        return {
            "type": "ir.actions.act_window",
            "name": self.env._("Confirm non-renewal"),
            "res_model": "hosting.service.disconnect.wizard",
            "view_mode": "form",
            "target": "new",
            "context": {"default_service_id": self.id},
        }

    def action_suspend(self):
        """Suspendre le service."""
        self.write({"state": "suspended"})

    def action_cancel(self):
        """Annuler le service."""
        self.write({"state": "cancelled"})

    def action_set_draft(self):
        """Remettre le service en brouillon."""
        self.write({"state": "draft"})

    def action_view_update_history(self):
        """Voir l'historique de mise à jour pour ce service."""
        self.ensure_one()
        return {
            "type": "ir.actions.act_window",
            "name": self.env._("Update history - %(name)s", name=self.name),
            "res_model": "hosting.update.log",
            "views": [[False, "list"], [False, "form"]],
            "domain": [("service_id", "=", self.id)],
            "context": {"default_service_id": self.id},
        }

    def action_mark_updated(self):
        """Marquer le service comme mis à jour vers la version cible."""
        self.ensure_one()
        if self.target_version_id:
            self.env["hosting.update.log"].create({
                "service_id": self.id,
                "from_version_id": self.installed_version_id.id,
                "to_version_id": self.target_version_id.id,
                "notes": self.env._("Manual update marked as completed."),
            })
            self.installed_version_id = self.target_version_id
            self.target_version_id = False

    def action_update_to_latest(self):
        """Marquer le service comme mis à jour vers la dernière version disponible
        selon sa politique (LTS ou stable courante)."""
        self.ensure_one()
        target_version = self._compute_update_target()
        if not self.update_available or not target_version:
            return {
                "type": "ir.actions.client",
                "tag": "display_notification",
                "params": {
                    "title": self.env._("No update available"),
                    "message": self.env._("This service is already on the latest version according to its policy."),
                    "type": "info",
                },
            }

        Version = self.env["hosting.software.version"]
        latest_version_record = Version.search([
            ("software_id", "=", self.software_id.id),
            ("version", "=", target_version),
        ], limit=1)

        if not latest_version_record:
            # Only set release_date when target == software.latest_version
            # (we know its date); otherwise leave it blank.
            vals = {"software_id": self.software_id.id, "version": target_version}
            if target_version == self.software_id.latest_version:
                vals["release_date"] = self.software_id.latest_version_date
            latest_version_record = Version.create(vals)

        self.env["hosting.update.log"].create({
            "service_id": self.id,
            "from_version_id": self.installed_version_id.id,
            "to_version_id": latest_version_record.id,
            "notes": self.env._("Manual update to the latest version."),
        })

        old_version = self.installed_version_id.version or self.env._("unknown")
        self.installed_version_id = latest_version_record

        return {
            "type": "ir.actions.client",
            "tag": "display_notification",
            "params": {
                "title": self.env._("Version updated"),
                "message": self.env._("Updated from %(old)s to %(new)s",
                                      old=old_version, new=latest_version_record.version),
                "type": "success",
            },
        }

    def _create_maintenance_from_templates(self):
        """Créer les planifications de maintenance depuis les modèles spécifiques au logiciel et par défaut."""
        self.ensure_one()
        MaintenanceSchedule = self.env["hosting.maintenance.schedule"]
        MaintenanceTemplate = self.env["hosting.maintenance.template"]
        today = fields.Date.today()

        # Obtenir les modèles spécifiques au logiciel
        templates = MaintenanceTemplate.search([
            ("software_id", "=", self.software_id.id),
            ("active", "=", True),
        ])

        # Obtenir aussi les modèles par défaut (aucun logiciel spécifié)
        default_templates = MaintenanceTemplate.search([
            ("software_id", "=", False),
            ("active", "=", True),
        ])

        all_templates = templates | default_templates

        created_schedules = []
        created_activities = []

        for template in all_templates:
            for line in template.line_ids.filtered(lambda l: l.active):
                # Vérifier si la planification existe déjà depuis cette ligne de modèle
                existing = MaintenanceSchedule.search([
                    ("service_id", "=", self.id),
                    ("template_line_id", "=", line.id),
                ], limit=1)
                if existing:
                    continue

                if line.frequency == "once":
                    due_date = today + timedelta(days=line.days_after_activation)

                    if line.create_activity:
                        activity_type = self.env.ref(
                            "mail.mail_activity_data_todo",
                            raise_if_not_found=False,
                        )
                        # Activité dans la langue de l'ASSIGNÉ, et créée dans son
                        # env : l'objet de l'avis d'Odoo suit la langue du cadre.
                        assignee = assignee_vivant(self.env, self.user_id)
                        act_env = self.with_context(lang=assignee.lang or self.env.lang).env
                        act_env["mail.activity"].create({
                            "res_model_id": self.env["ir.model"]._get_id("hosting.service"),
                            "res_id": self.id,
                            "activity_type_id": activity_type.id if activity_type else False,
                            "summary": line.name,
                            "note": line.instructions or act_env._(
                                "Setup task for %(name)s", name=self.name),
                            "date_deadline": due_date,
                            "user_id": assignee.id,
                        })
                        created_activities.append(line.name)

                    continue

                # Créer la planification de maintenance récurrente
                schedule_vals = {
                    "name": line.name,
                    "service_id": self.id,
                    "maintenance_type": line.maintenance_type,
                    "frequency": line.frequency,
                    "instructions": line.instructions,
                    "user_id": assignee_vivant(self.env, self.user_id).id,
                    "template_line_id": line.id,
                    "last_performed": today,
                }
                schedule = MaintenanceSchedule.create(schedule_vals)
                created_schedules.append(schedule.name)

        # Journaliser la création
        if created_schedules or created_activities:
            # Markup : un corps `str` est échappé par message_post (Odoo 18), le fil
            # montrait les balises. Les noms sont échappés par le `%` de Markup.
            gabarit = Markup("<strong>%s</strong><ul>%s</ul>")
            message_parts = []
            if created_schedules:
                titre = self.env._("Maintenance schedules created:")
                items = Markup("").join(Markup("<li>%s</li>") % name for name in created_schedules)
                message_parts.append(gabarit % (titre, items))
            if created_activities:
                titre = self.env._("Setup activities created:")
                items = Markup("").join(Markup("<li>%s</li>") % name for name in created_activities)
                message_parts.append(gabarit % (titre, items))
            self.message_post(
                body=Markup("").join(message_parts),
                message_type="notification",
            )

    def action_apply_maintenance_templates(self):
        """Appliquer manuellement les modèles de maintenance à ce service."""
        self.ensure_one()
        self._create_maintenance_from_templates()
        return {
            "type": "ir.actions.client",
            "tag": "display_notification",
            "params": {
                "title": self.env._("Templates applied"),
                "message": self.env._("The maintenance schedules were created from the templates."),
                "type": "success",
            },
        }

    @api.model
    def _cron_check_expirations(self):
        """Tâche planifiée pour créer des activités pour les services expirant bientôt."""
        warning_days = int(
            self.env["ir.config_parameter"]
            .sudo()
            .get_param("hosting.expiration_warning_days", "90")
        )
        today = fields.Date.today()
        warning_date = today + timedelta(days=warning_days)

        services = self.search([
            ("state", "=", "active"),
            ("date_expiration", "<=", warning_date),
            ("date_expiration", ">=", today),
            ("expiration_activity_created", "=", False),
        ])

        activity_type = self.env.ref(
            "hosting_management.mail_activity_type_hosting_expiration",
            raise_if_not_found=False,
        )

        for service in services:
            # Travail planifié : la langue est celle de l'ASSIGNÉ, et l'activité naît
            # dans son env (l'objet de l'avis d'Odoo suit la langue du cadre).
            assignee = assignee_vivant(self.env, service.user_id)
            act_env = service.with_context(lang=assignee.lang or self.env.lang).env
            client = service.partner_id.name or ""
            act_env["mail.activity"].create({
                "res_model_id": self.env["ir.model"]._get_id("hosting.service"),
                "res_id": service.id,
                "activity_type_id": activity_type.id if activity_type else False,
                "summary": act_env._("Service expires in %(days)s days",
                                     days=service.days_until_expiration),
                "note": act_env._(
                    "Hosting service \"%(name)s\" for %(client)s will expire on "
                    "%(date)s. Please contact the client to discuss renewal.",
                    name=service.name, client=client, date=service.date_expiration,
                ),
                "date_deadline": service.date_expiration,
                "user_id": assignee.id,
            })
            service.expiration_activity_created = True

    @api.model
    def _cron_auto_expire(self):
        """Tâche planifiée pour expirer automatiquement les services en retard."""
        today = fields.Date.today()
        services = self.search([
            ("state", "in", ("active", "to_disconnect")),
            ("date_expiration", "<", today),
        ])
        services.write({"state": "expired"})

    SILENCE_MAX_MINUTES = 60

    @api.model
    def suspendre_alertes_conteneur(self, conteneur, minutes):
        """Suspendre (minutes > 0) ou lever (0) les alertes des services d'un conteneur.

        Plafonné à une heure : un outil tué avant d'avoir levé le silence ne
        doit pas masquer une vraie panne plus longtemps que ça.
        Retourne les codes des services touchés.
        """
        if not conteneur:
            return []
        services = self.search([("docker_container", "=", conteneur)])
        minutes = min(max(int(minutes or 0), 0), self.SILENCE_MAX_MINUTES)
        fin = fields.Datetime.now() + timedelta(minutes=minutes) if minutes else False
        services.write({"health_silence_until": fin})
        return services.mapped("code")

    @api.model
    def _is_in_maintenance_window(self):
        """Vérifier si l'heure actuelle est dans la fenêtre de maintenance configurée.

        Returns:
            bool: True si actuellement dans la fenêtre de maintenance, False sinon
        """
        ICP = self.env["ir.config_parameter"].sudo()

        maintenance_enabled = ICP.get_param(
            "hosting.maintenance_window_enabled", "True"
        )
        if maintenance_enabled.lower() not in ("true", "1"):
            return False

        try:
            start_hour = float(ICP.get_param("hosting.maintenance_start_hour", "1.5"))
            end_hour = float(ICP.get_param("hosting.maintenance_end_hour", "2.5"))
        except (ValueError, TypeError):
            _logger.warning("Configuration de fenêtre de maintenance invalide, utilisation des valeurs par défaut")
            start_hour = 1.5
            end_hour = 2.5

        timezone_str = ICP.get_param("hosting.maintenance_timezone", "America/Toronto")

        from datetime import datetime

        if pytz:
            try:
                tz = pytz.timezone(timezone_str)
                now = datetime.now(tz)
            except Exception:
                _logger.warning(
                    "Fuseau horaire invalide %s, retour à UTC", timezone_str
                )
                now = datetime.utcnow()
        else:
            _logger.warning("pytz non disponible, utilisation de UTC pour la fenêtre de maintenance")
            now = datetime.utcnow()

        current_hour = now.hour + (now.minute / 60.0)

        if start_hour <= end_hour:
            in_window = start_hour <= current_hour < end_hour
        else:
            in_window = current_hour >= start_hour or current_hour < end_hour

        if in_window:
            _logger.info(
                "Actuellement dans la fenêtre de maintenance (%s à %s %s), alertes supprimées",
                self._format_hour(start_hour),
                self._format_hour(end_hour),
                timezone_str,
            )

        return in_window

    @staticmethod
    def _format_hour(decimal_hour):
        """Convertir une heure décimale au format HH:MM."""
        hours = int(decimal_hour)
        minutes = int((decimal_hour - hours) * 60)
        return f"{hours:02d}:{minutes:02d}"

    @staticmethod
    def _do_health_check(requests_mod, url, accepted_codes=None, env=None):
        """Execute a single HTTP health check.

        Returns (status, response_time_ms, http_status_code, error_message).
        ``accepted_codes`` is an optional set of HTTP status codes that should
        be treated as "up" even though they are >= 400.
        ``env`` : l'env (épinglé à la langue des opérateurs) qui traduit le
        message d'erreur stocké ; sans lui, la source anglaise.
        """
        try:
            response = requests_mod.get(
                url,
                timeout=10,
                allow_redirects=True,
                headers={"User-Agent": "Odoo-Hosting-Health-Check/1.0"},
            )
            sc = response.status_code
            if sc < 400 or (accepted_codes and sc in accepted_codes):
                status = "up"
            else:
                status = "degraded"
            return status, int(response.elapsed.total_seconds() * 1000), sc, None
        except requests_mod.Timeout:
            msg = (env._("The request timed out after 10 seconds") if env is not None
                   else "The request timed out after 10 seconds")
            return "timeout", None, None, msg
        except requests_mod.RequestException as e:
            return "down", None, None, str(e)[:500]
        except Exception as e:
            detail = str(e)[:450]
            msg = (env._("Unexpected error: %(error)s", error=detail) if env is not None
                   else "Unexpected error: %s" % detail)
            return "down", None, None, msg

    def _do_softphone_wake_check(self, force=False):
        """Éprouver la chaîne de réveil du softphone. Même contrat de retour que
        ``_do_health_check`` : (statut, ms, code HTTP, message d'erreur).

        Deux moitiés, parce qu'elles meurent séparément :

        1. **la logique**, par la sonde canari de `bf_softphone` — interrupteur,
           usager, appareils inscrits, jeton et serveur ntfy. Elle publie sur un
           sujet canari, donc aucun téléphone ne sonne ;
        2. **la route HTTP et son jeton**, par un appel DÉLIBÉRÉMENT mal
           authentifié dont on attend un 403.

        ⚠️ La seconde moitié se vérifie par un mauvais jeton, jamais par le bon :
        ça prouve à la fois que la route est montée et que sa porte est fermée,
        sans avoir à ranger le secret partagé avec le PBX dans un champ de la
        base — où il serait lisible par quiconque ouvre la fiche.
        Un 404 dirait que la route a disparu (module non rechargé) ; un 200
        dirait que la porte s'ouvre sans jeton, ce qui est pire qu'une panne.
        """
        import time as _t

        debut = _t.monotonic()

        # ⚠️ CADENCE PROPRE. Le cron de santé bat à la minute, ce qui convient à
        # un GET sur une URL mais pas ici : cette sonde sort DEUX fois vers
        # l'extérieur (publication ntfy + appel volontairement mal authentifié
        # sur la route publique). À 1 440 passages par jour, un pare-feu
        # applicatif finit par étrangler une adresse qui lui envoie un flot de
        # 403 — et la sonde se mettrait à crier au loup sur sa propre insistance.
        # Un contrôle qui se trompe finit désarmé, et c'est la passe entière qui
        # meurt avec lui.
        #
        # Toutes les 15 minutes suffisent largement : la panne qu'on guette a mis
        # HUIT JOURS à se voir. Entre deux vraies mesures on répète la dernière,
        # ce qui laisse intact l'amortissement des battements du cron — un vrai
        # « hors ligne » persiste donc et alerte au cycle suivant, comme prévu.
        # ⚠️ `force` court-circuite la cadence, et le bouton s'en sert. Un bouton
        # « vérifier maintenant » qui renvoie la mesure d'il y a quatorze minutes
        # ment à celui qui le presse — or on le presse justement quand on doute.
        #
        # 🔴 L'âge se compte depuis la dernière VRAIE mesure, pas depuis la
        # dernière ligne. Le cron écrit une ligne pour chaque répétition, avec
        # sa propre date : ancrée sur la dernière ligne, la cadence n'atteignait
        # jamais quinze minutes et la sonde répétait indéfiniment la même
        # mesure (constaté en production : des centaines de lignes par jour pour
        # quelques vraies mesures, et un rouge figé longtemps après le retour du
        # service). Une vraie mesure porte
        # toujours un temps de réponse ; une répétition n'en porte aucun, ce
        # qui la distingue ici et la tient hors des moyennes du tableau de bord.
        derniere = self.env["hosting.health.check"].search(
            [("service_id", "=", self.id), ("response_time_ms", ">", 0)],
            order="check_date desc, id desc", limit=1)
        if not force and derniere and derniere.check_date:
            age = (fields.Datetime.now() - derniere.check_date).total_seconds()
            if age < CADENCE_REVEIL_S:
                return (derniere.status, None, None,
                        derniere.error_message or None)

        # Message stocké sur la mesure et repris dans les alertes : langue des opérateurs.
        ops = self._hosting_ops_env()
        Users = self.env["res.users"]
        if not hasattr(Users, "softphone_wake_selftest"):
            return ("degraded", None, None,
                    ops._("bf_softphone is not installed on this tenant: "
                          "nothing to test."))

        try:
            verdict = Users.softphone_wake_selftest()
        except Exception as e:  # noqa: BLE001 — une sonde ne doit jamais casser le cron
            _logger.exception("Sonde du réveil softphone : levée inattendue")
            return ("down", None, None,
                    ops._("The probe itself raised: %(type)s — %(error)s",
                          type=type(e).__name__, error=str(e))[:500])

        etat = verdict.get("etat", "down")
        detail = verdict.get("detail", "")
        ms = verdict.get("ms")

        porte = self._sonder_porte_reveil()
        if porte and etat == "up":
            etat, detail = "down", porte

        ms = ms or int((_t.monotonic() - debut) * 1000)
        return (etat, ms, None, detail if etat != "up" else None)

    # ------------------------------------------------------------
    # La fraîcheur des images publiées
    # ------------------------------------------------------------

    oci_image_refs = fields.Text(
        string="Published images",
        help="One image reference per line, for instance "
             "ghcr.io/owner/name:latest. The check reads what each image says "
             "about itself in the registry; it never pulls one. A line "
             "starting with # is skipped, which is how an image is set aside "
             "without losing the note of why.",
    )
    oci_max_age_days = fields.Integer(
        string="Max image age (days)",
        default=10,
        help="Past this age the publishing chain counts as broken. Set it "
             "above the republishing period and below the blindness you are "
             "willing to live with. Left empty, the check refuses to conclude "
             "rather than invent a limit.",
    )
    oci_last_attempt_at = fields.Datetime(
        string="Registry last attempt",
        readonly=True,
        help="Last time this check actually went out to the registry, whether "
             "it could read everything, part of it, or nothing. This is the "
             "clock of its own pace: hanging that pace on a SUCCESS would "
             "leave it brakeless in exactly the states the check exists to "
             "see.",
    )
    oci_last_read_at = fields.Datetime(
        string="Registry last read",
        readonly=True,
        help="Last time EVERY image on the list could be read. A partial read "
             "does not count: the age of the oldest image cannot be known "
             "from a list read halfway.",
    )
    oci_last_built_at = fields.Datetime(
        string="Oldest image built",
        readonly=True,
        help="Build date of the oldest image on the list, as of that read. "
             "The check falls back on it when NOTHING can be read, so an "
             "unreachable registry never reads as good news.",
    )
    oci_detail = fields.Text(
        string="What the registry says",
        readonly=True,
        help="One line per image: build date in UTC, age and revision.",
    )

    def _do_oci_image_check(self, force=False):
        """La chaîne de publication publie-t-elle encore ?

        Même contrat de retour que ``_do_health_check`` : (statut, ms, code
        HTTP, message d'erreur).

        🔴 **Pourquoi l'artefact, et pas le service qui le produit.** Une chaîne
        d'images peut rester gelée des semaines : ses republications échouent,
        et rien ne le dit. Les deux juges qu'on aurait interrogés mentent tous les deux —
        ``systemctl show`` rend ``Result=success`` dès que l'unité est
        déchargée, et ``is-enabled`` rend ``enabled`` d'une minuterie arrêtée
        sans prochain tir. Une sonde qui aurait lu l'un ou l'autre aurait
        déclaré la chaîne saine pendant toute la panne.

        Donc on ne mesure pas la minuterie : on mesure **ce qu'elle a produit**,
        depuis une machine qui ne lui doit rien. Le registre dit la date de
        construction de chaque image dans son blob de configuration, quelques
        kilo-octets, sans tirer l'image.

        ⚠️ **Le silence n'est jamais vert, et il ne dure pas.** Cinq voies mènent
        à « on ne sait pas », et aucune ne rend ``up`` : aucune image à mesurer,
        aucun plafond posé, registre jamais lu, liste lue à moitié, registre
        muet. Les deux dernières s'aggravent avec le temps plutôt que de se
        taire — l'ignorance qui DURE est jugée comme la panne qu'elle cache.

        ⚠️ **Les reprises sont faites ICI, par référence.** Le cron sait en
        reprendre une sonde entière, mais à l'échelle d'un âge en jours une
        reprise à dix secondes ne confirme rien, et neuf fois sur dix elle
        relirait la mesure en cache de la cadence : des minutes de sommeil par
        heure. Seule une lecture qui a ÉCHOUÉ mérite d'être
        rejouée, et elle seule l'est. D'où ``oci_image`` dans
        ``SONDES_SANS_REPRISE``.

        ⚠️ **Cadence d'une heure**, le cron de santé battant à la minute. Entre
        deux vraies mesures on répète la dernière, ce qui laisse intact
        l'amortissement des battements. ``force`` court-circuite, et le bouton
        s'en sert : un bouton « vérifier maintenant » qui rend la mesure d'il y
        a cinquante minutes mentirait à qui le presse.
        """
        self.ensure_one()
        import time as _t  # noqa: PLC0415

        from . import oci_registre  # noqa: PLC0415

        # 🔴 **Le frein tient sur son horloge à lui.** Il l'a d'abord tenue sur
        # `oci_last_read_at`, qui ne se remplit que sur un relevé COMPLET : dans
        # exactement les états que cette sonde existe pour voir — une référence
        # mal tapée à la pose, un paquet passé en privé, un registre qui
        # étrangle — il n'y avait donc plus de frein du tout, et la sonde
        # remesurait à la minute : des centaines de requêtes par heure au lieu
        # de quelques-unes, et la boucle se nourrit elle-même, puisque
        # l'étranglement qu'elle provoque fait échouer les lectures suivantes.
        # `oci_last_attempt_at` est écrit à chaque sortie vers le registre, quel
        # qu'en soit le résultat : le frein ne peut plus dépendre d'un succès.
        #
        # ⚠️ L'horloge freine, mais c'est la dernière VRAIE mesure qui est
        # répétée (elle porte un temps de réponse ; une répétition n'en porte
        # aucun). Ancrée sur la dernière ligne, la cadence n'atteindrait jamais
        # une heure et la sonde répéterait indéfiniment — c'est le défaut qui a
        # figé un rouge longtemps sur la sonde du réveil.
        if not force and self.oci_last_attempt_at:
            attente = (fields.Datetime.now()
                       - self.oci_last_attempt_at).total_seconds()
            if 0 <= attente < CADENCE_IMAGE_S:
                derniere = self.env["hosting.health.check"].search(
                    [("service_id", "=", self.id), ("response_time_ms", ">", 0)],
                    order="check_date desc, id desc", limit=1)
                if derniere and derniere.check_date:
                    return (derniere.status, None, None,
                            derniere.error_message or None)

        # Constats stockés sur la mesure et repris dans les alertes : langue des
        # opérateurs (société), pas celle de qui presse le bouton.
        ops = self._hosting_ops_env()
        # ⚠️ Une ligne commencant par `#` est SAUTÉE. Sans ça, les deux gestes
        # naturels pour mettre une image de côté — la commenter, ou l'épingler
        # par digest — étaient des pièges : les deux rendaient un constat
        # permanent. Retirer la ligne reste possible ; la commenter garde la
        # trace de ce qu'on a écarté, et pourquoi.
        references = [ligne.strip()
                      for ligne in (self.oci_image_refs or "").splitlines()
                      if ligne.strip() and not ligne.strip().startswith("#")]
        if not references:
            # 🔴 Rien à mesurer n'est pas une bonne nouvelle. Un contrôle qui
            # rend « en ligne » faute de matière est exactement le vert faux
            # d'un service jamais sondé, et il se pose ici en une ligne vide.
            return ("degraded", None, None, ops._(
                "This check has no image to measure: nothing is known about "
                "the publishing chain."))
        if int(self.oci_max_age_days or 0) < 1:
            # ⚠️ Pas de plafond, pas de verdict. La version d'avant retombait
            # sur UN jour, et une chaîne hebdomadaire parfaitement saine se
            # lisait « en retard » dès qu'un opérateur vidait le champ.
            return ("degraded", None, None, ops._(
                "This check has no age limit set: nothing can be concluded "
                "about the publishing chain."))

        maintenant = fields.Datetime.now()
        age_max = int(self.oci_max_age_days)
        import requests  # noqa: PLC0415

        lues, griefs, latences = [], [], []
        for reference in references:
            depart = _t.monotonic()
            lue, grief = None, None
            # ⚠️ Une référence mal écrite est refusée AVANT le réseau, et elle
            # ne se rejoue pas : trois tentatives et une seconde de sommeil ne
            # feront jamais d'une ligne non-`ghcr.io` une adresse lisible.
            try:
                oci_registre.decouper_reference(reference)
            except oci_registre.ImageIllisible as exc:
                griefs.append("%s : %s" % (reference, exc))
                latences.append(int((_t.monotonic() - depart) * 1000))
                continue
            # ⚠️ Trois tentatives par référence, et seulement sur celles qui
            # ÉCHOUENT : un hoquet du registre ne vaut pas un constat, et une
            # référence qui tombe trois fois en une seconde n'est pas un hoquet.
            for tentative in range(3):
                if tentative:
                    _t.sleep(0.5)
                try:
                    lue = oci_registre.lire_image_publiee(requests, reference)
                    grief = None
                    break
                except oci_registre.ImageIllisible as exc:
                    grief = "%s : %s" % (reference, exc)
                except requests.RequestException as exc:
                    grief = "%s : %s" % (reference, str(exc)[:200])
                except Exception as exc:  # noqa: BLE001 — une sonde ne casse pas le cron
                    _logger.exception(
                        "Sonde d'image publiée : levée inattendue sur %s", reference)
                    grief = "%s : %s — %s" % (
                        reference, type(exc).__name__, str(exc)[:200])
            if lue is not None:
                lues.append(lue)
            if grief:
                griefs.append(grief)
            latences.append(int((_t.monotonic() - depart) * 1000))

        # 🔴 La latence rapportée est celle de la lecture la PLUS LENTE, jamais
        # leur somme. `_est_lent` compare ce champ au seuil du module (5 s par
        # défaut) : une somme de douze requêtes le franchirait sans qu'aucune
        # lecture soit lente, et le courriel « service lent » partirait pour
        # rien. C'est le même défaut que celui qui a été corrigé
        # sur le canari de l'agent, qui mettait l'ÂGE de son relevé dans ce
        # champ : un courriel par passe du cron.
        #
        # ⚠️ Jamais zéro : l'ancre de la cadence cherche un temps de réponse
        # STRICTEMENT positif, et une mesure arrondie à 0 ms ne serait plus
        # jamais retrouvée — la sonde répéterait pour toujours.
        ms = max(latences or [0]) or 1

        lignes, retards, avenir = [], [], []
        for lue in lues:
            cree = lue["created"]
            lue["age"] = (maintenant - cree).total_seconds() / 86400.0
            lignes.append(ops._(
                "%(image)s: built %(date)s UTC, %(age)s days ago, revision "
                "%(revision)s",
                image=lue["reference"], date=cree.strftime("%Y-%m-%d %H:%M"),
                age=round(lue["age"], 1),
                revision=(lue["revision"] or "?")[:12]))
            if lue["age"] < 0:
                # ⚠️ Une date de construction dans l'avenir ne se lit NI comme
                # fraîche (une image morte le resterait jusqu'à ce que l'horloge
                # rattrape) NI comme « en retard » : « il y a -0,0 jours, la
                # chaîne est en retard » est une phrase absurde, et un opérateur
                # qui la lit cherche au mauvais endroit.
                avenir.append(lignes[-1])
            elif lue["age"] > age_max:
                # ⚠️ La ligne de CETTE image, pas une recherche de son dict dans
                # une liste : deux images identiquement datées se compareraient
                # égales et la plus ancienne serait nommée deux fois.
                retards.append(lignes[-1])

        # 🔴 La TENTATIVE se consigne même quand rien n'a pu être lu : c'est
        # elle qui freine la cadence, et un frein accroché au succès laisse la
        # sonde marteler le registre dans les seuls états qu'elle sert à voir.
        vals = {"oci_last_attempt_at": maintenant}
        if lues or griefs:
            # ⚠️ Ce qu'on a pu lire s'écrit TOUJOURS, même si la liste n'a été
            # lue qu'à moitié : sans ça, une seule référence devenue illisible
            # — renommée, passée en privé, épinglée par digest — laissait
            # `oci_detail` vide pour toujours et l'opérateur sans rien à lire.
            vals["oci_detail"] = "\n".join(
                lignes + [ops._("unread: %(griefs)s", griefs=g) for g in griefs])
        if lues:
            if not griefs:
                # ⚠️ Les deux dates de repli ne viennent que d'un relevé
                # COMPLET : le minimum d'un sous-ensemble est plus RÉCENT que
                # celui de la liste, donc un repli nourri d'une lecture
                # partielle se lirait plus frais que la réalité.
                vals["oci_last_read_at"] = maintenant
                vals["oci_last_built_at"] = min(lue["created"] for lue in lues)
        self._oci_consigner(vals)

        if retards:
            # ⚠️ Le plafond est annoncé AVANT la liste : le constat est tronqué
            # à 500 caractères, et au-delà de cinq images en retard la queue
            # « (limit 8 days) » tombait — or c'est elle qui donne la mesure.
            return ("down", ms, None, ops._(
                "The publishing chain is late (limit %(limit)s days): "
                "%(stale)s", limit=age_max, stale="; ".join(retards))[:500])
        if avenir:
            return ("down", ms, None, ops._(
                "An image declares a build date in the FUTURE, so its age "
                "cannot be trusted: %(images)s",
                images="; ".join(avenir))[:500])
        if griefs:
            return self._verdict_registre_illisible(
                griefs, bool(lues), maintenant, age_max, ms, ops)
        return ("up", ms, None, False)

    def _oci_consigner(self, vals):
        """Écrire ce que le registre a dit, sans pouvoir tuer la passe.

        🔴 C'est la première écriture d'une sonde sur sa propre ligne
        `hosting.service` à l'intérieur de la passe de santé. Une écriture
        concurrente commitée sur la même fiche — le bouton « Vérifier
        maintenant » pressé pendant la passe, le silence posé au début et levé à
        la fin de chaque mise à jour — lèverait une erreur de sérialisation ICI, hors
        du filet de `_sante_enregistrer_avec_reprise` : la passe ENTIÈRE
        mourrait, pour toutes les fiches du parc. C'est la famille des passes
        perdues par dizaines au rythme des mises à jour.

        ⚠️ Un point de sauvegarde, et non un simple `except` : une erreur
        Postgres laisse la transaction AVORTÉE, et tout ce qui suivrait
        échouerait aussi. Le point de sauvegarde la ramène à l'état d'avant
        l'écriture, et la mesure, elle, s'écrit quand même.
        """
        self.ensure_one()
        try:
            with self.env.cr.savepoint():
                self.sudo().write(vals)
        except PG_CONCURRENCY_EXCEPTIONS_TO_RETRY as exc:
            _logger.warning(
                "Sonde d'image publiée : relevé non consigné sur %s "
                "(écriture concurrente) : %s", self.name, exc)

    def _verdict_registre_illisible(self, griefs, partielle, maintenant,
                                    age_max, ms, ops):
        """Que dire quand le registre ne se lit pas ?

        🔴 Les voies de cette méthode décident si un silence se lit vert. Aucune
        ne rend ``up``, et deux choses s'y jouent.

        **Une liste lue à moitié ne se juge pas sur une valeur gelée.** La
        version d'avant se repliait sur le dernier relevé complet même quand
        deux images venaient d'être lues et étaient fraîches : une référence
        devenue illisible pour de bon faisait donc partir une alerte « chaîne en
        retard » sur une chaîne qui publiait, puis laissait la fiche rouge
        indéfiniment. C'est le désarmement du témoin, et c'est pire que son
        absence. Ce qu'on a lu est donc jugé d'abord (plus haut), et ici une
        lecture partielle vaut ``degraded`` : on ne peut pas répondre de la
        liste, et une référence qui ne se lit jamais est un vrai défaut de
        configuration — pas une bonne nouvelle, pas une panne de la chaîne.

        **L'ignorance TOTALE est chronométrée deux fois.** Sur l'âge de la
        construction qu'on connaît, et sur l'âge de cette connaissance : sans la
        seconde, un registre muet une semaine se lisait « on ne sait pas »
        pendant toute cette semaine, un statut qui n'alerte pas et ne compte pas
        dans la disponibilité. L'angle mort aurait changé de place.
        """
        self.ensure_one()
        motifs = " ; ".join(griefs)
        if partielle:
            return ("degraded", ms, None, ops._(
                "Part of the list cannot be read, so the publishing chain "
                "cannot be vouched for: %(griefs)s", griefs=motifs)[:500])
        if not self.oci_last_read_at or not self.oci_last_built_at:
            # Jamais lu une seule fois : aucun relevé sur quoi se replier. Un
            # témoin qui n'a jamais rien mesuré doit crier, pas se taire en
            # attendant d'y arriver.
            return ("degraded", ms, None, ops._(
                "The registry has never been read for this check, so nothing "
                "is known about the publishing chain: %(griefs)s",
                griefs=motifs)[:500])
        age_connu = (maintenant - self.oci_last_built_at).total_seconds() / 86400.0
        if not 0 <= age_connu <= age_max:
            return ("down", ms, None, ops._(
                "The registry cannot be read, and the OLDEST build we know of "
                "is %(age)s days old (limit %(limit)s): %(griefs)s",
                age=round(age_connu, 1), limit=age_max, griefs=motifs)[:500])
        heures_muet = (maintenant - self.oci_last_read_at).total_seconds() / 3600.0
        if not 0 <= heures_muet <= AGE_MAX_LECTURE_H:
            return ("degraded", ms, None, ops._(
                "The registry has not been fully read for %(hours)s hours, so "
                "nothing recent is known about the publishing chain: "
                "%(griefs)s", hours=round(heures_muet, 1), griefs=motifs)[:500])
        # Le registre bafouille et ce qu'on détient est encore frais : on ne
        # sait rien de neuf. ``unknown`` n'alerte pas et ne compte pas dans la
        # disponibilité — un hoquet du registre ne vaut pas une panne de la
        # chaîne, et il ne dure pas : au-delà du plafond de lecture, la voie
        # précédente crie.
        return ("unknown", ms, None, ops._(
            "The registry cannot be read right now, so nothing new is known: "
            "%(griefs)s", griefs=motifs)[:500])

    # ------------------------------------------------------------
    # Le contrôle quotidien des avis de modification de rendez-vous
    # ------------------------------------------------------------

    watchdog_project_id = fields.Many2one(
        comodel_name="project.project",
        string="Findings project",
        help="Where this service opens a task when a check finds a gap. "
             "When empty, the check alerts as usual and opens nothing: a "
             "task that lands in a project picked at random is a task "
             "nobody reads.",
    )

    def _bf_ouvrir_tache_de_veille(self, cle, titre, corps):
        """Ouvrir UNE tâche par écart, et pas une par passage du cron.

        Le cron de santé bat à la minute. Un contrôle qui crée une tâche à
        chaque fois qu'il trouve quelque chose n'a pas produit un constat, il a
        produit un déni de service contre la personne qui lit les tâches.

        La déduplication se fait sur un marqueur inscrit dans le NOM, parce
        qu'il est lisible : quelqu'un qui tombe sur la tâche voit d'où elle
        vient, et quelqu'un qui cherche pourquoi il n'en reçoit plus la trouve
        du premier coup. Tant que la tâche est ouverte, la suivante ne naît pas.

        Rend la tâche (neuve ou déjà là), ou un recordset vide quand aucun
        projet n'est désigné.
        """
        self.ensure_one()
        if not self.watchdog_project_id:
            _logger.info(
                "Service %s : écart constaté (%s) mais aucun projet de "
                "constats n'est désigné, aucune tâche ouverte.", self.name, cle,
            )
            return self.env["project.task"].browse()
        marqueur = "[veille:%s]" % cle
        Task = self.env["project.task"].sudo()
        existante = Task.search([
            ("project_id", "=", self.watchdog_project_id.id),
            ("name", "like", marqueur),
            ("state", "not in", ("1_done", "1_canceled")),
        ], limit=1)
        if existante:
            existante.message_post(body=corps)
            return existante
        return Task.create({
            "name": "%s %s" % (marqueur, titre),
            "project_id": self.watchdog_project_id.id,
            "description": corps,
        })

    def _do_calendar_notices_check(self, force=False):
        """Tout ce qui devait partir aux invités est-il bien parti ?

        Même contrat de retour que ``_do_health_check`` : (statut, ms, code
        HTTP, message d'erreur).

        🔴 **Deux moitiés, et il en faut deux.** La première lit le registre
        d'Odoo : reste-t-il une rencontre à venir dont la révision comptée
        dépasse la révision annoncée, depuis plus longtemps que le délai de
        grâce. La seconde relit la copie de l'agenda distant et la compare à ce
        qu'Odoo croit en savoir.

        Sans la seconde, la sonde dépend de ce qu'elle juge. Le jour où le
        rapatriement s'arrête, Odoo n'apprend plus aucun changement, donc plus
        aucun avis n'est dû, donc le registre est vert, donc la sonde est
        verte, et personne n'est prévenu de rien. C'est exactement la panne
        qu'on guette, et la première moitié ne la voit pas.

        ⚠️ Cadence d'une journée. Le cron bat à la minute ; la seconde moitié
        sort vers Nextcloud. Entre deux vraies mesures on répète la dernière,
        ce qui laisse intact l'amortissement des battements du cron. ``force``
        court-circuite, et le bouton s'en sert : un bouton « vérifier
        maintenant » qui rend la mesure d'hier ment à celui qui le presse.
        """
        self.ensure_one()
        import time as _t

        debut = _t.monotonic()

        derniere = self.env["hosting.health.check"].search(
            [("service_id", "=", self.id)], order="check_date desc", limit=1)
        if not force and derniere and derniere.check_date:
            age = (fields.Datetime.now() - derniere.check_date).total_seconds()
            if age < CADENCE_AVIS_S:
                return (derniere.status, derniere.response_time_ms, None,
                        derniere.error_message or None)

        # Constats stockés sur la mesure, repris dans les alertes et la tâche de
        # veille : langue des opérateurs (société), pas celle de qui presse le bouton.
        ops = self._hosting_ops_env()
        Event = self.env["calendar.event"].sudo()
        if "bf_change_notice_due" not in Event._fields:
            return ("degraded", None, None,
                    ops._("bf_calendar_invite is not installed on this tenant: "
                          "nothing to check."))

        griefs = []
        statut = "up"

        # --- Moitié 1 : le registre d'Odoo ---------------------------------
        try:
            en_retard = Event._bf_notice_overdue()
        except Exception as e:  # noqa: BLE001 - une sonde ne casse pas le cron
            _logger.exception("Contrôle des avis : le registre a levé")
            return ("down", None, None,
                    ops._("The notice register raised: %(type)s: %(error)s",
                          type=type(e).__name__, error=str(e))[:500])
        if en_retard:
            statut = "degraded"
            # Hors des parenthèses de `_()` : l'extracteur y prendrait « ? » et « , ».
            liste = ", ".join(
                "%s (%s)" % (e.name or "?", e.start) for e in en_retard[:5]
            )
            griefs.append(ops._(
                "%(count)s upcoming meeting(s) carry a change that nobody "
                "announced: %(list)s.",
                count=len(en_retard), list=liste,
            ))

        # --- Moitié 2 : la copie distante, lue du dehors --------------------
        # 🔴 La garde d'abord : sans calendar_nextcloud_sync, `self.env[...]` lève
        # KeyError, et la sonde tombait au lieu de dire ce qu'elle n'a pas mesuré.
        if "nextcloud.calendar.sync.config" not in self.env:
            Config = configs = None
        else:
            Config = self.env["nextcloud.calendar.sync.config"].sudo()
            configs = Config.search([
                ("active", "=", True), ("backend_type", "=", "nextcloud"),
                ("sync_direction", "in", ("both", "nc_to_odoo")),
            ])
        if configs is None or not hasattr(Config, "bf_ecarts_non_rapatries"):
            griefs.append(ops._(
                "⚠️ The independent half was NOT measured: "
                "calendar_nextcloud_sync is missing or too old. An empty "
                "reading is not a green."
            ))
            statut = "degraded" if statut == "up" else statut
        else:
            for config in configs:
                releve = config.bf_ecarts_non_rapatries()
                if not releve.get("mesure"):
                    statut = "down"
                    erreur = releve.get("erreur") or ops._("unknown reason")
                    griefs.append(ops._(
                        "Calendar \"%(name)s\": unable to re-read the remote "
                        "copy (%(error)s). As long as we cannot look, we do "
                        "not know.",
                        name=config.display_name, error=erreur,
                    ))
                    continue
                ecarts = releve.get("ecarts") or []
                if ecarts:
                    statut = "down"
                    vus = releve.get("vus", 0)
                    griefs.append(ops._(
                        "Calendar \"%(name)s\": %(count)s meeting(s) moved in "
                        "Nextcloud without Odoo learning about it (out of "
                        "%(seen)s checked). The retrieval no longer does its "
                        "job, so no notice can go out.",
                        name=config.display_name, count=len(ecarts), seen=vus,
                    ))

        ms = int((_t.monotonic() - debut) * 1000)
        if statut == "up":
            return ("up", ms, None, None)

        detail = " ".join(griefs)[:500]
        # Markup : la tâche et son commentaire (message_post) gardent leurs
        # balises ; le nom du service et les constats sont échappés par le `%`.
        items = Markup("").join(Markup("<li>%s</li>") % g for g in griefs)
        corps = Markup(ops._(
            "<p>The daily check of service <b>%(name)s</b> found this:</p>"
            "<ul>%(items)s</ul>"
            "<p>This task will not be reopened while it is open; later "
            "passes are added to it as comments.</p>"
        )) % {"name": self.name, "items": items}
        self._bf_ouvrir_tache_de_veille(
            cle="avis-rdv:%s" % (self.code or self.id),
            titre=ops._("Appointment change notices were not sent"),
            corps=corps,
        )
        return (statut, ms, None, detail)

    def _sonder_porte_reveil(self):
        """Rend un message d'erreur si la route de réveil ne se comporte pas.

        Rend None quand tout va bien — c'est-à-dire quand un jeton invalide se
        fait refuser par un 403.
        """
        try:
            import requests  # noqa: PLC0415
        except ImportError:
            return None
        base = (self.env["ir.config_parameter"].sudo()
                .get_param("web.base.url", "") or "").rstrip("/")
        if not base:
            return None
        url = f"{base}/bf_softphone/pbx/v1/wake"
        # Le message devient l'erreur stockée de la mesure : langue des opérateurs.
        ops = self._hosting_ops_env()
        try:
            rep = requests.post(
                url,
                data={"token": "canari-jeton-invalide", "ext": "0000"},
                timeout=8,
                headers={"User-Agent": "Odoo-Hosting-Health-Check/1.0"},
            )
        except requests.RequestException as e:
            return ops._("Wake-up route unreachable (%(url)s): %(error)s.",
                         url=url, error=type(e).__name__)
        if rep.status_code == 404:
            return ops._("The wake-up route returns 404: it is no longer "
                         "mounted. The Odoo process has probably not reloaded "
                         "bf_softphone.")
        if rep.status_code < 400:
            return ops._("⚠️ The wake-up route ACCEPTED an invalid token "
                         "(HTTP %(code)s). The door is open.",
                         code=rep.status_code)
        if rep.status_code != 403:
            return ops._("The wake-up route returns %(code)s on an invalid "
                         "token, instead of the expected 403.",
                         code=rep.status_code)
        return None

    def _sous_silence(self):
        """Les alertes de ce service sont-elles suspendues en ce moment ?

        ⚠️ Lu par le chemin « hors ligne » ET par le chemin « lent ». Le second
        ne le consultait pas : un silence posé pour écouter une sonde neuve
        laissait partir un courriel de lenteur à chaque passe.
        """
        self.ensure_one()
        return bool(self.health_silence_until
                    and self.health_silence_until > fields.Datetime.now())

    def _est_lent(self, status, response_time_ms, seuil_ms):
        """Ce relevé mérite-t-il un courriel « service lent » ?

        Quatre conditions, et les deux dernières ont été ajoutées après la
        du 2026-11-12 :

        * le relevé est « up » et plus lent que le seuil — c'est la règle
          d'origine ;
        * ⚠️ La sonde MESURE une latence : une sonde par dépôt relit des champs
          stockés, et le canari y mettait l'ÂGE de son relevé le plus frais.
          À un cron par minute, ça fait un courriel par passe ;
        * ⚠️ Les alertes de ce service ne sont pas suspendues : ce chemin ne
          lisait pas `health_silence_until`, donc un silence posé pour écouter
          une sonde neuve laissait quand même partir le courriel.
        """
        self.ensure_one()
        return bool(status == "up"
                    and response_time_ms
                    and response_time_ms > seuil_ms
                    and self.health_kind not in SONDES_PAR_DEPOT
                    and not self._sous_silence())

    def _agent_age_max_min(self):
        """Âge au-delà duquel un relevé de l'agent ne dit plus rien (minutes).

        🔴 `int()` sur un paramètre système saisi à la main peut lever, et la
        passe de santé n'entoure PAS la sonde d'un try : une faute de frappe
        dans l'ICP aurait tué la passe ENTIÈRE, pour tous les
        services. Une valeur illisible retombe donc sur le défaut.
        """
        brut = self.env["ir.config_parameter"].sudo().get_param(
            "hosting.agent_max_age_min", "15")
        try:
            return max(int(brut), 2)
        except (TypeError, ValueError):
            _logger.warning(
                "hosting.agent_max_age_min illisible (%r) : 15 min par défaut", brut)
            return 15

    def _do_docker_check(self):
        """Juger un conteneur sur les faits que l'agent de l'hôte a déposés.

        Même contrat de retour que ``_do_health_check`` : (statut, ms, code
        HTTP, message d'erreur).

        🔴 **Pourquoi un dépôt et pas une requête.** Les dix-sept services
        visés n'ont ni
        URL publique, ni port publié, ni réseau Docker commun avec le conteneur
        Odoo : il n'y a rien à interroger. Et le conteneur Odoo n'a ni socket
        Docker ni clé SSH, par décision — un socket Docker dans Odoo
        ferait de n'importe quelle faille Odoo un root sur l'hôte, et
        ``docker inspect`` expose en plus l'environnement complet des
        conteneurs. L'hôte parle, le centre écoute.

        ⚠️ **Un dépôt périmé n'est pas une panne du service.** L'agent peut
        être mort, le cron de l'hôte arrêté, le réseau coupé : on ne sait plus
        rien, et « on ne sait pas » n'est ni vert ni rouge. Le statut est alors
        ``unknown`` — il n'alerte pas (une panne d'agent paierait une fois par
        conteneur pour une seule cause) et il ne compte pas dans la disponibilité. C'est
        la fiche canari ``container_agent`` qui crie, une fois.

        ⚠️ **« Le conteneur tourne » n'est pas « le service répond ».** Quand
        l'image ne déclare aucun HEALTHCHECK, le relevé ne prouve que la
        vivacité du processus. Le constat le dit, pour qu'un vert faible ne se
        lise pas comme un vert fort.
        """
        self.ensure_one()
        ops = self._hosting_ops_env()
        if not self.docker_container:
            return ("unknown", None, None, ops._(
                "This service has no container name: the agent has nothing to "
                "report about it."))
        if not self.agent_report_at:
            return ("unknown", None, None, ops._(
                "No reading from the container agent yet for %(container)s.",
                container=self.docker_container))
        age_max = self._agent_age_max_min()
        age = (fields.Datetime.now() - self.agent_report_at).total_seconds() / 60.0
        # ⚠️ Un âge NÉGATIF compte comme périmé, la même règle que le canari :
        # si l'horloge recule, un dépôt mort se lirait frais jusqu'à ce qu'elle
        # rattrape. Deux juges, une seule règle.
        if not 0 <= age <= age_max:
            return ("unknown", None, None, ops._(
                "The container agent has said nothing about %(container)s for "
                "%(age)s min (limit %(limit)s): nothing is known about this "
                "service right now.",
                container=self.docker_container,
                age=int(age), limit=age_max))
        if not self.agent_container_running:
            return ("down", None, None, ops._(
                "Container %(container)s is not running: %(detail)s",
                container=self.docker_container,
                detail=self.agent_detail or ops._("no detail")))
        if self.agent_container_health == "unhealthy":
            # 🔴 Le DÉTAIL d'abord, et ce n'est pas une question de style :
            # l'alerte ntfy coupe le constat à quatre-vingts caractères
            # (`error[:80]` dans `_send_ntfy_alert`), et c'est la seule alerte
            # qu'on lit sur un téléphone. Un compte placé après la phrase
            # n'arrivait jamais : l'opérateur apprenait qu'il faut regarder,
            # jamais quoi. depuis l'agent dépose un compte de différés
            # là-dedans pour les relais de courrier.
            return ("degraded", None, None, ops._(
                "%(detail)s. Container %(container)s is running but the "
                "agent's reading says unhealthy.",
                detail=self.agent_detail or ops._("no detail"),
                container=self.docker_container))
        if self.agent_container_health == "starting":
            return ("degraded", None, None, ops._(
                "Container %(container)s is starting.",
                container=self.docker_container))
        if self.agent_container_health == "none":
            # ⚠️ Ce constat affirmait « rien n'est connu de ce qu'il sert ».
            # C'est faux depuis pour un relais de courrier : l'agent y
            # lit la file et écrit son compte dans le détail. Un vert faible
            # doit dire sa faiblesse sans décréter une ignorance qu'il n'a plus.
            return ("up", None, None, ops._(
                "Container %(container)s is running. Its image declares no "
                "probe, so its reading says only this: %(detail)s",
                container=self.docker_container,
                detail=self.agent_detail or ops._("no detail")))
        return ("up", None, None, False)

    @api.model
    def _domaine_sonde_conteneur(self):
        """Les fiches que l'agent de conteneurs est censé couvrir."""
        return [
            ("health_kind", "=", "docker"),
            ("state", "=", "active"),
            ("health_exempt", "=", False),
        ]

    def _do_container_agent_check(self, services=None):
        """Le canari de l'agent : ses relevés sont-ils encore frais ?

        🔴 Sans lui, une panne de l'agent ferait passer dix-sept services à
        ``unknown`` en silence — l'angle mort reviendrait par la porte de la
        surveillance elle-même. Avec lui, la même panne paie une fois, et le
        message nomme la cause plutôt qu'un service.

        ⚠️ Il ne sonde pas l'agent, il lit l'âge de ce que l'agent a écrit :
        l'instrument ne vit pas dans l'objet mesuré. Un agent qui tourne sans
        rien envoyer est donc vu, comme un agent mort.
        """
        self.ensure_one()
        ops = self._hosting_ops_env()
        # ⚠️ `services` n'existe que pour les essais. Sans lui, la sonde lit
        # TOUTE la base : au banc, où aucune fiche n'est en `docker` (la
        # configuration du lot vit dans le script de pose), un essai passait en
        # ne mesurant rien, et les mêmes essais rougissaient en production où
        # dix-sept fiches réelles répondent. Le chemin de production ne passe
        # jamais l'argument.
        suivis = (services if services is not None
                  else self.search(self._domaine_sonde_conteneur()))
        if not suivis:
            # Pas « up » : il n'y a rien à surveiller, donc rien de mesuré.
            # Un vert ici serait la forme même du défaut que ce lot corrige.
            return ("unknown", None, None, ops._(
                "No service is probed through the container agent yet."))
        age_max = self._agent_age_max_min()
        maintenant = fields.Datetime.now()
        # ⚠️ Un âge NÉGATIF compte comme muet : si l'horloge recule, un dépôt
        # mort se lirait frais jusqu'à ce qu'elle rattrape. On n'accepte qu'un
        # âge dans [0, age_max].
        def muet(r):
            if not r.agent_report_at:
                return True
            age = (maintenant - r.agent_report_at).total_seconds() / 60.0
            return not 0 <= age <= age_max

        muets = suivis.filtered(muet)
        if not muets:
            # 🔴 Pas de millisecondes : ce que la sonde connaît est un ÂGE, pas
            # un temps de réponse. L'y mettre faisait partir un courriel
            # « service lent » à chaque passe du cron (~1 400 par jour).
            return ("up", None, None, False)
        if len(muets) == len(suivis):
            return ("down", None, None, ops._(
                "The container agent has reported nothing for any of the "
                "%(count)s services it covers in the last %(limit)s min.",
                count=len(suivis), limit=age_max))
        # ⚠️ `filter(None, ...)` : un service en sonde de conteneur SANS nom
        # de conteneur existe (fiche mal réglée), et `join` sur un False lève.
        # La sonde ne doit pas tomber sur le défaut qu'elle est là pour dire.
        noms = ", ".join(filter(None, muets[:5].mapped("docker_container")))
        return ("degraded", None, None, ops._(
            "%(muets)s of the %(count)s services covered by the container "
            "agent have no fresh reading: %(list)s",
            muets=len(muets), count=len(suivis), list=noms))

    @api.model
    def _domaine_sonde_active(self):
        """Les services que la passe de santé doit éprouver.

        ⚠️ Un contrôle non-HTTP n'a pas d'URL à interroger : sans l'alternative,
        la sonde du réveil, celle des avis et celles de conteneurs seraient
        filtrées hors de la boucle et ne tourneraient jamais — en silence.

        ⚠️ `health_exempt` écarte ce qu'aucune sonde ne peut éprouver (un
        fournisseur externe, une chaîne sans conteneur). Sans ce filtre, le cron
        fabriquerait des relevés « on ne sait pas » à la minute pour des fiches
        dont on sait déjà qu'elles ne mesurent rien.
        """
        return [
            ("state", "=", "active"),
            ("health_exempt", "=", False),
            "|", ("server_url", "!=", False), ("health_kind", "!=", "http"),
        ]

    @api.model
    def _cron_health_check(self):
        """Vérifier la santé de tous les services actifs avec URL.

        ⚠️ Commite service par service (voir _sante_enregistrer_avec_reprise) :
        à ne pas appeler au milieu d'une transaction qu'on voudrait annuler.
        """
        try:
            import requests
        except ImportError:
            _logger.warning("Bibliothèque requests non installée, vérifications de santé ignorées")
            return

        services = self.search(self._domaine_sonde_active())

        response_time_threshold = int(
            self.env["ir.config_parameter"]
            .sudo()
            .get_param("hosting.response_time_threshold_ms", "5000")
        )
        retry_count = int(
            self.env["ir.config_parameter"]
            .sudo()
            .get_param("hosting.health_alert_threshold", "3")
        )
        retry_delay = 10.0 / max(retry_count, 2)  # spread retries within 10s
        # Cross-cycle flap dampening: only page once a failure has persisted
        # across this many consecutive cron cycles. Defends against transient
        # bursts (e.g. a mailing-blast open/click tracking storm that briefly
        # exhausts the DB pool and returns 500s for a few seconds).
        min_consecutive = max(int(
            self.env["ir.config_parameter"]
            .sudo()
            .get_param("hosting.health_alert_min_consecutive", "2")
        ), 1)

        services_now_down = []
        services_recovered = []
        services_slow = []
        # Messages d'erreur stockés sur les mesures : langue des opérateurs.
        ops = self._hosting_ops_env()

        def _sonder(service):
            """Éprouver CE service, sans jamais pouvoir emporter la passe.

            🔴 **Pourquoi ce filet.** Une sonde qui lève fait mourir la passe
            ENTIÈRE : aucun relevé n'est plus écrit pour aucun des
            services, `ir.cron` avance son `nextcall` dans un
            curseur séparé, et la minute suivante rejoue le même échec. Rien
            n'alerte avant que la couverture ne tombe à « sans relevé », trente
            jours plus tard. Autrement dit, le défaut d'UNE sonde rétablit
            l'angle mort des services sans relevé pour tout le parc. Un
            `created` mal formé dans un blob de registre que nous ne contrôlons
            pas suffisait à le déclencher.

            ⚠️ Ce qu'il attrape et ce qu'il n'attrape pas : toute levée de
            logique (une valeur d'un tiers mal typée, une clé absente, un
            calcul impossible) devient un relevé « on ne sait pas » et la passe
            continue. Une erreur **Postgres**, elle, laisse la transaction
            avortée et le `_sante_valider()` qui suit échouera quand même : une
            sonde qui écrit en base doit se protéger par un point de sauvegarde
            chez elle, comme le fait `_oci_consigner`.
            """
            try:
                return _aiguiller(service)
            except Exception as exc:  # noqa: BLE001 — une sonde ne casse pas la passe
                _logger.exception(
                    "Sonde de %s (%s) : levée inattendue, service porté à "
                    "« on ne sait pas »", service.name, service.health_kind)
                return ("unknown", None, None,
                        ops._("The probe itself raised: %(type)s — %(error)s",
                              type=type(exc).__name__,
                              error=str(exc))[:500])

        def _aiguiller(service):
            """Aiguiller vers le contrôle qui convient à CE service.

            ⚠️ Défini une fois et réutilisé par la reprise plus bas : deux
            aiguillages recopiés divergeraient, et la reprise finirait par
            éprouver autre chose que la première tentative — donc par
            « confirmer » une panne qu'elle n'a pas mesurée.
            """
            if service.health_kind == "softphone_wake":
                return service._do_softphone_wake_check()
            if service.health_kind == "calendar_notices":
                return service._do_calendar_notices_check()
            if service.health_kind == "docker":
                return service._do_docker_check()
            if service.health_kind == "container_agent":
                return service._do_container_agent_check()
            if service.health_kind == "oci_image":
                return service._do_oci_image_check()
            codes = set(service.accepted_http_code_ids.mapped("code"))
            return self._do_health_check(
                requests, service.server_url, codes or None, env=ops,
            )

        for service in services:
            status, response_time_ms, http_code, error_message = _sonder(service)

            # On failure, do rapid retries to confirm it's a real outage.
            # ⚠️ Sauf pour une sonde par dépôt : la reprise relit les MÊMES
            # champs stockés, donc elle ne confirme rien par construction, et
            # elle coûte 6,7 s par fiche. Dix-sept conteneurs arrêtés =
            # ~113 s de sommeil dans un cron qui bat à la minute.
            if (status in ("down", "timeout", "degraded")
                    and service.health_kind not in SONDES_SANS_REPRISE):
                confirmed_down = True
                for attempt in range(1, retry_count):
                    time.sleep(retry_delay)
                    r_status, r_time, r_code, r_err = _sonder(service)
                    if r_status == "up":
                        _logger.info(
                            "Service %s : échec initial mais retry %d/%d réussi, faux positif évité",
                            service.name, attempt, retry_count - 1,
                        )
                        confirmed_down = False
                        # Use the successful retry result
                        status, response_time_ms, http_code, error_message = r_status, r_time, r_code, r_err
                        break

                if confirmed_down:
                    _logger.warning(
                        "Service %s confirmé hors ligne après %d vérifications en ≤10s",
                        service.name, retry_count,
                    )

            # 🔴 Une transaction PAR SERVICE, plus une seule pour la passe.
            # La passe dure près d'une minute et Odoo travaille en REPEATABLE
            # READ : l'instantané date de la première requête. Toute écriture
            # commitée entre-temps sur une fiche de service (le silence posé au
            # début et levé à la fin de chaque mise à jour, surtout) faisait échouer l'UPDATE
            # final de last_health_check, et la passe ENTIÈRE était annulée.
            # Mesuré en production : des passes perdues par dizaines au rythme des
            # mises à jour, avec leurs constats « hors ligne ».
            # On clôt d'abord la transaction de la sonde (une tâche de veille
            # qu'elle aurait ouverte est gardée), puis la mesure s'écrit dans une
            # transaction de quelques millisecondes, rejouée si elle est heurtée.
            self._sante_valider()
            bascule = self._sante_enregistrer_avec_reprise(
                service,
                (status, response_time_ms, http_code, error_message),
                min_consecutive,
            )
            if bascule == "down":
                services_now_down.append({
                    "service": service,
                    "status": status,
                    "error": error_message,
                })
            elif bascule == "recovered":
                services_recovered.append({
                    "service": service,
                    "response_time_ms": response_time_ms,
                })

            if service._est_lent(status, response_time_ms,
                                 response_time_threshold):
                services_slow.append({
                    "service": service,
                    "response_time_ms": response_time_ms,
                    "threshold_ms": response_time_threshold,
                })

        self._sante_envoyer_alertes(services_now_down, services_recovered, services_slow)

    def _sante_envoyer_alertes(self, services_now_down, services_recovered, services_slow):
        """Les alertes d'une passe de santé (sortie du cron pour l'éprouver)."""
        if self._is_in_maintenance_window():
            if services_now_down:
                _logger.info(
                    "Fenêtre de maintenance : alerte HORS LIGNE supprimée pour %d service(s)",
                    len(services_now_down),
                )
            if services_recovered:
                _logger.info(
                    "Fenêtre de maintenance : alerte RÉTABLI supprimée pour %d service(s)",
                    len(services_recovered),
                )
            if services_slow:
                _logger.info(
                    "Fenêtre de maintenance : alerte LENT supprimée pour %d service(s)",
                    len(services_slow),
                )
        else:
            # Le rétabli part AVANT la panne. Les deux avis portent la
            # même séquence ntfy et le dernier reste seul affiché : c'est la panne,
            # avec son erreur, qui doit rester.
            if services_recovered:
                self._send_health_alert_email(services_recovered, alert_type="recovered")
                self._send_ntfy_alert(services_recovered, alert_type="recovered")

            if services_now_down:
                self._send_health_alert_email(services_now_down, alert_type="down")
                self._send_ntfy_alert(services_now_down, alert_type="down")

            if services_slow:
                self._send_health_alert_email(services_slow, alert_type="slow")

    def _sante_valider(self):
        """Commiter la transaction en cours.

        Sous les essais d'Odoo, commit et rollback sont interdits sur le curseur
        du test : on se contente alors d'un flush.
        """
        if getattr(threading.current_thread(), "testing", False):
            self.env.flush_all()
        else:
            self.env.cr.commit()

    def _sante_enregistrer(self, service, mesure, min_consecutive):
        """Écrire UNE mesure et décider de la bascule d'alerte de son service.

        Rend « down » quand la panne devient confirmée, « recovered » quand une
        panne signalée se résorbe, sinon None. L'envoi des alertes reste à
        l'appelant, en fin de passe.
        """
        status, response_time_ms, http_code, error_message = mesure
        check_vals = {"service_id": service.id, "status": status}
        if response_time_ms is not None:
            check_vals["response_time_ms"] = response_time_ms
        if http_code is not None:
            check_vals["http_status_code"] = http_code
        if error_message:
            check_vals["error_message"] = error_message
        # Une sonde par dépôt dit de quel relevé de l'agent vient son verdict :
        # c'est ce qui permet, plus bas, de compter des relevés et non des
        # contrôles. Sans relevé (le canari, un dépôt jamais reçu),
        # rien à dire : la fenêtre compte alors des contrôles, comme avant.
        releve = (service.health_kind in SONDES_PAR_DEPOT
                  and service.agent_report_at) or False
        if releve:
            check_vals["agent_report_at"] = releve
        self.env["hosting.health.check"].create(check_vals)

        # Alert logic — flap dampening across cron cycles. Only raise an
        # alert once the failure has persisted for ``min_consecutive``
        # consecutive checks (default 2). A transient blip recovers within
        # one cycle and never pages; a real sustained outage still alerts
        # within ~N cycles. The check created just above is the newest row,
        # so it counts toward the window.
        silence = service._sous_silence()
        if status in ("down", "timeout", "degraded") and silence:
            _logger.info(
                "Service %s : %s pendant un silence d'alerte (jusqu'à %s UTC), pas d'alerte",
                service.name, status, service.health_silence_until,
            )
        elif status in ("down", "timeout", "degraded"):
            if not service.health_alert_active:
                # ⚠️ Les relevés `unknown` sortent de la fenêtre : ils ne
                # mesurent rien, donc ils ne peuvent ni confirmer ni démentir
                # une panne. Les garder dedans ferait alerter au PREMIER
                # vrai défaut suivant un silence de l'agent, et
                # l'amortissement des battements ne vaudrait plus rien.
                # ⚠️ Et BORNÉE : écarter les `unknown` sans borne de temps
                # laissait un `degraded` d'il y a trois semaines « confirmer »
                # le premier défaut qui suit un long silence de l'agent. Le
                # cron bat à la minute : une heure est large.
                domaine = [
                    ("service_id", "=", service.id),
                    ("status", "!=", "unknown"),
                    # ⚠️ Une heure borne large pour un cron à la MINUTE
                    # (le cron en base, pas les 30 min du XML) : jusqu'à
                    # soixante relevés dans la fenêtre. Si ce cron repassait
                    # un jour aux 30 minutes, cette borne ferait taire les
                    # alertes — elle se relit avec la cadence.
                    ("check_date", ">=", fields.Datetime.now() - timedelta(hours=1)),
                ]
                if releve:
                    # 🔴 Compter des RELEVÉS, pas des contrôles. L'agent relève
                    # aux cinq minutes, le cron juge à la minute : deux
                    # contrôles de suite relisent le plus souvent le même
                    # relevé, et « deux contrôles non verts » ne confirmait
                    # rien. Un seul relevé « unhealthy », sain au relevé
                    # suivant, pouvait être relu par trois contrôles et faire
                    # partir une alerte.
                    # On remonte la série non verte jusqu'au dernier vert, et on
                    # y compte les relevés distincts. Les contrôles d'avant ce
                    # champ (vides) ne comptent pas et ne coupent pas la série.
                    serie = self.env["hosting.health.check"].search(
                        domaine, order="check_date desc, id desc",
                        limit=SERIE_DEPOT_MAX)
                    releves = set()
                    for r in serie:
                        if r.status == "up":
                            break
                        if r.agent_report_at:
                            releves.add(r.agent_report_at)
                    sustained = len(releves) >= min_consecutive
                else:
                    recent = self.env["hosting.health.check"].search(
                        domaine, order="check_date desc, id desc",
                        limit=min_consecutive,
                    )
                    sustained = (
                        len(recent) >= min_consecutive
                        and all(r.status != "up" for r in recent)
                    )
                if sustained:
                    service.write({"health_alert_active": True})
                    return "down"
        elif status == "up" and service.health_alert_active:
            service.write({"health_alert_active": False})
            return "recovered"
        return None

    def _sante_enregistrer_avec_reprise(self, service, mesure, min_consecutive):
        """Écrire une mesure dans sa propre transaction, rejouée si elle est heurtée.

        ⚠️ Rejouer exige un ROLLBACK complet, pas un retour au point de
        sauvegarde : en REPEATABLE READ, l'instantané appartient à la
        transaction, et la même écriture se heurterait à la même ligne à chaque
        reprise. Le point de sauvegarde ne sert qu'aux essais, où le rollback
        est interdit. Seule la mesure est rejouée, jamais la sonde.

        Une mesure qui échoue à chaque tentative est abandonnée SEULE : la
        passe continue pour les autres services, et celui-ci sera mesuré au
        passage suivant, une minute plus tard. Rend la bascule d'alerte
        (voir _sante_enregistrer), ou None si la mesure est perdue.
        """
        en_essai = getattr(threading.current_thread(), "testing", False)
        for tentative in range(1, SANTE_TENTATIVES + 1):
            try:
                with self.env.cr.savepoint():
                    bascule = self._sante_enregistrer(service, mesure, min_consecutive)
                self._sante_valider()
                return bascule
            except PG_CONCURRENCY_EXCEPTIONS_TO_RETRY as e:
                if not en_essai:
                    self.env.cr.rollback()
                if tentative == SANTE_TENTATIVES:
                    _logger.warning(
                        "Service %s : mesure abandonnée après %d tentatives heurtées (%s), "
                        "reprise au passage suivant",
                        service.name, tentative, type(e).__name__,
                    )
                    return None
                _logger.info(
                    "Service %s : écriture concurrente sur la fiche (%s), tentative %d/%d",
                    service.name, type(e).__name__, tentative + 1, SANTE_TENTATIVES,
                )
                time.sleep(0.2 * tentative)
        return None

    def _ntfy_priorite_panne(self):
        """Priorité ntfy effective d'une panne de ce service.

        ``auto`` : urgente en production, discrète partout ailleurs. Rend
        ``none`` quand la panne ne doit rien pousser du tout.
        """
        self.ensure_one()
        choix = self.health_ntfy_priority or "auto"
        if choix == "auto":
            return "urgent" if self.environment == "production" else "low"
        return choix

    def _send_ntfy_alert(self, services_list, alert_type="down"):
        """Envoyer une notification push via ntfy pour les événements de santé.

        La priorité est la plus haute des services du lot (voir
        ``_ntfy_priorite_panne``) : un lot qui mêle la prod et le banc sonne
        pour la prod, un lot de banc seul reste discret. Les services en
        ``none`` sortent du lot ; un lot vide ne pousse rien.

        Args:
            services_list: Liste de dicts avec les informations de service
            alert_type: "down" ou "recovered"
        """
        services_list = [
            item for item in services_list
            if item["service"]._ntfy_priorite_panne() != "none"
        ]
        if not services_list:
            return
        rang = max(NTFY_RANG[item["service"]._ntfy_priorite_panne()]
                   for item in services_list)
        # Alerte aux opérateurs : langue de la société (titre, corps, libellés d'état
        # lus dans le même env épinglé).
        ops = self._hosting_ops_env()
        etats = dict(self._fields["last_health_status"]._description_selection(ops))
        sans_client = ops._("N/A")
        count = len(services_list)
        if alert_type == "down":
            title = ops._("ALERT: %(count)s service(s) offline", count=count)
            priority = NTFY_PRIORITES[rang]
            tags = "rotating_light"
            lines = []
            for item in services_list:
                svc = item["service"]
                cle = item.get("status", "down")
                status = (etats.get(cle) or cle).upper()
                error = item.get("error") or ""
                line = f"- {svc.name} ({svc.partner_id.name or sans_client}) [{status}]"
                if error:
                    line += f" : {error[:80]}"
                lines.append(line)
        elif alert_type == "recovered":
            title = ops._("RECOVERED: %(count)s service(s) back online", count=count)
            # Un retour ne sonne jamais plus fort que sa panne, ni plus fort
            # qu'avant (« default » pour une panne urgente ou haute).
            priority = NTFY_PRIORITES[min(rang, NTFY_RANG["default"])]
            tags = "white_check_mark"
            lines = []
            for item in services_list:
                svc = item["service"]
                rt = item.get("response_time_ms", 0)
                lines.append(f"- {svc.name} ({svc.partner_id.name or sans_client}) [{rt}ms]")
        else:
            return

        encore = self._ntfy_encore_hors_ligne(services_list)
        if encore:
            lines += self._ntfy_lignes_encore_hors_ligne(encore, ops, sans_client)
            # L'avis REMPLACE le précédent au téléphone : ni un retour partiel ni
            # une panne moins grave ne doit faire taire une panne qui dure, ni la
            # cacher sous son titre.
            rang_encore = max(NTFY_RANG[s._ntfy_priorite_panne()] for s in encore)
            priority = NTFY_PRIORITES[max(NTFY_RANG[priority], rang_encore)]
            title = ops._("%(title)s, %(count)s still offline",
                          title=title, count=len(encore))
        self.env["hosting.ntfy"].send(
            title=title,
            body="\n".join(lines),
            priority=priority,
            tags=tags,
            sequence=re.sub(r"[^-_A-Za-z0-9]", "-", "%s-%s" % (
                NTFY_SEQUENCE_SANTE, self.env.cr.dbname))[:64],
        )

    def _ntfy_encore_hors_ligne(self, services_list):
        """Les services en alerte, encore sondés, HORS du lot.

        L'avis remplace le précédent au téléphone : sans eux, un rétabli
        partiel, ou une seconde panne, effacerait une panne qui dure. Un service
        sorti de la sonde (déconnecté, exempté) garde son drapeau d'alerte, que
        plus rien ne remet : il n'est pas listé.
        """
        lot = [item["service"].id for item in services_list]
        return self.env["hosting.service"].sudo().search(
            self._domaine_sonde_active() + [
                ("health_alert_active", "=", True), ("id", "not in", lot)],
            order="name").filtered(lambda s: s._ntfy_priorite_panne() != "none")

    def _ntfy_lignes_encore_hors_ligne(self, encore, ops, sans_client):
        lignes = ["", ops._("Still offline:")]
        lignes += [f"- {svc.name} ({svc.partner_id.name or sans_client})"
                   for svc in encore[:NTFY_ENCORE_MAX]]
        if len(encore) > NTFY_ENCORE_MAX:
            lignes.append(f"+ {len(encore) - NTFY_ENCORE_MAX}")
        return lignes

    def _send_health_alert_email(self, services_list, alert_type="down"):
        """Envoyer un courriel d'alerte pour les événements de santé.

        Args:
            services_list: Liste de dicts avec les informations de service
            alert_type: "down", "recovered" ou "slow"
        """
        from . import hosting_email_template as email_tpl

        alert_email = (
            self.env["ir.config_parameter"]
            .sudo()
            .get_param("hosting.health_alert_email", "")
        )

        if not alert_email:
            _logger.warning(
                "Aucun courriel d'alerte de santé configuré. Définir 'hosting.health_alert_email' "
                "dans les paramètres système pour recevoir les alertes."
            )
            return

        # Destinataire = l'adresse des opérateurs (paramètre système) : langue de la
        # société. Tout le courriel s'écrit dans cet env, aides du gabarit comprises
        # (elles traduisent leur pied par `company.env`).
        ops = self._hosting_ops_env()
        n = len(services_list)
        if alert_type == "down" and all(
                (item.get("status") or "down").lower() == "degraded"
                for item in services_list):
            # ⚠️ Un service qui tourne mais se dit mal en point n'est pas
            # « hors ligne ». Le titre le disait quand même, et un service
            # « DÉGRADÉ » arrivait sous « ALERTE : 1 service(s) d'hébergement
            # hors ligne ». Un seul vrai hors ligne dans la liste
            # garde le titre fort.
            subject = ops._("ALERT: %(count)s hosting service(s) degraded", count=n)
            title = ops._("Service alert")
            description = ops._(
                "The following <strong>%(count)s</strong> service(s) are running "
                "but <strong>DEGRADED</strong>:", count=n)
            headers = [ops._("Service"), ops._("Client"), ops._("URL"),
                       ops._("State"), ops._("Error")]
        elif alert_type == "down":
            subject = ops._("ALERT: %(count)s hosting service(s) offline", count=n)
            title = ops._("Service alert")
            description = ops._(
                "The following <strong>%(count)s</strong> service(s) are currently "
                "<strong>OFFLINE</strong> or having problems:", count=n)
            headers = [ops._("Service"), ops._("Client"), ops._("URL"),
                       ops._("State"), ops._("Error")]
        elif alert_type == "recovered":
            subject = ops._("RECOVERED: %(count)s hosting service(s) back online", count=n)
            title = ops._("Service recovery")
            description = ops._(
                "The following <strong>%(count)s</strong> service(s) have "
                "<strong>RECOVERED</strong> and are now operational:", count=n)
            headers = [ops._("Service"), ops._("Client"), ops._("URL"),
                       ops._("Response time")]
        elif alert_type == "slow":
            subject = ops._("WARNING: %(count)s slow hosting service(s)", count=n)
            title = ops._("Performance warning")
            description = ops._(
                "The following <strong>%(count)s</strong> service(s) are having "
                "<strong>SLOW RESPONSE TIMES</strong>:", count=n)
            headers = [ops._("Service"), ops._("Client"), ops._("URL"),
                       ops._("Response time"), ops._("Threshold")]
        else:
            return

        societe = ops.company
        etats = dict(self._fields["last_health_status"]._description_selection(ops))
        sans_erreur = ops._("N/A")
        police = email_tpl._brand_font(societe)
        # Les liens en accent de marque, comme la mise en page de marque ; les états
        # dans leur couleur de TEXTE (le jaune d'accent rendait 1,63:1 sur blanc).
        lien = email_tpl._brand_primary(societe)
        avert, succes = email_tpl.ETATS["avertissement"], email_tpl.ETATS["succes"]
        table_rows = []
        for item in services_list:
            service = item["service"]
            safe_url = _esc(service.server_url or "")
            url_link = f'<a href="{safe_url}" style="color:{lien}; text-decoration:none;">{safe_url}</a>'
            svc_cell = f"{_esc(service.name)}<br/><span style='color:#6B7280; font-size:12px;'>{_esc(service.code)}</span>"
            partner_cell = _esc(service.partner_id.name or "")

            if alert_type == "down":
                # La clé décide de la couleur ; le libellé traduit s'affiche.
                status = item.get("status", "down")
                libelle = etats.get(status.lower())
                status_badge = email_tpl.get_status_badge(
                    status, "small", company=societe, label=libelle)
                error = item.get("error") or sans_erreur
                # 160 et non plus 50 : à 50, le constat d'une sonde par dépôt
                # s'arrêtait au milieu de sa première phrase (« etat=running.
                # Le conteneur ... tourn... »), juste avant ce qui disait quoi regarder.
                safe_error = _esc(error[:160]) + ("..." if len(error) > 160 else "")
                row = [
                    svc_cell,
                    partner_cell,
                    url_link,
                    status_badge,
                    f"<span style='font-size:13px; color:#6B7280;'>{safe_error}</span>",
                ]
            elif alert_type == "recovered":
                response_time = item.get("response_time_ms", 0)
                row = [
                    svc_cell,
                    partner_cell,
                    url_link,
                    f"<span style='color:{succes['texte']}; font-weight:600;'>{response_time} ms</span>",
                ]
            elif alert_type == "slow":
                response_time = item.get("response_time_ms", 0)
                threshold = item.get("threshold_ms", 5000)
                row = [
                    svc_cell,
                    partner_cell,
                    url_link,
                    f"<span style='color:{avert['texte']}; font-weight:600;'>{response_time} ms</span>",
                    f"{threshold} ms",
                ]

            table_rows.append(row)

        content_parts = [
            f'<p style="font-family:{police}; font-size:16px; line-height:26px; color:#374151; margin:0 0 20px 0;">{description}</p>',
            email_tpl.get_data_table(headers, table_rows, company=societe),
            email_tpl.get_contact_footer(company=societe),
        ]

        content = "".join(content_parts)
        body_html = email_tpl.get_email_wrapper(title, content, alert_type, company=societe)

        try:
            mail_values = {
                "subject": subject,
                "email_from": self.env.company.email_formatted or self.env.user.email_formatted,
                "email_to": alert_email,
                "body_html": body_html,
                "auto_delete": True,
            }
            mail = self.env["mail.mail"].sudo().create(mail_values)
            mail.send()
            _logger.info("Courriel d'alerte de santé (%s) envoyé à %s pour %d service(s)",
                        alert_type, alert_email, len(services_list))
        except Exception as e:
            _logger.exception("Échec de l'envoi du courriel d'alerte de santé : %s", str(e))

    def action_view_health_history(self):
        """Voir l'historique des vérifications de santé pour ce service."""
        self.ensure_one()
        return {
            "type": "ir.actions.act_window",
            "name": self.env._("Health history - %(name)s", name=self.name),
            "res_model": "hosting.health.check",
            "views": [[False, "list"], [False, "form"]],
            "domain": [("service_id", "=", self.id)],
            "context": {"default_service_id": self.id},
        }

    def _notifier_controle(self, statut, ms, erreur, titre, dit):
        """Consigner un relevé pris à la main et le dire à qui a pressé.

        ⚠️ ``ms`` peut être absent : une mesure répétée n'en porte aucun, et
        écrire 0 ms la ferait entrer dans les moyennes du tableau de bord comme
        une réponse instantanée.
        """
        self.ensure_one()
        vals = {"service_id": self.id, "status": statut}
        if ms is not None:
            vals["response_time_ms"] = ms
        if erreur:
            vals["error_message"] = erreur
        self.env["hosting.health.check"].create(vals)
        return {
            "type": "ir.actions.client",
            "tag": "display_notification",
            "params": {
                "title": titre,
                "message": erreur or dit,
                "type": "success" if statut == "up" else "warning",
            },
        }

    def action_run_health_check(self):
        """Exécuter manuellement la vérification de santé pour ce service."""
        self.ensure_one()
        # Notifications : langue de l'usager qui presse le bouton ; l'état s'y lit
        # par son libellé traduit, pas par sa clé.
        etats = dict(self._fields["last_health_status"]._description_selection(self.env))
        # ⚠️ AVANT la garde « pas d'URL » : un contrôle non-HTTP n'en a pas, et
        # la garde le renvoyait « aucune URL » sans rien éprouver. Le bouton doit
        # faire la même chose que le cron — c'est justement celui qu'on presse
        # quand on doute du cron.
        if self.health_kind == "calendar_notices":
            statut, ms, code, erreur = self._do_calendar_notices_check(force=True)
            vals = {"service_id": self.id, "status": statut}
            if ms is not None:
                vals["response_time_ms"] = ms
            if erreur:
                vals["error_message"] = erreur
            self.env["hosting.health.check"].create(vals)
            return {
                "type": "ir.actions.client",
                "tag": "display_notification",
                "params": {
                    "title": self.env._("Notice check finished"),
                    "message": erreur or self.env._(
                        "State: %(state)s. Everything that had to go out to "
                        "the guests went out.",
                        state=(etats.get(statut) or statut).upper()),
                    "type": "success" if statut == "up" else "warning",
                },
            }
        if self.health_kind == "softphone_wake":
            statut, ms, code, erreur = self._do_softphone_wake_check(force=True)
            vals = {"service_id": self.id, "status": statut}
            if ms is not None:
                vals["response_time_ms"] = ms
            if erreur:
                vals["error_message"] = erreur
            self.env["hosting.health.check"].create(vals)
            return {
                "type": "ir.actions.client",
                "tag": "display_notification",
                "params": {
                    "title": self.env._("Wake-up check finished"),
                    "message": erreur or self.env._(
                        "State: %(state)s — wake-up chain tested, no phone rang.",
                        state=(etats.get(statut) or statut).upper()),
                    "type": "success" if statut == "up" else "warning",
                },
            }
        if self.health_kind == "oci_image":
            statut, ms, _code, erreur = self._do_oci_image_check(force=True)
            return self._notifier_controle(
                statut, ms, erreur, self.env._("Image check finished"),
                self.env._("State: %(state)s - the registry was read, no image "
                           "was pulled.",
                           state=(etats.get(statut) or statut).upper()))
        if self.health_kind in ("docker", "container_agent"):
            statut, ms, code, erreur = (
                self._do_docker_check() if self.health_kind == "docker"
                else self._do_container_agent_check()
            )
            vals = {"service_id": self.id, "status": statut}
            if ms is not None:
                vals["response_time_ms"] = ms
            if erreur:
                vals["error_message"] = erreur
            self.env["hosting.health.check"].create(vals)
            return {
                "type": "ir.actions.client",
                "tag": "display_notification",
                "params": {
                    "title": self.env._("Container check finished"),
                    "message": erreur or self.env._(
                        "State: %(state)s.",
                        state=(etats.get(statut) or statut).upper()),
                    "type": "success" if statut == "up" else "warning",
                },
            }
        if not self.server_url:
            return {
                "type": "ir.actions.client",
                "tag": "display_notification",
                "params": {
                    "title": self.env._("No URL"),
                    "message": self.env._("This service has no URL configured for health checks."),
                    "type": "warning",
                },
            }

        try:
            import requests
        except ImportError:
            return {
                "type": "ir.actions.client",
                "tag": "display_notification",
                "params": {
                    "title": self.env._("Missing library"),
                    "message": self.env._("The requests library is not installed."),
                    "type": "danger",
                },
            }

        try:
            response = requests.get(
                self.server_url,
                timeout=10,
                allow_redirects=True,
                headers={"User-Agent": "Odoo-Hosting-Health-Check/1.0"},
            )
            accepted_codes = set(self.accepted_http_code_ids.mapped("code"))
            sc = response.status_code
            if sc < 400 or (accepted_codes and sc in accepted_codes):
                status = "up"
            else:
                status = "degraded"
            self.env["hosting.health.check"].create({
                "service_id": self.id,
                "status": status,
                "response_time_ms": int(response.elapsed.total_seconds() * 1000),
                "http_status_code": response.status_code,
            })
            return {
                "type": "ir.actions.client",
                "tag": "display_notification",
                "params": {
                    "title": self.env._("Health check finished"),
                    "message": self.env._(
                        "State: %(state)s, Response: %(code)s",
                        state=(etats.get(status) or status).upper(),
                        code=response.status_code),
                    "type": "success" if status == "up" else "warning",
                },
            }
        except requests.Timeout:
            # Erreur stockée sur la mesure, relue par l'exploitation : langue des
            # opérateurs, comme celle du travail planifié.
            self.env["hosting.health.check"].create({
                "service_id": self.id,
                "status": "timeout",
                "error_message": self._hosting_ops_env()._(
                    "The request timed out after 10 seconds"),
            })
            return {
                "type": "ir.actions.client",
                "tag": "display_notification",
                "params": {
                    "title": self.env._("Health check finished"),
                    "message": self.env._("Service timed out"),
                    "type": "danger",
                },
            }
        except Exception as e:
            self.env["hosting.health.check"].create({
                "service_id": self.id,
                "status": "down",
                "error_message": str(e)[:500],
            })
            return {
                "type": "ir.actions.client",
                "tag": "display_notification",
                "params": {
                    "title": self.env._("Health check finished"),
                    "message": self.env._("Service offline: %(error)s", error=str(e)[:100]),
                    "type": "danger",
                },
            }

    @api.model
    def _cron_check_docker_versions(self):
        """Tâche planifiée pour les vérifications de version Docker."""
        results = self._check_docker_versions()
        _logger.info(
            "Vérification de version Docker terminée : %d vérifiés, %d mis à jour, %d erreurs",
            results["checked"],
            results["updated"],
            len(results["errors"]),
        )
        if results["errors"]:
            for error in results["errors"][:10]:
                _logger.warning("Erreur de vérification de version Docker : %s", error)
        return results

    def action_check_docker_version(self):
        """Déclencher manuellement la vérification de version Docker pour ce service."""
        self.ensure_one()
        if not self.docker_host or not self.docker_container:
            return {
                "type": "ir.actions.client",
                "tag": "display_notification",
                "params": {
                    "title": self.env._("Missing configuration"),
                    "message": self.env._("The Docker host and container must be configured to check the version."),
                    "type": "warning",
                },
            }

        results = self._check_docker_versions()
        if results["errors"]:
            return {
                "type": "ir.actions.client",
                "tag": "display_notification",
                "params": {
                    "title": self.env._("Version check failed"),
                    "message": results["errors"][0] if results["errors"] else self.env._("Unknown error"),
                    "type": "danger",
                },
            }
        elif results["updated"]:
            return {
                "type": "ir.actions.client",
                "tag": "display_notification",
                "params": {
                    "title": self.env._("Version updated"),
                    "message": self.env._("Installed version updated to %(version)s",
                                          version=self.installed_version_id.version),
                    "type": "success",
                },
            }
        else:
            version = self.installed_version_id.version or self.env._("Unknown")
            return {
                "type": "ir.actions.client",
                "tag": "display_notification",
                "params": {
                    "title": self.env._("Version check finished"),
                    "message": self.env._("Current version: %(version)s", version=version),
                    "type": "info",
                },
            }

    @api.model
    def _check_docker_versions(self):
        """Vérifier les versions des conteneurs Docker.

        Utilise le socket Docker local si disponible, sinon SSH vers les hôtes distants.
        Retourne un dict avec les résultats.
        """
        import os
        import shlex
        import subprocess

        results = {
            "checked": 0,
            "updated": 0,
            "errors": [],
        }

        has_local_docker = os.path.exists("/var/run/docker.sock")
        # Notes stockées au journal des mises à jour (travail planifié ou bouton) :
        # langue des opérateurs. Les erreurs rendues suivent l'appelant (notification
        # du bouton ; le travail planifié ne fait que les journaliser).
        ops = self._hosting_ops_env()

        services = self.search([
            ("docker_host", "!=", False),
            ("docker_container", "!=", False),
            ("state", "=", "active"),
        ])

        if not services:
            return results

        # Regrouper les services par hôte (hostname → {services, ssh_user})
        hosts = {}
        for service in services:
            host = service.docker_host
            if host not in hosts:
                ssh_user = service.server_id.ssh_user if service.server_id else "root"
                hosts[host] = {"services": [], "ssh_user": ssh_user}
            hosts[host]["services"].append(service)

        for host, host_info in hosts.items():
            host_services = host_info["services"]
            ssh_user = host_info["ssh_user"]
            container_names = [s.docker_container for s in host_services]

            try:
                if has_local_docker:
                    cmd = [
                        "docker", "inspect",
                        "--format", "{{.Name}}|{{.Config.Image}}",
                    ] + container_names
                    result = subprocess.run(
                        cmd,
                        capture_output=True,
                        text=True,
                        timeout=30,
                    )
                else:
                    # Shell-quote each container name to prevent command injection
                    containers_arg = " ".join(
                        shlex.quote(name) for name in container_names
                    )
                    cmd = [
                        "ssh", "-o", "StrictHostKeyChecking=yes",
                        "-o", "ConnectTimeout=10",
                        f"{shlex.quote(ssh_user)}@{shlex.quote(host)}",
                        f"docker inspect --format '{{{{.Name}}}}|{{{{.Config.Image}}}}' {containers_arg} 2>/dev/null || true"
                    ]
                    result = subprocess.run(
                        cmd,
                        capture_output=True,
                        text=True,
                        timeout=30,
                    )

                if result.returncode != 0 and result.stderr:
                    method = "Docker" if has_local_docker else "SSH"
                    results["errors"].append(self.env._(
                        "%(host)s: %(method)s error - %(detail)s",
                        host=host, method=method, detail=result.stderr[:100]))
                    continue

                version_map = {}
                for line in result.stdout.strip().split("\n"):
                    if "|" in line:
                        container_name, image = line.split("|", 1)
                        container_name = container_name.lstrip("/")
                        if ":" in image:
                            version = image.split(":")[-1]
                        else:
                            version = "latest"
                        version_map[container_name] = version

                for service in host_services:
                    results["checked"] += 1
                    container_name = service.docker_container

                    if container_name not in version_map:
                        results["errors"].append(self.env._(
                            "%(service)s: container \"%(container)s\" not found on %(host)s",
                            service=service.name, container=container_name, host=host))
                        continue

                    docker_version = version_map[container_name]

                    skip_tags = {"latest", "stable", "edge", "dev", "beta", "alpha", "nightly"}
                    if docker_version.lower() in skip_tags:
                        continue

                    clean_version = docker_version
                    if clean_version.startswith("version-"):
                        clean_version = clean_version[8:]
                    elif clean_version.startswith("v") and len(clean_version) > 1 and clean_version[1].isdigit():
                        clean_version = clean_version[1:]

                    Version = self.env["hosting.software.version"]
                    version_record = Version.search([
                        ("software_id", "=", service.software_id.id),
                        ("version", "=", clean_version),
                    ], limit=1)

                    if not version_record:
                        version_record = Version.create({
                            "software_id": service.software_id.id,
                            "version": clean_version,
                        })

                    if service.installed_version_id != version_record:
                        old_version_id = service.installed_version_id.id
                        service.write({"installed_version_id": version_record.id})

                        self.env["hosting.update.log"].create({
                            "service_id": service.id,
                            "from_version_id": old_version_id,
                            "to_version_id": version_record.id,
                            "notes": ops._("Automatic detection via Docker inspection on %(host)s",
                                           host=host),
                            "success": True,
                        })

                        results["updated"] += 1
                        _logger.info(
                            "Mise à jour de %s vers la version %s (depuis Docker)",
                            service.name, clean_version
                        )

            except subprocess.TimeoutExpired:
                results["errors"].append(self.env._(
                    "%(host)s: SSH connection timed out", host=host))
            except Exception as e:
                results["errors"].append(f"{host} : {str(e)[:100]}")
                _logger.exception("Erreur lors de la vérification des versions Docker sur %s", host)

        return results
