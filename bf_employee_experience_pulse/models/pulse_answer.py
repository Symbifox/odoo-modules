"""Le registre des réponses : quoi, sans qui.

🔴 Invariant du module : aucune colonne de ce modèle ne mène à une personne.
Pas de `res.users`, pas de `res.partner`, pas de `hr.employee`, et pas les
colonnes automatiques d'Odoo, retirées par `_log_access = False`. Un essai le
vérifie en parcourant les champs déclarés plutôt qu'en relisant le fichier.

La date est celle de la vague, jamais celle du geste. Une réponse arrivée le
mardi à 14 h 02 se range sous la vague, comme les autres. En continu, c'est le
premier jour de la période de publication (un mois ou un trimestre).

Aucun rôle n'a de droit de lecture ici. La seule porte est l'agrégat, qui
applique les seuils. Laisser l'administration lire cette table reviendrait à
publier les verbatims d'une équipe de deux personnes.
"""

from odoo import fields, models


class PulseAnswer(models.Model):
    _name = "bf.ex.pulse.answer"
    _description = "Pulse response (no respondent)"
    _inherit = ["bf.ex.pulse.sans.journal"]
    _log_access = False
    _order = "id"

    campaign_id = fields.Many2one(
        "bf.ex.pulse.campaign", string="Wave", required=True,
        ondelete="cascade", index=True,
    )
    company_id = fields.Many2one(
        "res.company", string="Company", required=True, index=True,
    )
    question_id = fields.Many2one(
        "bf.ex.pulse.question", string="Question", required=True,
        ondelete="restrict",
    )
    metric_id = fields.Many2one(
        "bf.ex.pulse.metric", string="Dimension", required=True, ondelete="restrict",
        help="Copied when the batch is flushed. Moving a question from "
             "one dimension to another does not rewrite scores already "
             "published.",
    )
    segment_key = fields.Char(string="Segment", index=True)
    period = fields.Date(
        string="Period", required=True, index=True,
        help="The date the wave opened, not the date of the response.",
    )
    value_scale = fields.Integer(string="Rating")
    value_choice_id = fields.Many2one(
        "bf.ex.pulse.choice", string="Choice", ondelete="restrict",
    )
    value_text = fields.Text(string="Comment")
