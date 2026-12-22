# -*- coding: utf-8 -*-
import base64
import hashlib
import logging
import traceback

from markupsafe import Markup, escape

from odoo import _, api, fields, models
from odoo.exceptions import UserError
from odoo.addons.base.models.res_partner import _tz_get

from ..services.source import SourceError

_logger = logging.getLogger(__name__)

#: classe du verrou consultatif PostgreSQL tenu par la passe en cours (la
#: connexion qui meurt avec un travailleur tué le relâche d'elle-même)
VERROU = 28900


class BfZohoImport(models.Model):
    """Une importation : un fichier de sauvegarde, un aperçu, puis l'application.

    Le geste est en deux temps, et le second exige le premier sur le MÊME
    fichier (empreinte) : on ne verse rien qu'on n'a pas vu. Les deux tournent
    en tâche de fond, parce qu'une sauvegarde de milliers de fiches ne tient pas dans
    une requête web.
    """

    _name = "bf.zoho.import"
    _description = "Zoho import"
    _inherit = ["mail.thread"]
    _order = "id desc"

    name = fields.Char(required=True, default=lambda self: _("Zoho import"), tracking=True)
    app = fields.Selection([("crm", "Zoho CRM")], string="Zoho application",
                           required=True, default="crm", tracking=True)
    company_id = fields.Many2one("res.company", required=True, readonly=True,
                                 default=lambda self: self.env.company)
    user_id = fields.Many2one("res.users", string="Requested by", readonly=True,
                              default=lambda self: self.env.user)
    file = fields.Binary(string="Backup file", attachment=True, copy=False)
    filename = fields.Char(copy=False)
    fingerprint = fields.Char(compute="_compute_fingerprint", store=True, copy=False)
    previewed_fingerprint = fields.Char(readonly=True, copy=False)
    timezone = fields.Selection(
        _tz_get, string="Zoho time zone",
        help="Time zone of the Zoho organisation. Zoho exports dates without a time zone. "
             "Leave empty to use the one written in the backup, if any.")
    state = fields.Selection([
        ("draft", "Draft"),
        ("queued", "Queued"),
        ("running", "Running"),
        ("previewed", "Previewed"),
        ("done", "Imported"),
        ("failed", "Failed"),
    ], default="draft", required=True, readonly=True, copy=False, tracking=True)
    pending_mode = fields.Selection([("preview", "Preview"), ("apply", "Apply")],
                                    readonly=True, copy=False)
    last_mode = fields.Selection([("preview", "Preview"), ("apply", "Apply")],
                                 readonly=True, copy=False)
    report_html = fields.Html(string="Report", readonly=True, copy=False, sanitize=True)
    line_ids = fields.One2many("bf.zoho.import.line", "import_id", readonly=True)
    line_count = fields.Integer(compute="_compute_line_count")
    date_done = fields.Datetime(readonly=True, copy=False)
    mail_queue_before = fields.Integer(readonly=True, copy=False)
    mail_queue_after = fields.Integer(readonly=True, copy=False)

    @api.depends("file")
    def _compute_fingerprint(self):
        for rec in self:
            data = rec.with_context(bin_size=False).file
            rec.fingerprint = hashlib.sha256(base64.b64decode(data)).hexdigest() if data else False

    @api.depends("line_ids")
    def _compute_line_count(self):
        for rec in self:
            rec.line_count = len(rec.line_ids)

    def _champs_apercu(self):
        """Champs dont dépend ce que l'aperçu a montré. Les ponts l'étendent."""
        return {"file", "app", "timezone"}

    def write(self, vals):
        # Changer de fichier ou de réglage invalide l'aperçu : il ne décrit
        # plus ce qui serait versé.
        if self._champs_apercu() & set(vals):
            for rec in self:
                if rec.state in ("queued", "running"):
                    raise UserError(_("This import is running; wait for it to finish."))
                if rec.state == "done":
                    raise UserError(_("This import is done. For a newer backup, create a new "
                                      "import: this one keeps the record of what was imported."))
            vals = dict(vals, previewed_fingerprint=False)
            if "state" not in vals:
                vals["state"] = "draft"
        return super().write(vals)

    # ------------------------------------------------------------------
    # Boutons
    # ------------------------------------------------------------------
    def _groupes_requis(self):
        """Groupes sans lesquels la passe, qui tourne avec les droits de la
        personne qui la lance, échouerait ou, pire, verrait moins de fiches
        (règles d'accès) et créerait des doublons. Les ponts l'étendent."""
        return {"crm": ["sales_team.group_sale_manager"]}.get(self.app, [])

    def _check_ready(self):
        for rec in self:
            manque = [g for g in rec._groupes_requis()
                      if not (self.env.su or self.env.user.has_group(g))]
            if manque:
                raise UserError(_("Importing from %(app)s requires these access rights: %(g)s.",
                                  app=rec.app, g=", ".join(
                                      self.env.ref(g).full_name for g in manque)))
            if not rec.file:
                raise UserError(_("Add the Zoho backup file first."))
            if rec.state in ("queued", "running"):
                raise UserError(_("This import is already queued."))
            if rec.state == "done":
                raise UserError(_("This import is done. For a newer backup, create a new "
                                  "import: this one keeps the record of what was imported."))

    def action_preview(self):
        self._check_ready()
        # La passe tourne avec les droits de la personne qui la lance.
        self.write({"state": "queued", "pending_mode": "preview", "user_id": self.env.uid})
        self.env.ref("bf_zoho_import.ir_cron_bf_zoho_import")._trigger()
        return True

    def action_apply(self):
        self._check_ready()
        for rec in self:
            if rec.state != "previewed" or rec.previewed_fingerprint != rec.fingerprint:
                raise UserError(_("Run a preview of this exact file before importing it."))
        self.write({"state": "queued", "pending_mode": "apply", "user_id": self.env.uid})
        self.env.ref("bf_zoho_import.ir_cron_bf_zoho_import")._trigger()
        return True

    def _en_cours(self):
        """Vrai si une passe tient encore le verrou de cette importation. Un
        travailleur tué (temps, mémoire, redémarrage) laisse l'état « running »
        écrit, mais sa connexion meurt et le verrou tombe avec elle."""
        self.ensure_one()
        self.env.cr.execute("SELECT pg_try_advisory_xact_lock(%s, %s)", (VERROU, self.id))
        return not self.env.cr.fetchone()[0]

    def action_reset(self):
        for rec in self:
            if rec.state == "done":
                raise UserError(_("This import is done; create a new one."))
            if rec.state == "running" and rec._en_cours():
                raise UserError(_("This import is running; wait for it to finish."))
        self.write({"state": "draft", "pending_mode": False})
        return True

    def action_view_lines(self):
        self.ensure_one()
        return {
            "type": "ir.actions.act_window",
            "name": _("Import details"),
            "res_model": "bf.zoho.import.line",
            "view_mode": "list,form",
            "domain": [("import_id", "=", self.id)],
            "context": {"search_default_not_info": 1},
        }

    # ------------------------------------------------------------------
    # Exécution
    # ------------------------------------------------------------------
    def _engine_class(self):
        """Moteur de l'application choisie. Les ponts (Books…) l'étendent."""
        self.ensure_one()
        if self.app == "crm":
            from ..services.crm import CrmEngine
            return CrmEngine
        raise UserError(_("No importer is installed for %s.", self.app))

    def _make_source(self):
        """La source des lignes. Seule la sauvegarde existe ; une source par
        API se branche ici et rend les mêmes lignes."""
        self.ensure_one()
        data = base64.b64decode(self.with_context(bin_size=False).file)
        return self._engine_class().source_class(data)

    @api.model
    def _cron_process(self):
        # Une importation par travail : chacune a droit à tout le temps permis.
        rec = self.search([("state", "=", "queued")], order="id", limit=1)
        if not rec:
            return
        # 🔴 Le cron tourne en superusager : la passe, elle, prend les droits
        # et les règles de société de la personne qui l'a lancée.
        try:
            rec.with_user(rec.user_id or self.env.user).with_company(rec.company_id)._execute(
                rec.pending_mode or "preview", commit=True)
        except Exception as exc:  # noqa: BLE001 — une importation qui casse ne bloque pas la file
            _logger.exception("Zoho import %s could not run", rec.id)
            self.env.cr.rollback()
            rec.write({"state": "failed", "pending_mode": False,
                       "report_html": Markup("<p><b>%s</b></p><pre>%s</pre>") % (
                           _("The import stopped."), str(exc))})
            self.env.cr.commit()
        if self.search_count([("state", "=", "queued")]):
            self.env.ref("bf_zoho_import.ir_cron_bf_zoho_import")._trigger()

    def _execute(self, mode, commit=False):
        """Joue le moteur. `commit` : vrai en tâche de fond seulement (un essai
        ne valide jamais sa transaction)."""
        self.ensure_one()
        apply = mode == "apply"
        self.env.cr.execute("SELECT pg_try_advisory_lock(%s, %s)", (VERROU, self.id))
        if not self.env.cr.fetchone()[0]:
            raise UserError(_("This import is already running."))
        try:
            return self._executer(mode, apply, commit)
        finally:
            # 🔴 Une transaction avortée refuse même le déverrouillage : le
            # verrou de SESSION resterait sur une connexion du pool, et
            # l'importation passerait pour « en cours » à jamais.
            try:
                self.env.cr.execute("SELECT pg_advisory_unlock(%s, %s)", (VERROU, self.id))
            except Exception:  # noqa: BLE001
                if not commit:
                    raise
                self.env.cr.rollback()
                self.env.cr.execute("SELECT pg_advisory_unlock(%s, %s)", (VERROU, self.id))

    def _executer(self, mode, apply, commit):
        self.write({"state": "running"})
        self.line_ids.unlink()
        if commit:
            self.env.cr.commit()
        engine = None
        try:
            source = self._make_source()
            engine = self._engine_class()(self, source, apply=apply, commit=commit)
            if apply:
                engine.run()
            else:
                engine.run_preview()
        except (SourceError, UserError) as exc:
            self._fail(engine, str(exc), commit)
            return False
        except Exception as exc:  # noqa: BLE001 — tout échec se consigne
            _logger.exception("Zoho import %s failed", self.id)
            self._fail(engine, "%s: %s\n%s" % (type(exc).__name__, exc,
                                               traceback.format_exc(limit=5)), commit)
            return False
        vals = {
            "state": "done" if apply else "previewed",
            "last_mode": mode,
            "pending_mode": False,
            "report_html": engine.report_html(),
            "mail_queue_before": engine.mail_before,
            "mail_queue_after": engine.mail_after,
        }
        if apply:
            vals["date_done"] = fields.Datetime.now()
        else:
            vals["previewed_fingerprint"] = self.fingerprint
        self.with_context(bf_zoho_keep_preview=True).write(vals)
        engine.flush_lines()
        if commit:
            self.env.cr.commit()
        return True

    def _fail(self, engine, message, commit):
        if commit:
            self.env.cr.rollback()
            self.env.invalidate_all()
        corps = Markup("<p><b>%s</b></p><pre>%s</pre>") % (_("The import stopped."), message)
        if engine is not None:
            corps += engine.report_html(partial=True)
        self.write({"state": "failed", "pending_mode": False, "report_html": corps})
        if engine is not None:
            engine.flush_lines()
        if commit:
            self.env.cr.commit()


class BfZohoImportLine(models.Model):
    _name = "bf.zoho.import.line"
    _description = "Zoho import detail"
    _order = "id"

    import_id = fields.Many2one("bf.zoho.import", required=True, ondelete="cascade", index=True)
    phase = fields.Char(required=True)
    level = fields.Selection([
        ("info", "Info"),
        ("warning", "Warning"),
        ("parked", "Set aside"),
        ("error", "Error"),
    ], required=True, default="info")
    zoho_module = fields.Char()
    zoho_id = fields.Char(string="Zoho ID")
    message = fields.Text(required=True)
    res_model = fields.Char(string="Odoo model")
    res_id = fields.Many2oneReference(string="Odoo record", model_field="res_model")

    def action_open_record(self):
        self.ensure_one()
        if not (self.res_model and self.res_id):
            return False
        return {"type": "ir.actions.act_window", "res_model": self.res_model,
                "res_id": self.res_id, "view_mode": "form", "target": "current"}


def html_escape(texte):
    return escape(texte or "")
