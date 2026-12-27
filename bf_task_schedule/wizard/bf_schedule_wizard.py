# -*- coding: utf-8 -*-
"""L'assistant : voir avant d'écrire.

Une propagation qui s'applique sans qu'on puisse la relire est une propagation
qu'on subit. L'assistant calcule d'abord, affiche chaque ligne (ancienne date,
nouvelle date, ou le motif qui l'a empêchée), et n'écrit que sur un second geste.
"""
from odoo import _, api, fields, models
from odoo.exceptions import AccessError, UserError

from odoo.addons.project.models.project_task import CLOSED_STATES


def _exiger_lisible(enregistrements):
    """🔴 Un many2one rend le NOM de sa cible en superutilisateur.

    Les assistants sont des modèles transitoires ouverts à tout interne : il
    suffisait d'en créer un en XML-RPC avec l'identifiant d'une tâche ou d'un
    projet caché, puis de le relire, pour obtenir son nom. La cible doit être
    lisible par la personne qui écrit. Aucun `sudo` : `_filtered_access`
    répond pour elle.
    """
    if not enregistrements or enregistrements.env.su:
        return
    if enregistrements - enregistrements._filtered_access("read"):
        raise AccessError(enregistrements.env._(
            "Cet assistant ne peut viser qu'un enregistrement que vous pouvez lire."))


