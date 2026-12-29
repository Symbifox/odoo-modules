"""Les choix d'une question à choix unique.

Un choix porte une VALEUR sur l'échelle de 0 à 10 du module. C'est elle qui
entre dans la moyenne : une question à choix se lit donc avec la même grille
que les autres, et l'agrégat n'a pas besoin d'une deuxième façon de compter.
La répartition par choix s'ajoute à la moyenne, elle ne la remplace pas.
"""

from odoo import api, fields, models
from odoo.exceptions import ValidationError


class PulseChoice(models.Model):
    _name = "bf.ex.pulse.choice"
    _description = "Pulse answer choice"
    _rec_name = "label"
    _order = "sequence, id"

    question_id = fields.Many2one(
        "bf.ex.pulse.question", string="Question", required=True,
        ondelete="cascade", index=True,
    )
    label = fields.Char(string="Choice", required=True, translate=True)
    value = fields.Integer(
        string="Value (0 to 10)", required=True, default=10,
        help="Where this choice sits on the 0 to 10 scale. The average of "
             "the question is computed on these values.",
    )
    sequence = fields.Integer(string="Sequence", default=10)
    is_flag = fields.Boolean(
        string="Signal choice",
        help="The choice whose share is watched, for example \"an email "
             "would have been enough\". A bridge can raise a follow-up when "
             "its share crosses a threshold.",
    )

    @api.constrains("value")
    def _check_value(self):
        for rec in self:
            if rec.value < 0 or rec.value > 10:
                raise ValidationError(rec.env._(
                    "A choice's value sits on the 0 to 10 scale."
                ))
