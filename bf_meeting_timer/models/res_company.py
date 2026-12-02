# -*- coding: utf-8 -*-
"""La place du panneau est un réglage de société, comme les autres préférences de
rencontre de `bf_meeting` (`meeting_resend_changes_default`, `meeting_logo`).

⚠️ Une colonne de sélection ajoutée à un modèle déjà peuplé reste NULLE sur les
lignes existantes : le `default` ne vaut que pour les créations à venir. Personne
ne lit donc ce champ sans repli, et il n'y a pas de migration à écrire.
"""

from odoo import fields, models

PLACEMENT_DEFAUT = 'above'
NOTES_DEFAUT = 'split'


class ResCompany(models.Model):
    _inherit = 'res.company'

    meeting_timer_placement = fields.Selection(
        [
            ('above', "Above the tabs"),
            ('tab', "In the “Live notes” tab"),
        ],
        string="Meeting timer position",
        default=PLACEMENT_DEFAUT,
        help="Above the tabs: the timer is visible whichever tab is open. "
             "In the tab: it stays with the live notes, and the tab must "
             "be opened to see it.",
    )
    # Les notes tapées dans le fil continu n'allaient jamais aux points
    # du compte rendu, qui ne lisent que les notes de chaque sujet.
    meeting_notes_layout = fields.Selection(
        [
            ('split', "By topic, in three panes"),
            ('flow', "One continuous stream"),
        ],
        string="Live notes",
        default=NOTES_DEFAUT,
        help="By topic: the topics on the left, the chosen topic’s notes "
             "in the middle, what the agenda says about it on the right; "
             "the notes go to the points of the minutes, topic by topic. "
             "The timer picks the topic; a click on the left opens "
             "another one without touching the timer. Continuous stream: "
             "a single notes area, which goes to the summary of the "
             "minutes.",
    )