class BfTaskScheduleWizard(models.TransientModel):
    _name = "bf.task.schedule.wizard"
    _description = "Planifier le réseau d'un projet"

    project_id = fields.Many2one("project.project", string="Projet", required=True)
    anchor = fields.Datetime(
        string="Ancrage",
        help="La date de démarrage d'où part le réseau. Elle est enregistrée sur "
             "le projet.")
    arm_network = fields.Boolean(
        string="Armer les tâches liées sans règle",
        default=True,
        help="Pose la règle par défaut (une journée ouvrable après le prédécesseur "
             "le plus tard) sur les tâches qui ont un prédécesseur et sont encore "
             "en planification manuelle.")
    arm_roots = fields.Boolean(
        string="Dater les racines depuis l'ancrage",
        default=True,
        help="🔴 Sans cette case, un gabarit cloné ne bouge pas d'un pouce : ses "
             "tâches liées n'ont aucun prédécesseur daté d'où partir. Cochée, les "
             "têtes de chaîne prennent la date d'ancrage et tout le reste suit.")
    arm_parents = fields.Boolean(
        string="Remonter les dates aux tâches parentes",
        default=True,
        help="Pose sur les tâches qui ont des sous-tâches la règle « échéance de "
             "la sous-tâche la plus tardive ». C'est ce qui ferme l'écart mesuré "
             "le plus courant : une sous-tâche due après son parent.")
    keep_dated = fields.Boolean(
        string="Ne pas toucher aux tâches déjà datées",
        default=False,
        help="Coché, l'armement épargne les tâches qui portent déjà une échéance, "
             "et ne date que les vides. C'est le réglage prudent sur un projet "
             "vivant.")
    auto = fields.Boolean(
        string="Replanifier automatiquement ensuite",
        default=False,
        help="Armé, le réseau se recalculera tout seul quand une échéance bougera.")
    line_ids = fields.One2many("bf.task.schedule.wizard.line", "wizard_id",
                               string="Aperçu", readonly=True)
    state = fields.Selection([("draft", "Réglages"), ("preview", "Aperçu")],
                             default="draft")
    summary = fields.Char(string="Résumé", readonly=True)

    @api.constrains("project_id")
    def _check_bf_schedule_projet_lisible(self):
        _exiger_lisible(self.project_id)

    # ------------------------------------------------------------------ armer
    def _armer(self):
        """Pose les règles demandées. Rend le nombre de tâches armées."""
        self.ensure_one()
        reseau = self.project_id._bf_schedule_taches()
        # 🔴 On n'arme que les tâches OUVERTES (1.0.4, répétition du 2026-11-26) :
        # les fermées restent dans le réseau comme points d'appui, mais leur
        # date est de l'histoire. Les armer les faisait redater à l'aperçu.
        # 1.0.6 : ni les archivées (une tâche archivée a été redatée à l'armement).
        taches = reseau.filtered(lambda t: t.state not in CLOSED_STATES and t.active)
        armees = self.env["project.task"]
        # Le voisinage tel que la personne le voit, jamais celui qu'un cache
        # chargé en superutilisateur aurait laissé traîner (voir
        # `_bf_schedule_lisibles`) : l'armement ne dépend pas d'une tâche cachée.
        lisibles = reseau._bf_schedule_lisibles(
            reseau.depend_on_ids | reseau.dependent_ids | reseau.child_ids)

        def amonts_ouverts(t):
            # Un prédécesseur fermé est un prérequis FAIT : il ne retient plus
            # la tâche (répétition du 2026-11-26).
            return (t.depend_on_ids & lisibles).filtered(
                lambda a: a.state not in CLOSED_STATES and a.active)

        if self.arm_roots:
            # Une racine du réseau : elle a des successeurs et aucun prédécesseur.
            # C'est la seule date qu'un humain devrait taper, et l'ancrage la
            # remplace. Mesuré sur une base réelle : 1 116 tâches en réseau pendues
            # à 136 racines.
            # 1.0.4 : une tâche dont tous les prédécesseurs sont fermés est aussi
            # une tête de chaîne. Sinon elle se datait « un jour après » une
            # tâche close depuis des mois, donc dans le passé.
            racines = taches.filtered(
                lambda t: ((t.dependent_ids & lisibles) or (t.depend_on_ids & lisibles))
                and not amonts_ouverts(t)
                and t.bf_schedule_mode == "manual")
            if self.keep_dated:
                racines = racines.filtered(lambda t: not t.date_deadline)
            racines.write({"bf_schedule_mode": "computed",
                           "bf_schedule_origin": "project_start",
                           "bf_schedule_offset": 0,
                           "bf_schedule_unit": "days"})
            armees |= racines
        if self.arm_network:
            # A-5 : seulement si un prédécesseur est ADMISSIBLE (projet ouvert, même
            # société) ; sinon la règle n'aurait rien d'où partir.
            candidates = taches.filtered(
                lambda t: t._bf_schedule_admissibles(amonts_ouverts(t))
                and t.bf_schedule_mode == "manual")
            if self.keep_dated:
                candidates = candidates.filtered(lambda t: not t.date_deadline)
            candidates.write({"bf_schedule_mode": "computed",
                              "bf_schedule_origin": "predecessor_end",
                              "bf_schedule_offset": 1,
                              "bf_schedule_unit": "work_days"})
            armees |= candidates
        if self.arm_parents:
            # Un parent dont toutes les sous-tâches vivent dans un autre projet
            # n'a rien d'où tirer sa date (la règle ne franchit pas un projet).
            candidates = taches.filtered(
                lambda t: (t.child_ids & lisibles).filtered(
                    lambda e, t=t: e.project_id == t.project_id)
                and t.bf_schedule_mode == "manual")
            if self.keep_dated:
                candidates = candidates.filtered(lambda t: not t.date_deadline)
            candidates.write({"bf_schedule_mode": "computed",
                              "bf_schedule_origin": "children_end",
                              "bf_schedule_offset": 0,
                              "bf_schedule_unit": "days"})
            armees |= candidates
        return len(armees)

    def action_preview(self):
        """Calcule dans un point de reprise, puis DÉFAIT tout.

        🔴 L'aperçu doit poser les règles pour savoir ce qu'elles donneraient, et
        poser une règle est une écriture. Le tout se joue donc dans un point de
        reprise que l'on annule : la personne voit le résultat sans que la base
        ait bougé, et « Appliquer » rejoue l'armement pour de bon.
        """
        self.ensure_one()
        if self.anchor:
            self.project_id.bf_schedule_anchor = self.anchor
        self.line_ids.unlink()
        lignes, armees, changements = [], 0, []

        class _AperçuTermine(Exception):
            pass

        try:
            with self.env.cr.savepoint():
                armees = self._armer()
                taches = self.project_id._bf_schedule_taches()
                changements = taches._bf_schedule_simuler()
                lignes = [(0, 0, {
                    "task_id": ligne["task"].id,
                    "old_deadline": ligne["old"],
                    "new_deadline": ligne["new"],
                    "reason": ligne["reason"] or False,
                    "source_id": ligne["source"].id if ligne["source"] else False,
                }) for ligne in changements]
                raise _AperçuTermine()
        except _AperçuTermine:
            pass
        self.env.invalidate_all()
        self.write({
            "line_ids": lignes,
            "state": "preview",
            "summary": _("%(armees)d tâche(s) armée(s), %(bouge)d échéance(s) à "
                         "poser, %(bloque)d sans résultat.",
                         armees=armees,
                         bouge=len([l for l in changements
                                    if l["new"] and l["new"] != l["old"]]),
                         bloque=len([l for l in changements if not l["new"]])),
        })
        return {"type": "ir.actions.act_window", "res_model": self._name,
                "res_id": self.id, "view_mode": "form", "target": "new"}

    def action_apply(self):
        self.ensure_one()
        if self.state != "preview":
            raise UserError(_("Regardez l'aperçu avant d'appliquer."))
        if self.anchor:
            self.project_id.bf_schedule_anchor = self.anchor
        self._armer()
        taches = self.project_id._bf_schedule_taches()
        changements = taches._bf_schedule_appliquer()
        self.project_id.write({
            "bf_schedule_auto": self.auto,
            "bf_schedule_last_run": fields.Datetime.now(),
        })
        poses = len([l for l in changements if l["new"] and l["new"] != l["old"]])
        return {
            "type": "ir.actions.client",
            "tag": "display_notification",
            "params": {
                "type": "success",
                "title": _("Réseau planifié"),
                "message": _("%(n)d échéance(s) posée(s) sur « %(projet)s ».",
                             n=poses, projet=self.project_id.display_name),
                "next": {"type": "ir.actions.act_window_close"},
            },
        }


class BfTaskScheduleWizardLine(models.TransientModel):
    _name = "bf.task.schedule.wizard.line"
    _description = "Ligne d'aperçu de planification"
    _order = "new_deadline, id"

    wizard_id = fields.Many2one("bf.task.schedule.wizard", required=True,
                                ondelete="cascade")
    task_id = fields.Many2one("project.task", string="Tâche", required=True)
    old_deadline = fields.Datetime(string="Échéance actuelle")
    new_deadline = fields.Datetime(string="Échéance calculée")
    source_id = fields.Many2one("project.task", string="Calculée depuis")
    reason = fields.Char(string="Motif")

    @api.constrains("task_id", "source_id")
    def _check_bf_schedule_taches_lisibles(self):
        _exiger_lisible(self.task_id | self.source_id)
