from odoo import fields, models


class ProjectProject(models.Model):
    _inherit = "project.project"

    # Une routine est personnelle quand elle n'a pas de projet, ou quand son
    # projet porte cette case. Le nom du projet ne décide rien : « To-dos
    # personnels » n'est qu'un nom, et le coder en dur aurait trié les routines de tout
    # autre locataire d'après les habitudes d'une personne.
    bf_echeancier_perso = fields.Boolean(
        string="Projet personnel",
        help="Les routines de ce projet sont rangées dans « Perso » à "
             "l'échéancier, comme les tâches sans projet.",
    )
