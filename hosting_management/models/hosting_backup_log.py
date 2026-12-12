# License AGPL-3.0 or later (https://www.gnu.org/licenses/agpl).

import logging
from datetime import datetime, timedelta

import pytz

from markupsafe import Markup

from odoo import api, fields, models

from .hosting_lang import reader_env, reader_lang

_logger = logging.getLogger(__name__)


def _human_bytes(n):
    if not n:
        return "0 B"
    for unit in ("B", "KB", "MB", "GB", "TB", "PB"):
        if n < 1024.0:
            return f"{n:.2f} {unit}" if unit != "B" else f"{int(n)} {unit}"
        n /= 1024.0
    return f"{n:.2f} EB"


def _icp_truthy(value, default=True):
    """Interpréter un paramètre `ir.config_parameter` booléen de façon tolérante.

    Les champs `Boolean` liés via `config_parameter` sont stockés par Odoo sous
    la forme `"True"` / `"False"`, alors que les seeds/`set_param` manuels
    utilisent souvent `"1"` / `"0"`. On accepte les deux pour éviter qu'un simple
    enregistrement du formulaire de configuration ne désactive silencieusement
    l'envoi du rapport (cf. incident BKP-00168, 2026-06-30).

    ⚠️ `get_param(cle)` SANS second argument rend le booléen `False` quand la
    clé est absente — pas `None`, pas la chaîne vide. Sans le cas ajouté plus
    bas, `False` tombait dans `str(False).lower() == "false"`, donc hors de la
    liste, et la fonction rendait `False` au lieu du `default` demandé. Les
    trois appels existants passent tous un défaut à `get_param` et n'y
    touchaient pas ; le piège attendait le prochain appelant.
    """
    if value is None or value is False or value == "":
        return default
    return str(value).strip().lower() in ("1", "true", "yes", "on", "t")


