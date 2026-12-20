"""Ce que chaque mandat règle pour ne rien laisser glisser.

Deux réglages par mandat, copiés à la duplication : un gabarit les porte, et
chaque mandat ouvert depuis lui en hérite sans qu'on y pense.

- `progression_stale_days` : le nombre de jours sans mouvement au-delà duquel le
  mandat n'est plus « actif » au tableau et sort en drapeau dans la liste du
  jour. 7 par défaut, ce que le tableau a toujours fait.
- `progression_window_alarm_days` : combien de jours avant la date de fin du
  mandat une activité se lève d'elle-même chez son gestionnaire, avec les
  interventions encore ouvertes. 0, la valeur par défaut, n'en lève aucune.

L'alarme se cale sur la date de FIN, pas sur « 80 jours après le début » : la
fin d'un mandat peut être la plus proche entre une durée fixe et l'expiration
d'une autre fiche, et un mandat plus court aurait sonné après sa fin.
"""
import logging

from markupsafe import Markup, escape

from odoo import _, api, fields, models
from odoo.exceptions import ValidationError

from .project_project import ETATS_FERMES
from .stepbystep_dashboard import PAUSED_TAG_FRAGMENT, STALE_DAYS_DEFAULT

_logger = logging.getLogger(__name__)


class ProjectProject(models.Model):
    _inherit = "project.project"

    progression_stale_days = fields.Integer(
        string="Flag after (days without movement)",
        default=STALE_DAYS_DEFAULT,
        help="Calendar days without movement after which this mandate is "
             "flagged: \"Slowing\" on the progression dashboard and listed in "
             "the daily list, then \"Inactive\" past twice as many days. A "
             "movement is a timesheet, an email or message sent or received, a "
             "task changing stage or state, or a document the client deposits. "
             "Internal notes do not count. Copied with the project.",
    )
    progression_window_alarm_days = fields.Integer(
        string="Alarm before the end date (days)",
        default=0,
        help="That many days before the project's end date, an activity is "
             "scheduled for the project manager listing the interventions still "
             "open. 0: no alarm. Nothing is raised when every intervention is "
             "done or the mandate is paused. Copied with the project.",
    )
    # La fin pour laquelle l'alarme a déjà sonné. Si la date de fin bouge (un
    # mandat prolongé), l'alarme sonne de nouveau pour la nouvelle fin.
    progression_window_alarm_end = fields.Date(
        string="Alarm raised for the end date",
        copy=False,
        readonly=True,
    )

    @api.constrains("progression_stale_days", "progression_window_alarm_days")
    def _check_progression_jours(self):
        for projet in self:
            if projet.progression_stale_days < 1:
                raise ValidationError(_(
                    "A mandate is flagged after at least one day without movement."))
            if projet.progression_window_alarm_days < 0:
                raise ValidationError(_(
                    "The alarm before the end date cannot be negative (0: no alarm)."))

    # ------------------------------------------------------------------
    # L'alarme de fin de fenêtre
    # ------------------------------------------------------------------

    def _progression_en_pause(self):
        """Même règle que le tableau : une étiquette dont le nom contient « en pause »,
        en français ou en anglais."""
        self.ensure_one()
        for etiquette in self.sudo().tag_ids:
            for langue in ("fr_CA", "en_US"):
                if PAUSED_TAG_FRAGMENT in (etiquette.with_context(lang=langue).name or "").lower():
                    return True
        return False

    def _progression_interventions_ouvertes(self):
        """Les tâches encore ouvertes dans les colonnes numérotées du parcours."""
        self.ensure_one()
        return self.env["project.task"].sudo().search([
            ("project_id", "=", self.id),
            ("stage_id.progression_step_number", ">", 0),
            ("state", "not in", ETATS_FERMES),
        ], order="stage_id, priority desc, sequence, id")

    def _progression_aujourdhui(self):
        """Le jour du gestionnaire, pas celui du serveur : le cron tourne sans
        fuseau (UTC), et le soir à Montréal, c'est déjà demain en UTC."""
        self.ensure_one()
        fuseau = self.user_id.tz or self.env.user.tz or "UTC"
        return fields.Date.context_today(self.with_context(tz=fuseau))

    @api.model
    def _cron_progression_window_alarm(self):
        """Lève l'alarme des mandats entrés dans leur fenêtre. Une fois par fin.

        Chaque mandat dans son propre point de reprise : une erreur sur l'un
        se consigne et n'emporte pas l'alarme des autres."""
        veille = fields.Date.subtract(fields.Date.context_today(self), days=1)
        candidats = self.sudo().search([
            ("progression_window_alarm_days", ">", 0),
            ("date", "!=", False),
            ("date", ">=", veille),
            ("progression_dashboard_hidden", "=", False),
        ])
        for projet in candidats:
            if projet.progression_window_alarm_end == projet.date:
                continue
            aujourdhui = projet._progression_aujourdhui()
            if projet.date < aujourdhui:
                continue
            if fields.Date.subtract(projet.date, days=projet.progression_window_alarm_days) > aujourdhui:
                continue
            try:
                with self.env.cr.savepoint():
                    projet._progression_lever_l_alarme_de_fin(aujourdhui)
            except Exception:
                _logger.exception(
                    "Progression : l'alarme de fin du projet %s n'a pas pu se lever", projet.id)

    def _progression_lever_l_alarme_de_fin(self, aujourdhui):
        """Une activité « À faire » chez le gestionnaire du mandat. Rien si le mandat
        est en pause ou n'a plus d'intervention ouverte : il n'y a rien à presser.
        Un mandat sans gestionnaire n'a personne à aviser : on le saute, sans
        consigner la fin, pour qu'il sonne dès qu'on en nomme un."""
        self.ensure_one()
        if self._progression_en_pause():
            return False
        ouvertes = self._progression_interventions_ouvertes()
        if not ouvertes:
            self.progression_window_alarm_end = self.date
            return False
        responsable = self.user_id
        if not responsable:
            return False
        projet = self.with_context(lang=responsable.lang or "en_US")
        reste = (self.date - aujourdhui).days
        resume = projet._progression_resume_de_l_alarme(reste)
        lignes = Markup("").join(
            Markup("<li><a href=\"/web#id=%s&amp;model=project.task&amp;view_type=form\">"
                   "%s</a> (%s)</li>") % (
                tache.id, tache.name, tache.stage_id.progression_step_name or tache.stage_id.name)
            for tache in ouvertes)
        note = Markup("<p>%s</p><ul>%s</ul>") % (
            projet._progression_texte_de_l_alarme(len(ouvertes)), lignes)
        projet.sudo().activity_schedule(
            "mail.mail_activity_data_todo",
            date_deadline=aujourdhui,
            summary=resume,
            note=note,
            user_id=responsable.id,
        )
        self.progression_window_alarm_end = self.date
        return True

    def _progression_resume_de_l_alarme(self, reste):
        self.ensure_one()
        fin = fields.Date.to_string(self.date)
        if reste <= 0:
            return _("Mandate ends today (%(end)s)", end=fin)
        if reste == 1:
            return _("1 day left on the mandate (ends %(end)s)", end=fin)
        return _("%(days)s days left on the mandate (ends %(end)s)", days=reste, end=fin)

    def _progression_texte_de_l_alarme(self, nombre):
        self.ensure_one()
        if nombre == 1:
            return escape(_("One intervention is still open:"))
        return escape(_("%(count)s interventions are still open:", count=nombre))
