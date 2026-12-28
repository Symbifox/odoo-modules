# -*- coding: utf-8 -*-
"""Sessions de trace minutées.

Journaliser chaque évaluation de chaque règle, en permanence, ferait grossir
une table au rythme des écritures de la base : sur un modèle très écrit, c'est
un coût dans chaque transaction pour un contenu que personne ne lira.

On procède donc comme pour une capture réseau : la trace détaillée s'ouvre à
la main, pour une durée bornée, quand quelqu'un cherche quelque chose. Au
repos, seuls les compteurs tournent (voir `compteur.py`), et ils suffisent à
répondre à la seule question qui se pose sans qu'on la pose : « cette règle
a-t-elle déjà déclenché une seule fois ? ».

L'index des fenêtres est mis en cache par `ormcache`, mais la comparaison à
l'heure courante se fait en Python à chaque appel : mettre « maintenant » dans
la requête le figerait dans le cache, et une trace expirerait sans que le cache
s'en aperçoive.
"""
from datetime import timedelta

from odoo import _, api, fields, models
from odoo.exceptions import ValidationError
from odoo.tools import ormcache

# Une trace est un geste de diagnostic, pas un réglage permanent : au-delà,
# c'est un journal permanent qui ne dit pas son nom.
DUREE_MAX_HEURES = 24

# L'index est borné par construction pour qu'il reste petit même si le ménage
# a pris du retard.
INDEX_MAX = 200


class BfAutomationTrace(models.Model):
    """Fenêtre pendant laquelle le détail des évaluations est conservé."""

    _name = "bf.automation.trace"
    _description = "Session de trace d'automatisation"
    _order = "date_fin desc, id desc"

    name = fields.Char(
        string="Objet",
        required=True,
        help="Ce que vous cherchez. Se relit bien dans trois semaines.",
    )
    automation_id = fields.Many2one(
        "base.automation",
        string="Règle",
        ondelete="cascade",
        help="Laisser vide pour tracer toutes les règles du modèle choisi.",
    )
    model_id = fields.Many2one(
        "ir.model",
        string="Modèle",
        ondelete="cascade",
        help="Laisser vide pour ne pas restreindre par modèle.",
    )
    date_debut = fields.Datetime(
        string="Début", required=True, default=fields.Datetime.now
    )
    date_fin = fields.Datetime(string="Fin", required=True)
    user_id = fields.Many2one(
        "res.users", string="Ouverte par", default=lambda s: s.env.user, readonly=True
    )
    note = fields.Text(string="Notes")
    etat = fields.Selection(
        [("planifiee", "Planifiée"), ("en_cours", "En cours"), ("terminee", "Terminée")],
        string="État",
        compute="_compute_etat",
    )
    run_count = fields.Integer(string="Évaluations", compute="_compute_run_count")

    @api.depends("date_debut", "date_fin")
    def _compute_etat(self):
        maintenant = fields.Datetime.now()
        for trace in self:
            if trace.date_debut and trace.date_debut > maintenant:
                trace.etat = "planifiee"
            elif trace.date_fin and trace.date_fin < maintenant:
                trace.etat = "terminee"
            else:
                trace.etat = "en_cours"

    def _compute_run_count(self):
        for trace in self:
            domaine = [
                ("date", ">=", trace.date_debut),
                ("date", "<=", trace.date_fin),
            ]
            if trace.automation_id:
                domaine.append(("automation_id", "=", trace.automation_id.id))
            trace.run_count = self.env["bf.automation.run"].search_count(domaine)

    @api.constrains("date_debut", "date_fin")
    def _verifier_fenetre(self):
        for trace in self:
            if trace.date_fin <= trace.date_debut:
                raise ValidationError(_(
                    "La fin d'une trace doit venir après son début."
                ))
            heures = (trace.date_fin - trace.date_debut).total_seconds() / 3600.0
            if heures > DUREE_MAX_HEURES:
                raise ValidationError(_(
                    "Une trace couvre au plus %s heures. Au-delà, ce n'est plus un "
                    "diagnostic, c'est un journal permanent : le volume grossit sans "
                    "que personne ne le relise.\n\n"
                    "Ouvrez-en une autre si la recherche se prolonge."
                ) % DUREE_MAX_HEURES)

    # -- entretien du cache -------------------------------------------------
    # `_index` alimente un test fait dans CHAQUE écriture de la base : il doit
    # rester exact sans jamais coûter une requête.

    @api.model
    @ormcache()
    def _index(self):
        """Rend ``((automation_id, model_id, debut, fin), ...)`` pour les traces.

        Le cache ne porte aucune notion de « maintenant » : c'est l'appelant qui
        compare à l'heure courante. Sinon une fenêtre expirée resterait ouverte
        jusqu'à la prochaine invalidation.
        """
        traces = self.sudo().search([], limit=INDEX_MAX)
        return tuple(
            (t.automation_id.id or 0, t.model_id.id or 0, t.date_debut, t.date_fin)
            for t in traces
        )

    def _vider_index(self):
        self.env.registry.clear_cache()

    @api.model_create_multi
    def create(self, vals_list):
        traces = super().create(vals_list)
        self._vider_index()
        return traces

    def write(self, vals):
        res = super().write(vals)
        self._vider_index()
        return res

    def unlink(self):
        res = super().unlink()
        self._vider_index()
        return res

    # -- gestes courants ----------------------------------------------------

    def action_prolonger(self):
        """Ajoute 30 minutes. La contrainte de durée reste seule juge du plafond."""
        for trace in self:
            trace.date_fin = trace.date_fin + timedelta(minutes=30)
        return True

    def action_arreter(self):
        """Referme la fenêtre tout de suite, et pour de bon.

        ⚠️ Deux contraintes se croisent ici, et les manquer laisse le bouton
        mentir. D'une part `_bfa_tracee` teste `début <= maintenant <= fin`
        avec des bornes INCLUSIVES : poser `fin = maintenant` laisse la trace
        active pendant la seconde courante. D'autre part la fin doit rester
        strictement après le début, donc reculer la fin sous un début tout
        juste posé violerait la contrainte.

        On recule donc la fin d'une seconde sous l'instant courant, et le début
        avec elle s'il le faut. Odoo tronque `now()` à la seconde, ce qui rend
        ce décalage suffisant et exact.
        """
        limite = fields.Datetime.now() - timedelta(seconds=1)
        for trace in self:
            valeurs = {"date_fin": limite}
            if trace.date_debut >= limite:
                valeurs["date_debut"] = limite - timedelta(seconds=1)
            trace.write(valeurs)
        return True

    @api.model
    def _purger(self, jours=90):
        """Supprime les traces terminées depuis plus de ``jours``.

        Appelée par le cron. Les évaluations qu'elles ont produites sont
        purgées séparément : une trace et son contenu n'ont pas la même valeur
        dans le temps.
        """
        limite = fields.Datetime.subtract(fields.Datetime.now(), days=jours)
        vieilles = self.sudo().search([("date_fin", "<", limite)])
        nombre = len(vieilles)
        vieilles.unlink()
        return nombre
