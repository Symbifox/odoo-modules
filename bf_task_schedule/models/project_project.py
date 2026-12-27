# -*- coding: utf-8 -*-
"""Le projet est l'unité d'armement.

La décision est celle d'OpenProject depuis sa version 15.4 : le manuel reste le
défaut, et le calcul s'arme explicitement. Ici l'armement se fait par PROJET, en
un geste, parce qu'un mandat cloné depuis un gabarit porte cinquante-neuf tâches
liées et aucune date : demander cinquante-neuf gestes serait refuser la demande.
"""
from odoo import _, api, fields, models


class ProjectProject(models.Model):
    _inherit = "project.project"

    bf_schedule_anchor = fields.Datetime(
        string="Ancrage de l'échéancier",
        help="La date d'où part le réseau. Les tâches dont la règle est « Date de "
             "début du projet » comptent à partir d'ici. Vide, le début du projet "
             "fait foi.",
    )
    bf_schedule_auto = fields.Boolean(
        string="Replanifier automatiquement",
        default=False,
        help="Armé, le réseau se recalcule dès qu'une échéance bouge et à chaque "
             "passage du planificateur. Désarmé, rien ne bouge sans un geste.",
    )
    bf_schedule_last_run = fields.Datetime(string="Dernière replanification",
                                           readonly=True)
    bf_schedule_computed_count = fields.Integer(
        string="Tâches calculées", compute="_compute_bf_schedule_counts")
    bf_schedule_conflict_count = fields.Integer(
        string="Échéances impossibles", compute="_compute_bf_schedule_counts")

    @api.depends_context("uid")
    def _compute_bf_schedule_counts(self):
        """🔴 Le compte des impossibles est celui de la personne qui lit.

        Compter sur la tension stockée (réseau entier, réservée aux
        administrateurs) aurait dit « 1 impossible » sur un projet où la
        personne n'en voit aucun : la trace d'une tâche cachée.
        """
        Tache = self.env["project.task"]
        for projet in self:
            projet.bf_schedule_computed_count = Tache.search_count([
                ("project_id", "=", projet.id), ("bf_schedule_mode", "=", "computed")])
            taches = Tache.search([("project_id", "=", projet.id)]) if projet.id else Tache
            projet.bf_schedule_conflict_count = len(taches.filtered(
                lambda t: t.bf_schedule_visible_tension == "conflict"))

    def _bf_schedule_taches(self):
        """Le réseau du projet, tâches fermées comprises.

        Une tâche terminée reste un point d'appui : son échéance a servi à dater
        celles qui la suivent, et l'écarter ferait repartir la chaîne de rien.
        """
        self.ensure_one()
        return self.env["project.task"].with_context(active_test=False).search(
            [("project_id", "=", self.id)])

    def _bf_schedule_replanifier(self):
        """Recalcule et écrit. Employé par le bouton, par le cron et par write().

        🔴 A-6 (1.0.4). Appelée depuis `project.task.write`, elle tourne
        sous les droits de la personne qui a changé une échéance, et un
        utilisateur Projet n'écrit pas les projets. La 1.0.1 à 1.0.3 levait donc
        AccessError sur l'heure de replanification, et annulait l'échéance que
        la personne venait de taper : aucun projet ne pouvait être armé.

        Seule la TENUE passe en superutilisateur : l'heure ci-dessous et le
        message de synthèse (`_bf_schedule_journaliser`). Ni l'une ni l'autre ne
        vient d'une valeur saisie. Les échéances, elles, s'écrivent toujours sous
        les droits de la personne, sur les seules tâches qu'elle lit.
        """
        for projet in self:
            taches = projet._bf_schedule_taches()
            if not taches:
                continue
            taches._bf_schedule_appliquer()
            projet.sudo().bf_schedule_last_run = fields.Datetime.now()
        return True

    def action_bf_schedule_wizard(self):
        """Ouvre l'assistant : aperçu d'abord, écriture ensuite."""
        self.ensure_one()
        return {
            "type": "ir.actions.act_window",
            "name": _("Planifier le réseau"),
            "res_model": "bf.task.schedule.wizard",
            "view_mode": "form",
            "target": "new",
            "context": {"default_project_id": self.id,
                        "default_anchor": self.bf_schedule_anchor or False},
        }

    def action_bf_schedule_tension(self):
        """Ouvre le relevé de tension du réseau."""
        self.ensure_one()
        return {
            "type": "ir.actions.act_window",
            "name": _("Tension du réseau"),
            "res_model": "bf.task.schedule.tension",
            "view_mode": "form",
            "target": "new",
            "context": {"default_project_id": self.id},
        }

    def action_bf_schedule_conflicts(self):
        """Les tâches dont l'échéance est impossible, en liste."""
        self.ensure_one()
        return {
            "type": "ir.actions.act_window",
            "name": _("Échéances impossibles"),
            "res_model": "project.task",
            "view_mode": "list,form",
            "domain": [("project_id", "=", self.id),
                       ("bf_schedule_visible_tension", "=", "conflict")],
            "context": {"active_test": False},
        }

    @api.model
    def _bf_schedule_cron(self):
        """Le planificateur de nuit.

        ⚠️ Il ne touche QUE les projets armés. À l'installation, aucun ne l'est :
        le cron tourne et ne fait rien, et c'est voulu. Ce qui est armé se voit
        dans la liste des projets, à la colonne « Replanifier automatiquement ».
        """
        armes = self.search([("bf_schedule_auto", "=", True)])
        if not armes:
            return True
        return armes._bf_schedule_replanifier()
