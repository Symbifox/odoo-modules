# -*- coding: utf-8 -*-
"""Les étapes de production d'une entrée.

Depuis 18.0.1.12.0, l'étape d'une entrée se CALCULE depuis les faits :
chaque étape porte un jalon, et l'entrée se range dans l'étape du premier jalon
qu'elle n'a pas franchi. Déplacées à la main, les entrées laissaient la
plupart des étapes vides.
"""

from odoo import fields, models

# L'ordre du parcours. Les jalons « faits » (cadrage à relecture) se calculent ;
# idée et abandonné sont des décisions, bloqué suit les dépendances.
MILESTONES = [
    ("idea", "Idea"),
    ("framing", "Framing"),
    ("writing", "Writing"),
    ("checking", "Fact-check"),
    ("finishing", "Finishing touches"),
    ("review", "Review"),
    ("ready", "Ready"),
    ("scheduled", "Scheduled"),
    ("published", "Published"),
    ("blocked", "Blocked"),
    ("abandoned", "Abandoned"),
]


class EditorialStage(models.Model):
    _name = "bf.editorial.stage"
    _description = "Editorial stage"
    _order = "sequence, id"

    name = fields.Char(string="Name", required=True, translate=True)
    sequence = fields.Integer(string="Sequence", default=10)
    fold = fields.Boolean(
        string="Folded",
        help="Folded in the kanban view as long as no entry is in it.",
    )
    is_closing = fields.Boolean(
        string="Closing stage",
        help="An entry in this stage is considered published and counts "
             "in the cadence.",
    )
    is_abandoned = fields.Boolean(
        string="Abandoned stage",
        help="An entry in this stage drops out of the statistics without "
             "counting as a publication.",
    )
    description = fields.Text(string="Description", translate=True)
    active = fields.Boolean(string="Active", default=True)
    milestone = fields.Selection(
        MILESTONES, string="Milestone", index=True,
        help="The fact that places an entry in this stage. An entry goes by "
             "itself to the stage of the first milestone it has not "
             "cleared. Without a milestone, the stage is only reached by "
             "hand, and the entry stays there until something changes.",
    )
    calendar_ids = fields.Many2many(
        "bf.editorial.calendar", string="Calendars",
        help="When empty, the stage is offered to all calendars.",
    )
