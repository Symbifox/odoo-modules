"""Les heures d'ouverture, parce qu'une attente qui dépasse la fermeture ment.

À 16 h 55 pour une salle qui ferme à 17 h, annoncer « environ 45 minutes » sans
rien dire d'autre est faux de la pire façon : c'est vrai du calcul et faux de
la réalité. La salle sait à quelle heure elle ferme ; l'écran doit le savoir
aussi.

⚠️ Pas de dépendance à `resource` : une plage ici est un jour, une heure de
début et une heure de fin, en heure LOCALE de la salle. Le module de ressources
d'Odoo apporterait ses fuseaux, ses calendriers de société et ses congés, et
c'est précisément ce qu'on ne veut pas voir arriver dans une salle d'attente.
"""

from odoo import _, api, fields, models
from odoo.exceptions import ValidationError

JOURS = [
    ("0", "Lundi"),
    ("1", "Mardi"),
    ("2", "Mercredi"),
    ("3", "Jeudi"),
    ("4", "Vendredi"),
    ("5", "Samedi"),
    ("6", "Dimanche"),
]


class BfWaitingHours(models.Model):
    _name = "bf.waiting.hours"
    _description = "Salle d'attente : plage d'ouverture"
    _order = "room_id, dayofweek, hour_from"

    room_id = fields.Many2one(
        "bf.waiting.room",
        string="Salle",
        required=True,
        index=True,
        ondelete="cascade",
    )
    dayofweek = fields.Selection(JOURS, string="Jour", required=True, default="0")
    hour_from = fields.Float(string="De", required=True, default=9.0)
    hour_to = fields.Float(string="À", required=True, default=17.0)

    _sql_constraints = [
        (
            "heures_dans_la_journee",
            "check(hour_from >= 0 and hour_to <= 24 and hour_from < hour_to)",
            "Une plage d'ouverture commence avant de finir, entre 0 h et 24 h.",
        ),
    ]

    @api.constrains("room_id", "dayofweek", "hour_from", "hour_to")
    def _check_chevauchement(self):
        for plage in self:
            autres = self.search([
                ("id", "!=", plage.id),
                ("room_id", "=", plage.room_id.id),
                ("dayofweek", "=", plage.dayofweek),
                ("hour_from", "<", plage.hour_to),
                ("hour_to", ">", plage.hour_from),
            ], limit=1)
            if autres:
                raise ValidationError(
                    _("Deux plages du même jour se chevauchent dans cette salle.")
                )

    @api.depends("dayofweek", "hour_from", "hour_to")
    def _compute_display_name(self):
        jours = dict(JOURS)
        for plage in self:
            plage.display_name = "%s %s - %s" % (
                jours.get(plage.dayofweek, "?"),
                _heure_lisible(plage.hour_from),
                _heure_lisible(plage.hour_to),
            )


def _heure_lisible(valeur):
    heures = int(valeur)
    minutes = int(round((valeur - heures) * 60))
    return f"{heures:02d} h {minutes:02d}" if minutes else f"{heures} h"
