"""Le motif de la visite, et c'est lui qui rend l'estimation juste.

Sans lui, une salle mesure UNE durée pour tout le monde : un renouvellement de
trois minutes et une consultation de quarante entrent dans la même moyenne, et
l'écran annonce un chiffre qui n'est juste pour personne. Le motif n'est pas un
champ de classement, c'est l'unité de mesure du module.

Il reste facultatif. Une salle qui ne déclare aucun motif fonctionne comme
avant, avec une seule moyenne, et le dit.
"""

from odoo import api, fields, models


class BfWaitingService(models.Model):
    _name = "bf.waiting.service"
    _description = "Salle d'attente : motif de visite"
    _order = "room_id, sequence, name"

    name = fields.Char(string="Motif", required=True, translate=False)
    sequence = fields.Integer(string="Séquence", default=10)
    active = fields.Boolean(string="Actif", default=True)
    room_id = fields.Many2one(
        "bf.waiting.room",
        string="Salle",
        required=True,
        index=True,
        ondelete="cascade",
    )
    public_name = fields.Char(
        string="Nom affiché",
        translate=False,
        help="Ce que la personne lit quand elle prend un billet elle-même. "
             "Vide, elle lit le nom du motif.",
    )
    self_service = fields.Boolean(
        string="Offert à l'inscription libre",
        default=True,
        help="Décoché, le motif reste au comptoir et ne paraît pas sur la page "
             "où l'on prend un billet soi-même.",
    )
    service_minutes_declared = fields.Float(
        string="Durée déclarée (min)",
        default=0.0,
        help="Ce que dure ce motif, selon la salle. Sert tant que ce motif "
             "n'a pas assez de passages mesurés, et jamais après.",
    )

    measured_minutes = fields.Float(
        string="Durée mesurée (min)", compute="_compute_mesure", store=False,
    )
    measured_sample = fields.Integer(
        string="Passages mesurés", compute="_compute_mesure", store=False,
    )
    waiting_count = fields.Integer(
        string="En attente", compute="_compute_mesure", store=False,
    )

    @api.depends("room_id", "service_minutes_declared")
    def _compute_mesure(self):
        for motif in self:
            duree, _source, echantillon = motif.room_id._duree_service(service=motif)
            motif.measured_minutes = duree or 0.0
            motif.measured_sample = echantillon
            motif.waiting_count = len(
                motif.room_id.entry_ids.filtered(
                    lambda e: e.state == "waiting" and e.service_id == motif
                )
            )

    def _nom_public(self):
        self.ensure_one()
        return (self.public_name or self.name or "").strip()
