"""Le poste de service : ce qui fait avancer la file, et à quelle cadence.

Un poste n'est pas une personne. C'est un bureau, un fauteuil, un comptoir, une
ligne. Le module ne nomme pas qui sert : l'écran n'a pas à le dire, et la salle
n'a pas à le déclarer pour que le calcul tienne.
"""

from odoo import _, api, fields, models
from odoo.exceptions import UserError


class BfWaitingStation(models.Model):
    _name = "bf.waiting.station"
    _description = "Salle d'attente : poste de service"
    _order = "room_id, sequence, name"

    name = fields.Char(string="Nom", required=True, translate=False)
    sequence = fields.Integer(string="Séquence", default=10)
    active = fields.Boolean(
        string="Ouvert",
        default=True,
        help="Un poste fermé ne sert plus et sort du calcul de l'attente. "
             "C'est le réglage à toucher quand quelqu'un part en pause.",
    )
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
        help="Ce que l'écran annonce quand il appelle vers ce poste. "
             "Vide, il annonce le nom du poste.",
    )

    entry_id = fields.Many2one(
        "bf.waiting.entry",
        string="Présence en cours",
        compute="_compute_entry_id",
        store=False,
    )
    state = fields.Selection(
        selection=[("libre", "Libre"), ("occupe", "Occupé")],
        string="État",
        compute="_compute_entry_id",
        store=False,
    )

    @api.depends("room_id.entry_ids.state", "room_id.entry_ids.station_id")
    def _compute_entry_id(self):
        for poste in self:
            en_cours = poste.room_id.entry_ids.filtered(
                lambda e: e.station_id == poste and e.state in ("called", "serving")
            )
            poste.entry_id = en_cours[:1]
            poste.state = "occupe" if en_cours else "libre"

    def action_appeler_suivant(self):
        """Le geste le plus répété de la journée, en un clic.

        Prend la première présence de la file — l'urgence d'abord, puis l'ordre
        d'arrivée —, l'attache à ce poste et l'appelle. Un poste déjà occupé
        refuse : appeler quelqu'un pendant qu'on en sert un autre laisserait
        deux personnes debout devant la même porte.
        """
        self.ensure_one()
        if not self.active:
            raise UserError(_("Ce poste est fermé."))
        if self.state == "occupe":
            raise UserError(
                _("Ce poste sert déjà %(etiquette)s.", etiquette=self.entry_id.label)
            )
        file = self.room_id.entry_ids.filtered(lambda e: e.state == "waiting").sorted(
            key=lambda e: (-int(e.priority or "0"), e.arrived_at or fields.Datetime.now(), e.id)
        )
        if not file:
            raise UserError(_("Personne n'attend dans cette salle."))
        suivante = file[0]
        suivante.station_id = self
        suivante.action_appeler()
        return True

    def _nom_public(self):
        self.ensure_one()
        return (self.public_name or self.name or "").strip()
