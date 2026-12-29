"""La banque de questions.

Trois formes : une échelle bornée de 0 à 10, un choix unique dont chaque choix
porte une valeur sur cette même échelle, et un commentaire libre.
L'échelle est bornée là parce que c'est la forme d'un eNPS, et parce qu'Odoo
contraint déjà son propre type `scale` aux mêmes bornes. Garder une seule
grille de lecture évite d'avoir à en expliquer deux.
"""

from odoo import api, fields, models
from odoo.exceptions import UserError, ValidationError


class PulseQuestion(models.Model):
    _name = "bf.ex.pulse.question"
    _description = "Pulse question"
    _rec_name = "title"
    _order = "sequence, id"

    title = fields.Char(string="Question", required=True, translate=True)
    metric_id = fields.Many2one(
        "bf.ex.pulse.metric", string="Dimension measured", required=True,
        ondelete="restrict",
    )
    question_kind = fields.Selection(
        [("scale", "Scale of 0 to 10"), ("choice", "Single choice"),
         ("text", "Free-text comment")],
        string="Format", required=True, default="scale",
    )
    is_enps = fields.Boolean(
        string="eNPS question",
        help="The recommendation question, read on the promoters, "
             "passives and detractors scale rather than as an average.",
    )
    hint = fields.Char(
        string="Hint", translate=True,
        help="One line under the question. It is there to frame what is "
             "being asked, never to steer the answer.",
    )
    choice_ids = fields.One2many(
        "bf.ex.pulse.choice", "question_id", string="Choices",
    )
    sequence = fields.Integer(string="Sequence", default=10)
    active = fields.Boolean(string="Active", default=True)

    @api.constrains("question_kind", "is_enps")
    def _check_enps_is_a_scale(self):
        for rec in self:
            if rec.is_enps and rec.question_kind != "scale":
                raise ValidationError(
                    "Une question eNPS se répond sur une échelle de 0 à 10. "
                    "Un commentaire libre ne se range pas en promoteurs et "
                    "en détracteurs."
                )

    @api.constrains("question_kind", "choice_ids")
    def _check_choices(self):
        # « Au moins deux choix » se vérifie à l'ouverture d'une campagne
        # (`_check_choices_complete`), pas ici : des données XML créent la
        # question avant ses choix, pour que chaque choix porte son identifiant
        # et sa traduction.
        for rec in self:
            if rec.question_kind == "choice" and rec.is_enps:
                raise ValidationError(rec.env._(
                    "An eNPS question is answered on the 0 to 10 scale, not "
                    "with choices."
                ))

    def _check_choices_complete(self):
        for rec in self.filtered(lambda q: q.question_kind == "choice"):
            if len(rec.choice_ids) < 2:
                raise UserError(rec.env._(
                    "The question \"%(question)s\" offers fewer than two "
                    "choices.", question=rec.title,
                ))