class HostingBackupRun(models.Model):
    """Représente une exécution de sauvegarde (exécution quotidienne de tous les scripts de sauvegarde)."""

    _name = "hosting.backup.run"
    _description = "Backup run"
    _order = "run_date desc, id desc"
    _inherit = ["mail.thread", "mail.activity.mixin"]

    name = fields.Char(
        string="Reference",
        readonly=True,
        copy=False,
        default="New",
    )
    run_date = fields.Datetime(
        string="Run date",
        required=True,
        default=fields.Datetime.now,
        tracking=True,
    )
    hostname = fields.Char(
        string="Server hostname",
        tracking=True,
    )
    backup_root = fields.Char(
        string="Backup location",
    )
    report_type = fields.Selection(
        selection=[
            ("legacy", "Legacy ZIP"),
            ("restic", "Restic"),
        ],
        string="Report type",
        default="legacy",
        required=True,
        index=True,
        tracking=True,
    )
    repository_ids = fields.Many2many(
        comodel_name="hosting.backup.repository",
        compute="_compute_repository_ids",
        string="Repositories touched",
    )
    state = fields.Selection(
        selection=[
            ("success", "All succeeded"),
            ("warning", "Succeeded with warnings"),
            ("partial", "Partial success"),
            ("failed", "Failed"),
        ],
        string="State",
        compute="_compute_state",
        store=True,
        tracking=True,
    )
    total_count = fields.Integer(
        string="Total services",
        compute="_compute_counts",
        store=True,
    )
    success_count = fields.Integer(
        string="Succeeded",
        compute="_compute_counts",
        store=True,
    )
    warning_count = fields.Integer(
        string="Warnings",
        compute="_compute_counts",
        store=True,
        help="Services whose main target produced a snapshot but where a "
             "secondary sub-target was skipped (data captured).",
    )
    failed_count = fields.Integer(
        string="Failed",
        compute="_compute_counts",
        store=True,
    )
    skipped_count = fields.Integer(
        string="Skipped services",
        compute="_compute_counts",
        store=True,
    )
    line_ids = fields.One2many(
        comodel_name="hosting.backup.line",
        inverse_name="run_id",
        string="Backup details",
    )
    notes = fields.Text(
        string="Notes",
    )
    report_sent = fields.Boolean(
        string="Report sent",
        default=False,
    )
    # lot 3 : une exécution demandée à la main depuis la fiche d'un
    # service. Elle n'entre pas dans le rapport quotidien, qui ne retient que la
    # plus récente par société et par hôte : un clic en matinée aurait volé le
    # créneau de celle de la nuit, et repoussé d'une heure l'artefact sur lequel
    # on lit si les sauvegardes ont tourné.
    on_demand = fields.Boolean(
        string="Asked for by hand", default=False, readonly=True,
        help="Run triggered from a service form, not by the nightly chain.",
    )
    report_sent_date = fields.Datetime(
        string="Report sent date",
    )
    ntfy_alert_sent = fields.Boolean(
        string="Push alert sent",
        default=False,
        copy=False,
    )
    company_id = fields.Many2one(
        comodel_name="res.company",
        string="Company",
        default=lambda self: self.env.company,
    )

    @api.model_create_multi
    def create(self, vals_list):
        for vals in vals_list:
            if vals.get("name", "New") == "New":
                vals["name"] = self.env["ir.sequence"].next_by_code(
                    "hosting.backup.run"
                ) or "New"
        return super().create(vals_list)

    @api.depends("line_ids", "line_ids.status", "line_ids.snapshot_count")
    def _compute_counts(self):
        for run in self:
            run.total_count = len(run.line_ids)
            # 🔴 Une ligne 'partial'
            # comptait ici comme une RÉUSSITE dès qu'elle portait un instantané.
            # Un service qui ne rendait qu'une partie des instantanés attendus
            # (plusieurs bases sans sauvegarde) laissait donc l'exécution
            # s'afficher sans aucun échec, en vert, sous le titre « TOUS LES BACKUPS
            # RÉUSSIS (avec avertissements) ».
            # UNE ligne peut couvrir plusieurs sous-cibles : « au moins
            # un instantané » ne dit rien de ce qui manque. Une ligne partielle ne
            # compte donc plus comme un succès. Elle reste comptée dans
            # `warning_count`, qui garde la nuance « partielle AVEC des données »,
            # et c'est `_compute_state` qui en tire un état 'partial' plutôt qu'un
            # 'warning' silencieux.
            # Une ligne 'partial' sans snapshot = vraie perte → compte comme échec.
            run.success_count = len(
                run.line_ids.filtered(lambda l: l.status == "success")
            )
            run.warning_count = len(
                run.line_ids.filtered(
                    lambda l: l.status == "partial" and l.snapshot_count > 0
                )
            )
            run.failed_count = len(
                run.line_ids.filtered(
                    lambda l: l.status == "failed"
                    or (l.status == "partial" and l.snapshot_count == 0)
                )
            )
            run.skipped_count = len(
                run.line_ids.filtered(lambda l: l.status == "skipped")
            )

    @api.depends("line_ids", "line_ids.status", "line_ids.all_verified", "line_ids.snapshot_count", "report_type")
    def _compute_state(self):
        for run in self:
            if not run.line_ids:
                run.state = False
            elif run.failed_count > 0:
                # `warning_count` entre dans le test : sans lui,
                # une exécution faite d'une ligne en échec et d'une ligne
                # partielle AVEC données tomberait en 'failed', alors qu'une
                # partie a bien été captée. 'failed' reste réservé au cas où
                # RIEN n'a été sauvegardé.
                run.state = (
                    "failed"
                    if run.success_count == 0 and run.warning_count == 0
                    else "partial"
                )
            elif run.warning_count > 0:
                # 🔴 Ces lignes rendaient l'état 'warning', dont le
                # gabarit de courriel titre « TOUS LES BACKUPS RÉUSSIS (avec
                # avertissements) » sur fond bleu, et que `_maybe_send_ntfy_alert`
                # ne pousse pas. Une ligne partielle veut dire qu'au moins une
                # sous-cible n'a AUCUNE sauvegarde : l'exécution est partielle,
                # pas réussie. 'partial' donne le sujet [PARTIAL], la bannière
                # « PARTIAL SUCCESS: MISSING DATA » et l'alerte ntfy.
                # L'état 'warning' n'est donc plus produit ; il reste dans la
                # sélection et dans le gabarit pour les exécutions déjà en base.
                run.state = "partial"
            elif run.report_type == "restic":
                # Restic : chaque ligne a produit ≥1 instantané et aucune n'est
                # partielle : la sauvegarde est complète.
                run.state = "success"
            else:
                # Legacy : vérifier uniquement si toutes les sauvegardes réussies sont vérifiées
                has_unverified = any(
                    not line.all_verified
                    for line in run.line_ids
                    if line.status == "success" and line.file_ids
                )
                run.state = "partial" if has_unverified else "success"

    @api.depends("line_ids.snapshot_ids.repository_id")
    def _compute_repository_ids(self):
        for run in self:
            run.repository_ids = run.line_ids.mapped(
                "snapshot_ids.repository_id"
            )

    def _maybe_send_ntfy_alert(self):
        """Appeler après finalisation de l'exécution (lignes créées, état calculé)."""
        for run in self:
            if run.state in ("failed", "partial") and not run.ntfy_alert_sent:
                run._send_backup_ntfy_alert()
                run.ntfy_alert_sent = True

    def _send_backup_ntfy_alert(self):
        """Push ntfy lorsqu'une exécution se termine en échec ou en succès partiel."""
        self.ensure_one()
        Ntfy = self.env["hosting.ntfy"]
        # Lu par l'équipe d'hébergement : langue de la société de l'exécution
        # (appelé par l'API de dépôt ou le travail planifié, sans usager).
        env = reader_env(self.env, company=self.company_id)
        # 🔴 `partial` n'entrait dans AUCUNE des listes citées plus
        # bas. Depuis que `_compute_state` rend 'partial' au lieu de 'warning',
        # cette alerte PART pour une exécution partielle, et elle aurait dit
        # « BACKUP PARTIAL » puis « Warn.: 1 » sans jamais nommer le service ni
        # son erreur. Un cri sans adresse refait, en plus petit, la faute
        # corrigée plus haut : du bruit qui n'envoie nulle part. Les lignes
        # partielles sont donc citées comme les lignes en échec, avec leur
        # première ligne d'erreur : un service partiel a bien échoué sur au
        # moins une de ses sous-cibles, le libellé reste juste.
        failed_lines = self.line_ids.filtered(
            lambda l: l.status in ("failed", "partial")
        )
        unverified_lines = self.line_ids.filtered(
            lambda l: l.status == "success" and l.file_ids and not l.all_verified
        )
        run_label = self.name or self.hostname or env._("run")
        if self.state == "failed":
            title = env._("BACKUP FAILED: %s", run_label)
            priority = "urgent"
            tags = "floppy_disk,rotating_light"
        else:
            title = env._("BACKUP PARTIAL: %s", run_label)
            priority = "high"
            tags = "floppy_disk,warning"
        body_lines = [
            env._("Host: %s", self.hostname or env._("N/A")),
            env._(
                "Success: %(success)s / Warn.: %(warning)s / "
                "Failed: %(failed)s / Skipped: %(skipped)s",
                success=self.success_count, warning=self.warning_count,
                failed=self.failed_count, skipped=self.skipped_count,
            ),
        ]
        if failed_lines:
            body_lines.append("")
            body_lines.append(env._("Failed services:"))
            for line in failed_lines[:10]:
                err = (line.error_message or "").strip().splitlines()[0] if line.error_message else ""
                body_lines.append(
                    f"- {line.service_name}" + (f": {err[:80]}" if err else "")
                )
            if len(failed_lines) > 10:
                body_lines.append(env._("… and %s more", len(failed_lines) - 10))
        if unverified_lines and not failed_lines:
            body_lines.append("")
            body_lines.append(env._("Unverified archives:"))
            for line in unverified_lines[:10]:
                body_lines.append(f"- {line.service_name} ({line.backup_ratio})")
        Ntfy.send(
            title=title,
            body="\n".join(body_lines),
            priority=priority,
            tags=tags,
            click=Ntfy.record_url(self),
        )

    def action_send_report(self):
        """Envoyer le rapport de sauvegarde par courriel.

        Lit la configuration `hosting.backup_report_*` :
        - `enabled`        : interrupteur global
        - `only_on_issues` : ne déclenche le courriel que si l'état n'est pas success
        - `recipients`     : liste d'adresses séparées par des virgules (override
          du `email_to` du template)
        """
        self.ensure_one()
        ICP = self.env["ir.config_parameter"].sudo()
        if not _icp_truthy(ICP.get_param("hosting.backup_report_enabled", "1")):
            self._maybe_send_ntfy_alert()
            return False
        only_on_issues = _icp_truthy(
            ICP.get_param("hosting.backup_report_only_on_issues", "0"), default=False
        )
        if only_on_issues and self.state == "success":
            # Marquer comme « traité » pour éviter une nouvelle évaluation par le
            # cron tant que la fenêtre de 36 h n'est pas écoulée.
            self.write(
                {"report_sent": True, "report_sent_date": fields.Datetime.now()}
            )
            # Note au fil, lue par l'équipe d'hébergement (bouton ou travail planifié).
            env = reader_env(self.env, company=self.company_id)
            self.message_post(
                body=env._("Email not sent (setting: only when there is a problem)."),
                subtype_xmlid="mail.mt_note",
            )
            self._maybe_send_ntfy_alert()
            return False
        template = self.env.ref(
            "hosting_management.email_template_backup_report", raise_if_not_found=False
        )
        if template:
            recipients = (ICP.get_param("hosting.backup_report_recipients") or "").strip()
            email_values = {"email_to": recipients} if recipients else None
            # Gabarit sans champ `lang` : il se rendrait dans la langue du contexte
            # (OdooBot au travail planifié). Lu par l'équipe d'hébergement :
            # langue de la société de l'exécution.
            template.with_context(
                lang=reader_lang(self.env, company=self.company_id)
            ).send_mail(self.id, force_send=True, email_values=email_values)
            self.write(
                {"report_sent": True, "report_sent_date": fields.Datetime.now()}
            )
            env = reader_env(self.env, company=self.company_id)
            self.message_post(
                # Markup : le corps str était échappé (balises visibles au fil).
                body=Markup(env._("Backup report sent to <strong>%s</strong>."))
                % (recipients or template.email_to or "?"),
                subtype_xmlid="mail.mt_note",
            )
        self._maybe_send_ntfy_alert()
        return True

    @api.model
    def _cron_send_daily_report(self):
        """Cron horaire : envoie le dernier rapport non-envoyé par couple
        (société, hôte) lorsque l'heure locale courante correspond à l'heure
        configurée. Le cron est inerte si :
        - les rapports sont désactivés
        - le mode d'envoi n'est pas « scheduled »
        - l'heure courante (TZ configurée) ne correspond pas
        """
        ICP = self.env["ir.config_parameter"].sudo()
        if not _icp_truthy(ICP.get_param("hosting.backup_report_enabled", "1")):
            return
        if ICP.get_param("hosting.backup_report_mode", "scheduled") != "scheduled":
            return
        try:
            target_hour = int(ICP.get_param("hosting.backup_report_send_hour", "6"))
        except (TypeError, ValueError):
            target_hour = 6
        tz_name = ICP.get_param("hosting.backup_report_timezone", "America/Toronto")
        try:
            tz = pytz.timezone(tz_name)
        except pytz.UnknownTimeZoneError:
            tz = pytz.timezone("America/Toronto")
        now_local = datetime.now(tz)
        # Fenêtre de rattrapage : on tente à l'heure cible ET à chaque passage
        # horaire suivant de la journée, jusqu'à ce que `report_sent` bascule.
        # Un échec d'envoi transitoire (SMTP, fenêtre manquée) est ainsi réessayé
        # au prochain tour plutôt que perdu jusqu'au lendemain (cf. BKP-00168).
        if now_local.hour < target_hour:
            return

        # Couvre 36h pour absorber tout décalage TZ + un éventuel report tardif.
        cutoff = fields.Datetime.now() - timedelta(hours=36)
        # ⚠️ `on_demand` écarté : ce cron ne garde que la plus récente exécution
        # par société et par hôte, donc une sauvegarde demandée à la main en
        # matinée aurait pris la place de celle de la nuit.
        runs = self.search(
            [("run_date", ">=", cutoff), ("report_sent", "=", False),
             ("on_demand", "=", False)],
            order="run_date desc",
        )
        seen = set()
        sent = 0
        for run in runs:
            key = (run.company_id.id, run.hostname or "")
            if key in seen:
                continue
            seen.add(key)
            run_label = run.name or run.hostname or str(run.id)
            # Alerte lue par l'équipe d'hébergement : langue de la société du run.
            env = reader_env(self.env, company=run.company_id)
            run_host = run.hostname or env._("N/A")
            try:
                if run.action_send_report():
                    sent += 1
            except Exception as exc:
                self.env.cr.rollback()
                _logger.exception(
                    "Échec de l'envoi du rapport de sauvegarde %s", run_label
                )
                # Le rattrapage horaire réessaiera, mais on alerte tout de suite
                # pour qu'un échec persistant ne reste pas silencieux.
                try:
                    self.env["hosting.ntfy"].send(
                        title=env._("BACKUP REPORT: sending failed (%s)", run_label),
                        body=env._(
                            "Host: %(host)s\n"
                            "Sending the report email failed: %(error)s\n"
                            "Retrying on the next hourly pass.",
                            host=run_host, error=str(exc)[:200],
                        ),
                        priority="high",
                        tags="floppy_disk,email,warning",
                    )
                except Exception:
                    _logger.exception(
                        "Échec de l'alerte ntfy pour le rapport de sauvegarde %s",
                        run_label,
                    )
        if sent:
            _logger.info(
                "Rapport de sauvegarde quotidien : %d courriel(s) envoyé(s).", sent
            )


