# Copyright 2026 Les services de consultation Blue Fox, Inc.
# License BUSL-1.1 (see LICENSE).
"""Les combinaisons de ressources et leur lien aux types.

Une combinaison, ce sont des ressources qu'une réservation occupe en même
temps : elle n'est libre que si chacune l'est.
"""

from functools import reduce

from odoo import _, api, fields, models
from odoo.exceptions import UserError

from odoo.addons.resource.models.utils import Intervals

from .resource_calendar import _controler_en_sudo


class ResourceBookingCombination(models.Model):
    _name = "resource.booking.combination"
    _description = "Combinaison de ressources"

    active = fields.Boolean(string="Active", default=True)
    resource_ids = fields.Many2many(
        "resource.resource",
        string="Ressources",
        required=True,
        help="Les ressources qu'une réservation occupe en même temps. "
        "La combinaison n'est libre que si chacune l'est.",
    )
    forced_calendar_id = fields.Many2one(
        "resource.calendar",
        string="Horaire imposé",
        index=True,
        help="Rempli, il remplace l'horaire de chaque ressource de la combinaison.",
    )
    name = fields.Char(string="Nom", compute="_compute_name", store=True)
    booking_ids = fields.One2many(
        "resource.booking", "combination_id", string="Réservations"
    )
    type_rel_ids = fields.One2many(
        "resource.booking.type.combination.rel",
        "combination_id",
        string="Types qui l'offrent",
    )
    booking_count = fields.Integer(
        string="Nombre de réservations", compute="_compute_booking_count"
    )
    type_count = fields.Integer(string="Nombre de types", compute="_compute_type_count")

    @api.depends("resource_ids.name", "forced_calendar_id.name")
    def _compute_name(self):
        for combinaison in self:
            nom = " + ".join(sorted(combinaison.resource_ids.mapped("name")))
            if combinaison.forced_calendar_id:
                nom = _(
                    "%(ressources)s (horaire imposé : %(horaire)s)",
                    ressources=nom,
                    horaire=combinaison.forced_calendar_id.name,
                )
            combinaison.name = nom

    def _compter(self, modele, champ):
        return dict(
            self.env[modele]._read_group(
                [(champ, "in", self.ids)], [champ], ["__count"]
            )
        )

    def _compute_booking_count(self):
        comptes = self._compter("resource.booking", "combination_id")
        for combinaison in self:
            combinaison.booking_count = comptes.get(combinaison, 0)

    def _compute_type_count(self):
        comptes = self._compter(
            "resource.booking.type.combination.rel", "combination_id"
        )
        for combinaison in self:
            combinaison.type_count = comptes.get(combinaison, 0)

    @api.constrains("booking_ids", "forced_calendar_id", "resource_ids")
    def _check_bookings_scheduling(self):
        """Une combinaison retouchée ne déloge pas ses réservations.

        En sudo, comme les horaires et les ressources (`resource_calendar.py`) :
        une règle qui cache à l'usager une partie des réservations, celle des
        sociétés surtout, ne doit pas les soustraire au contrôle.
        """
        _controler_en_sudo(self, [("combination_id", "in", self.ids)])

    def write(self, vals):
        # Une combinaison pas encore enregistrée (NewId) n'a rien en base à
        # relire : l'invalidation jetterait les valeurs de son cache.
        if "resource_ids" not in vals or not all(self._ids):
            return super().write(vals)
        avant = self._lire_les_ressources()
        resultat = super().write(vals)
        apres = self._lire_les_ressources()
        # On compte ce que lit R12 : les ressources actives, quel que soit le
        # contexte de l'appelant (sous `active_test=False`, une remplaçante
        # archivée comptait).
        self.browse(
            [
                ident
                for ident, ressources in apres.items()
                if len(ressources.filtered("active"))
                < len(avant[ident].filtered("active"))
            ]
        )._check_shrink_except_upcoming_bookings()
        return resultat

    def _lire_les_ressources(self):
        """Les ressources de chaque combinaison, archivées comprises, relues en base.

        En sudo : le compte doit voir aussi les ressources que la règle des
        sociétés cache à l'usager. Invalidé avant : une lecture antérieure, en
        sudo ou au nom de l'usager, a pu laisser au cache une liste qui n'est
        pas celle de la base.
        """
        combinaisons = self.sudo().with_context(active_test=False)
        combinaisons.invalidate_recordset(["resource_ids"])
        lues = {c.id: c.resource_ids for c in combinaisons}
        # Et après : rien de cette lecture ne reste au cache. L'écriture de
        # l'usager y reprendrait la liste entière, et `Command.set` de ce qu'il
        # voit retirait la ressource que la règle lui cache. Relue en base à
        # son nom, la liste est filtrée par la règle : la ressource cachée
        # reste.
        combinaisons.invalidate_recordset(["resource_ids"])
        return lues

    def _check_shrink_except_upcoming_bookings(self):
        """Refuser qu'une combinaison que tient une réservation à venir rétrécisse.

        Retirer une ressource sans la remplacer était accepté : la réservation
        restait planifiée sur le reste de la combinaison, le créneau ne
        retenait plus la ressource retirée, et une autre réservation pouvait la
        prendre à la même heure, sans refus ni avis. R12 ne le voit
        pas : moins de ressources, c'est toujours libre. Seul le retrait pur
        est refusé (la combinaison rétrécit) ; un remplacement passe par R12,
        qui contrôle la remplaçante. On compte ce que lit R12 : les ressources
        actives. Portée de la garde d'archivage d'une ressource :
        réservation active dont l'événement n'est pas fini, cherchée en sudo,
        combinaison archivée comprise. Le passé ne retient pas, une réservation
        archivée (annulée) non plus. Le refus n'en nomme aucune ;
        `write` a déjà contrôlé le droit d'écrire.
        """
        if not self:
            return
        a_venir = (
            self.env["resource.booking"]
            .sudo()
            .with_context(active_test=False)
            .search_count(
                [
                    ("active", "=", True),
                    ("combination_id", "in", self.ids),
                    ("meeting_id.stop", ">", fields.Datetime.now()),
                ],
                limit=1,
            )
        )
        if a_venir:
            raise UserError(
                _(
                    "Cette combinaison tient encore des réservations planifiées à "
                    "venir : en retirer une ressource libérerait son créneau. "
                    "Remplacez-la, ou déplanifiez ces réservations ou donnez-leur "
                    "une autre combinaison d'abord."
                )
            )

    @api.ondelete(at_uninstall=False)
    def _unlink_except_planned_bookings(self):
        """Refuser de supprimer une combinaison qui tient une réservation planifiée.

        La base vide `combination_id` des réservations (`ON DELETE SET NULL`)
        sans passer par l'ORM : aucune contrainte Python ne le voit. Jusqu'en
        18.0.2.2.1, la contrainte SQL `combination_required_if_event` refusait ;
        sans elle, la réservation restait planifiée sans ressource et le
        créneau se libérait. Même portée que
        cette contrainte : toute réservation qui a un événement, archivée
        comprise, cherchée en sudo. Le refus n'en nomme aucune.
        """
        planifiees = (
            self.env["resource.booking"]
            .sudo()
            .with_context(active_test=False)
            .search_count(
                [("combination_id", "in", self.ids), ("meeting_id", "!=", False)],
                limit=1,
            )
        )
        if planifiees:
            raise UserError(
                _(
                    "Cette combinaison tient encore des réservations planifiées. "
                    "Déplanifiez-les ou donnez-leur une autre combinaison avant de "
                    "la supprimer, ou archivez-la."
                )
            )

    def _porteuses_d_une_ressource_archivee(self):
        """Celles de ces combinaisons qui portent une ressource archivée.

        Cherché en base, en sudo et sous `active_test=False` : la lecture de
        `resource_ids` cache justement les ressources archivées. Un `NewId`
        compte pour l'enregistrement dont il est la copie.
        """
        origines = {c: c._origin.id for c in self if c._origin.id}
        if not origines:
            return self.browse()
        trouvees = set(
            self.sudo()
            .with_context(active_test=False)
            .search(
                [
                    ("id", "in", list(origines.values())),
                    ("resource_ids.active", "=", False),
                ]
            )
            .ids
        )
        return self.filtered(lambda c: origines.get(c) in trouvees)

    def _get_intervals(self, start_dt, end_dt):
        """Les heures où toutes les ressources d'une combinaison sont libres (R24).

        Union sur les combinaisons de ``self`` ; chaque intervalle porte le jeu
        entier des combinaisons analysées. Une combinaison qui porte une
        ressource archivée n'est jamais libre : la lecture ne montre plus cette
        ressource, et la combinaison se réservait au nom d'une ressource partie.
        """
        cadre = Intervals([(start_dt, end_dt, self)])
        archivees = self._porteuses_d_une_ressource_archivee()

        def heures_de(combinaison, ressource):
            horaire = combinaison.forced_calendar_id or ressource.calendar_id
            if not horaire:
                return Intervals([])
            return horaire._work_intervals_batch(start_dt, end_dt, ressource)[
                ressource.id
            ]

        def libre(combinaison):
            if combinaison in archivees:
                return Intervals([])
            return reduce(
                lambda acquis, ressource: acquis & heures_de(combinaison, ressource),
                combinaison.resource_ids,
                cadre,
            )

        return reduce(
            lambda union, combinaison: union | libre(combinaison),
            self.with_context(exclude_public_holidays=True),
            Intervals([]),
        )

    def _action_reservations(self):
        return self.env["ir.actions.actions"]._for_xml_id(
            "bf_booking.resource_booking_action"
        )

    def action_open_bookings(self):
        self.ensure_one()
        action = self._action_reservations()
        action["domain"] = [("combination_id", "=", self.id)]
        action["context"] = {
            "default_combination_id": self.id,
            "default_combination_auto_assign": False,
        }
        return action

    def action_open_resource_booking_types(self):
        self.ensure_one()
        action = self.env["ir.actions.actions"]._for_xml_id(
            "bf_booking.resource_booking_type_action"
        )
        action["domain"] = [("combination_rel_ids.combination_id", "=", self.id)]
        action["context"] = {}
        return action


class ResourceBookingTypeCombinationRel(models.Model):
    _name = "resource.booking.type.combination.rel"
    _description = "Combinaison offerte par un type de réservation"
    _order = "sequence"

    sequence = fields.Integer(string="Séquence", required=True, index=True, default=100)
    combination_id = fields.Many2one(
        "resource.booking.combination",
        string="Combinaison",
        required=True,
        index=True,
        ondelete="cascade",
    )
    type_id = fields.Many2one(
        "resource.booking.type",
        string="Type",
        required=True,
        index=True,
        ondelete="cascade",
    )
    type_name = fields.Char(related="type_id.name", string="Nom du type")

    @api.depends("combination_id.name")
    def _compute_display_name(self):
        for combinaison in self:
            combinaison.display_name = combinaison.combination_id.display_name
