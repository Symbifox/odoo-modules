"""L'histoire mesurée d'une salle, sans nom et sans identifiant.

Ce modèle existe pour une seule raison : l'estimation ne doit jamais avoir
besoin de lire la ligne de quelqu'un. Les présences se replient ici au moment
où elles se terminent, puis elles se purgent, et la moyenne continue de tenir
sans elles.

Une ligne par salle, par motif, par jour et par heure d'arrivée — assez fine
pour qu'un mardi 8 h ne se confonde pas avec un vendredi 16 h.

⚠️ Ce n'est pas pour autant une donnée sans personne dedans. Une ligne qui ne
compte QU'UN passage décrit ce passage-là : son motif, son attente, sa durée.
Dans une clinique, le motif est justement la partie sensible. C'est pourquoi
ces lignes ont elles aussi une date de péremption — pas parce qu'elles
prendraient de la place.
"""

from odoo import api, fields, models


class BfWaitingStat(models.Model):
    _name = "bf.waiting.stat"
    _description = "Salle d'attente : mesures agrégées"
    _order = "day desc, hour desc"

    room_id = fields.Many2one(
        "bf.waiting.room",
        string="Salle",
        required=True,
        index=True,
        ondelete="cascade",
    )
    service_id = fields.Many2one(
        "bf.waiting.service",
        string="Motif",
        index=True,
        ondelete="cascade",
        help="Vide, la ligne mesure les passages sans motif déclaré.",
    )
    day = fields.Date(string="Jour", required=True, index=True)
    hour = fields.Integer(string="Heure d'arrivée", required=True)

    served_count = fields.Integer(string="Personnes servies", default=0)
    left_count = fields.Integer(string="Parties sans être servies", default=0)
    wait_total = fields.Float(string="Attente cumulée (min)", default=0.0)
    service_total = fields.Float(string="Service cumulé (min)", default=0.0)

    wait_mean = fields.Float(
        string="Attente moyenne (min)", compute="_compute_moyennes", store=False,
    )
    service_mean = fields.Float(
        string="Service moyen (min)", compute="_compute_moyennes", store=False,
    )

    _sql_constraints = [
        (
            "salle_motif_jour_heure_unique",
            "unique(room_id, service_id, day, hour)",
            "Une salle ne porte qu'une mesure par motif, par jour et par heure.",
        ),
        (
            "heure_valide",
            "check(hour >= 0 and hour <= 23)",
            "L'heure d'une mesure va de 0 à 23.",
        ),
    ]

    @api.depends("served_count", "wait_total", "service_total")
    def _compute_moyennes(self):
        for stat in self:
            n = stat.served_count or 0
            stat.wait_mean = (stat.wait_total / n) if n else 0.0
            stat.service_mean = (stat.service_total / n) if n else 0.0

    @api.depends("room_id", "service_id", "day", "hour")
    def _compute_display_name(self):
        for stat in self:
            jour = fields.Date.to_string(stat.day) if stat.day else "?"
            motif = f" · {stat.service_id.name}" if stat.service_id else ""
            stat.display_name = (
                f"{stat.room_id.name or '?'}{motif} — {jour} {stat.hour:02d} h"
            )

    @api.model
    def _replier(self, entry):
        """Verser une présence terminée dans la mesure de son heure d'arrivée.

        Appelée au moment où la présence se conclut, et une seule fois : c'est
        `stat_folded` sur la présence qui garantit qu'une reprise de bouton ne
        compte pas deux fois la même personne.
        """
        if not entry or not entry.room_id or not entry.arrived_at:
            return self.browse()
        # ⚠️ L'heure du LIEU. Rangée au fuseau de qui clique, la mesure de
        # 8 h du matin d'une salle de Vancouver atterrirait à 11 h.
        arrivee = entry.room_id._maintenant(entry.arrived_at)
        ligne = self._trouver_ou_creer(
            entry.room_id, entry.service_id, arrivee.date(), arrivee.hour
        )
        if entry.state == "done":
            ligne.served_count += 1
            ligne.wait_total += entry.waited_minutes or 0.0
            ligne.service_total += entry.service_minutes or 0.0
        else:
            ligne.left_count += 1
        return ligne

    @api.model
    def _deplier(self, entry):
        """Retirer d'une mesure une présence qui revient dans la file."""
        if not entry or not entry.room_id or not entry.arrived_at:
            return self.browse()
        arrivee = entry.room_id._maintenant(entry.arrived_at)
        ligne = self.search([
            ("room_id", "=", entry.room_id.id),
            ("service_id", "=", entry.service_id.id or False),
            ("day", "=", arrivee.date()),
            ("hour", "=", arrivee.hour),
        ], limit=1)
        if not ligne:
            return self.browse()
        if entry.state == "done":
            ligne.served_count = max(0, ligne.served_count - 1)
            ligne.wait_total = max(0.0, ligne.wait_total - (entry.waited_minutes or 0.0))
            ligne.service_total = max(0.0, ligne.service_total - (entry.service_minutes or 0.0))
        else:
            ligne.left_count = max(0, ligne.left_count - 1)
        return ligne

    @api.model
    def _trouver_ou_creer(self, room, service, jour, heure):
        ligne = self.search([
            ("room_id", "=", room.id),
            ("service_id", "=", service.id if service else False),
            ("day", "=", jour),
            ("hour", "=", heure),
        ], limit=1)
        if ligne:
            return ligne
        return self.create({
            "room_id": room.id,
            "service_id": service.id if service else False,
            "day": jour,
            "hour": heure,
        })
