# -*- coding: utf-8 -*-
"""Le relevé de tension : ce que le réseau dit déjà, sans rien ajouter.

C'est le palier qui ne coûte aucun champ. Le réseau de dépendances existe (2 010
arêtes sur les deux bases le 2026-09-21), il porte 91 arêtes qui demandent de
finir avant leur prédécesseur, et 1 221 sous-tâches promettent du travail après
la date de leur parent. Personne ne le voyait parce que rien ne le disait.
"""
from markupsafe import escape

from odoo import _, api, fields, models

from ..models.planificateur import chemin_critique, chemin_le_plus_tendu, marge
from .bf_schedule_wizard import _exiger_lisible


def _t(valeur):
    """Tout ce qui vient de la base passe par ici avant d'entrer dans le HTML.

    🔴 Éprouvé au banc le 2026-09-21 : une tâche nommée
    `<img src=x onerror="...">` entrait telle quelle dans le relevé, qui est un
    champ `Html` déclaré `sanitize=False`. N'importe quelle personne capable de
    renommer une tâche pouvait donc faire exécuter du script dans le navigateur
    de qui ouvre le relevé de son projet.
    """
    return escape(valeur or "")


class BfTaskScheduleTension(models.TransientModel):
    _name = "bf.task.schedule.tension"
    _description = "Tension du réseau d'un projet"

    project_id = fields.Many2one("project.project", string="Projet", required=True)
    report_html = fields.Html(string="Relevé", compute="_compute_report_html",
                              sanitize=False)

    @api.constrains("project_id")
    def _check_bf_schedule_projet_lisible(self):
        # Le nom d'un projet « suiveurs » est déjà une donnée (« RH : dossier X »).
        _exiger_lisible(self.project_id)

    @api.depends("project_id")
    def _compute_report_html(self):
        for releve in self:
            releve.report_html = releve._batir() if releve.project_id else False

    def _batir(self):
        self.ensure_one()
        taches = self.project_id._bf_schedule_taches()
        par_id = {t.id: t for t in taches}
        noeuds = set(par_id)
        aretes = []
        # `noeuds` ne porte que des tâches lisibles (recherche faite par la
        # personne) : une arête vers une tâche cachée n'entre pas dans le relevé.
        for tache in taches:
            for amont in tache.depend_on_ids:
                if amont.id in noeuds:
                    aretes.append((amont.id, tache.id))
        echeances = {t.id: t.date_deadline for t in taches}
        morceaux = []

        # 1. Ce que le réseau pèse
        en_reseau = {a for a, _b in aretes} | {b for _a, b in aretes}
        racines = sorted(n for n in en_reseau
                         if not any(b == n for _a, b in aretes))
        morceaux.append(_(
            "<p>%(taches)d tâches, <strong>%(aretes)d arêtes</strong> de dépendance, "
            "%(reseau)d tâches en réseau, <strong>%(racines)d racine(s)</strong> à "
            "dater à la main.</p>",
            taches=len(taches), aretes=len(aretes), reseau=len(en_reseau),
            racines=len(racines)))

        # 2. Les arêtes impossibles
        impossibles = []
        for amont, aval in aretes:
            m = marge(echeances.get(amont), echeances.get(aval))
            if m is not None and m < 0:
                impossibles.append((par_id[amont], par_id[aval], m))
        if impossibles:
            morceaux.append(_("<h4>Arêtes impossibles : %(n)d</h4><ul>",
                              n=len(impossibles)))
            for amont, aval, m in sorted(impossibles, key=lambda c: c[2])[:25]:
                morceaux.append(
                    "<li>%s (%s) &rarr; %s (%s) : <strong>%d j</strong></li>" % (
                        _t(amont.display_name),
                        _t(fields.Datetime.to_string(amont.date_deadline)),
                        _t(aval.display_name),
                        _t(fields.Datetime.to_string(aval.date_deadline)), m))
            morceaux.append("</ul>")
        else:
            morceaux.append(_("<p>Aucune arête impossible.</p>"))

        # 3. Les sous-tâches qui dépassent leur parent
        # 🔴 Le parent peut vivre ailleurs, dans un projet « suiveurs » ou en
        # tâche privée : son nom et son échéance n'entrent dans le relevé que
        # s'il est lisible par la personne qui l'ouvre.
        parents = taches._bf_schedule_lisibles(taches.parent_id)
        debordantes = taches.filtered(
            lambda t: t.parent_id and t.parent_id in parents
            and t.parent_id.date_deadline and t.date_deadline
            and t.date_deadline > t.parent_id.date_deadline)
        if debordantes:
            morceaux.append(_("<h4>Sous-tâches dues après leur parent : %(n)d</h4><ul>",
                              n=len(debordantes)))
            for tache in debordantes[:25]:
                morceaux.append("<li>%s (%s) dépasse %s (%s)</li>" % (
                    _t(tache.display_name),
                    _t(fields.Datetime.to_string(tache.date_deadline)),
                    _t(tache.parent_id.display_name),
                    _t(fields.Datetime.to_string(tache.parent_id.date_deadline))))
            morceaux.append("</ul>")

        # 4. Les tâches du réseau sans échéance
        sans_date = [par_id[n] for n in sorted(en_reseau) if not echeances.get(n)]
        if sans_date:
            morceaux.append(_(
                "<p><strong>%(n)d</strong> tâche(s) du réseau n'ont pas d'échéance : "
                "les arêtes qui les touchent ne se mesurent pas.</p>", n=len(sans_date)))

        # 5. Le chemin le plus tendu
        chaine, tension = chemin_le_plus_tendu(noeuds, aretes, echeances)
        if chaine:
            morceaux.append(_(
                "<h4>Chemin le plus tendu : %(n)d tâches, marge minimale "
                "%(marge)d j</h4><ol>", n=len(chaine), marge=tension))
            for identifiant in chaine:
                tache = par_id[identifiant]
                morceaux.append("<li>%s &mdash; %s</li>" % (
                    _t(tache.display_name),
                    _t(fields.Datetime.to_string(tache.date_deadline)
                       or _("sans échéance"))))
            morceaux.append("</ol>")

        # 6. Le chemin critique, quand il est calculable
        if "planned_date_begin" in self.env["project.task"]._fields:
            debuts = {t.id: t.planned_date_begin for t in taches if t.id in en_reseau}
            fins = {t.id: t.date_deadline for t in taches if t.id in en_reseau}
            critiques, motif = chemin_critique(en_reseau, aretes, debuts, fins)
            if motif:
                morceaux.append(_("<p><em>Chemin critique : %(motif)s.</em></p>",
                                  motif=motif))
            else:
                morceaux.append(_("<h4>Chemin critique : %(n)d tâches</h4><ol>",
                                  n=len(critiques)))
                for identifiant in critiques:
                    morceaux.append("<li>%s</li>" % _t(par_id[identifiant].display_name))
                morceaux.append("</ol>")
        else:
            morceaux.append(_(
                "<p><em>Chemin critique : le début planifié n'existe pas sur cette "
                "base, il n'est pas calculable.</em></p>"))
        return "".join(morceaux)