class HostingBackupLine(models.Model):
    """Représente une sauvegarde individuelle de service dans une exécution de sauvegarde."""

    _name = "hosting.backup.line"
    _description = "Backup line"
    _order = "run_id desc, service_name"

    run_id = fields.Many2one(
        comodel_name="hosting.backup.run",
        string="Backup run",
        required=True,
        ondelete="cascade",
    )
    service_name = fields.Char(
        string="Service",
        required=True,
    )
    status = fields.Selection(
        selection=[
            ("success", "Successful"),
            ("partial", "Partial"),
            ("failed", "Failed"),
            ("skipped", "Skipped"),
        ],
        string="State",
        required=True,
    )
    duration = fields.Char(
        string="Duration",
    )
    error_message = fields.Text(
        string="Error message",
    )
    container_count = fields.Integer(
        string="Expected containers",
        help="Number of Docker containers expected for the backup",
        default=0,
    )
    verified_file_count = fields.Integer(
        string="Verified archives",
        help="Number of verified backup archives created",
        default=0,
    )
    file_ids = fields.One2many(
        comodel_name="hosting.backup.file",
        inverse_name="line_id",
        string="Backup files",
    )
    snapshot_ids = fields.One2many(
        comodel_name="hosting.backup.snapshot",
        inverse_name="run_line_id",
        string="Restic snapshots",
    )
    snapshot_count = fields.Integer(
        string="Snapshots",
        compute="_compute_snapshot_count",
    )
    report_type = fields.Selection(
        related="run_id.report_type",
        store=True,
        index=True,
    )
    exit_code = fields.Integer(
        string="Exit code",
        default=0,
        help="Exit code of the child script (Restic). 0 = OK, other = "
             "partial/failed",
    )

    # Champs calculés
    file_count = fields.Integer(
        string="Files",
        compute="_compute_file_count",
    )
    backup_ratio = fields.Char(
        string="Backup state",
        compute="_compute_backup_ratio",
        help="Ratio of verified archives to expected containers",
    )
    total_size = fields.Char(
        string="Total size",
        compute="_compute_total_size",
    )
    all_verified = fields.Boolean(
        string="All verified",
        compute="_compute_all_verified",
    )

    @api.depends("file_ids", "snapshot_ids", "report_type")
    def _compute_file_count(self):
        for line in self:
            if line.report_type == "restic":
                line.file_count = len(line.snapshot_ids)
            else:
                line.file_count = len(line.file_ids)

    @api.depends("snapshot_ids")
    def _compute_snapshot_count(self):
        for line in self:
            line.snapshot_count = len(line.snapshot_ids)

    @api.depends("file_ids.size", "snapshot_ids.data_added_bytes", "report_type")
    def _compute_total_size(self):
        for line in self:
            if line.report_type == "restic":
                total = sum(line.snapshot_ids.mapped("data_added_bytes"))
                line.total_size = _human_bytes(total) if total else "-"
            else:
                # Legacy: concatenate string sizes like "1.2G", "456M"
                sizes = line.file_ids.mapped("size")
                line.total_size = ", ".join(filter(None, sizes)) or "-"

    @api.depends("file_ids.verified", "snapshot_ids", "status", "report_type")
    def _compute_all_verified(self):
        for line in self:
            if line.report_type == "restic":
                # Restic snapshots are inherently verified by the upload pipeline.
                line.all_verified = (
                    line.status == "success" and len(line.snapshot_ids) > 0
                )
            elif line.file_ids:
                line.all_verified = all(f.verified for f in line.file_ids)
            else:
                line.all_verified = False

    @api.depends("container_count", "verified_file_count", "snapshot_ids", "report_type")
    def _compute_backup_ratio(self):
        for line in self:
            if line.report_type == "restic":
                snaps = len(line.snapshot_ids)
                line.backup_ratio = f"{snaps}/{snaps}" if snaps else "-"
            elif line.container_count > 0:
                line.backup_ratio = f"{line.verified_file_count}/{line.container_count}"
            elif line.verified_file_count > 0:
                line.backup_ratio = f"{line.verified_file_count}/?"
            else:
                line.backup_ratio = "-"


class HostingBackupFile(models.Model):
    """Représente un fichier de sauvegarde individuel."""

    _name = "hosting.backup.file"
    _description = "Backup file"
    _order = "line_id, name"

    line_id = fields.Many2one(
        comodel_name="hosting.backup.line",
        string="Backup line",
        required=True,
        ondelete="cascade",
    )
    name = fields.Char(
        string="File name",
        required=True,
    )
    size = fields.Char(
        string="Size",
    )
    checksum = fields.Char(
        string="SHA256 checksum",
    )
    verified = fields.Boolean(
        string="Verified",
        default=False,
    )
