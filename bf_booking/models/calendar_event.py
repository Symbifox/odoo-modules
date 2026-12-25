# Copyright 2026 Les services de consultation Blue Fox, Inc.
# License BUSL-1.1 (see LICENSE).
"""L'événement d'agenda d'une réservation."""

import pytz
from babel.dates import format_datetime

from odoo import Command, _, api, fields, models
from odoo.exceptions import UserError, ValidationError
from odoo.tools import clean_context

_FORMATS_INTERVALLE = {
    "dayname": "EEEE",
    "day": "d",
    "month": "MMMM y",
    "time": "HH:mm",
}


class CalendarEvent(models.Model):
    _inherit = "calendar.event"

    resource_booking_ids = fields.One2many(
        "resource.booking", "meeting_id", string="Réservations"
    )

    @api.constrains("resource_booking_ids", "start", "stop")
    def _check_bookings_scheduling(self):
        self.sudo().mapped("resource_booking_ids")._check_scheduling()

    def _verifier_reservations_modifiables(self):
        """Refuser de toucher un événement dont une réservation est figée (R11)."""
        figees = (
            self.sudo()
            .mapped("resource_booking_ids")
            .filtered(lambda b: not b.is_modifiable)
        )
        if figees:
            raise ValidationError(
                _(
                    "Le délai de modification de ces réservations est dépassé : %s",
                    ", ".join(figees.mapped("display_name")),
                )
            )

    @api.model_create_multi
    def create(self, vals_list):
        """Créer les événements, puis faire suivre ceux des réservations liées.

        Une réservation liée à la création (« Planifier » : l'agenda reçoit
        `default_resource_booking_ids`) reçoit son `meeting_id` PENDANT que
        l'événement naît. Sa synchronisation (R17) réécrivait alors cet
        événement à moitié créé, et l'ORM refusait (`AssertionError` sur la
        description, mesuré avec la famille). Elle attend donc la
        fin de la création.
        """
        self._refuser_une_reservation_deja_planifiee(vals_list)
        naissance = self.with_context(bf_booking_evenement_naissant=True)
        crees = [None] * len(vals_list)
        ordinaires = [
            i for i, vals in enumerate(vals_list) if "resource_booking_ids" not in vals
        ]
        if ordinaires:
            lot = super(CalendarEvent, naissance).create(
                [vals_list[i] for i in ordinaires]
            )
            for i, evenement in zip(ordinaires, lot, strict=True):
                crees[i] = evenement
        for i, vals in enumerate(vals_list):
            if crees[i] is not None:
                continue
            crees[i] = super(
                CalendarEvent,
                naissance.with_context(
                    # En commandes : une liste d'ids, un tuple ou un recordset
                    # se lit comme un `Command.set`.
                    resource_booking_ids=self._commandes_de_reservations(
                        vals["resource_booking_ids"]
                    ),
                    mail_notify_author=True,
                ),
            ).create([vals])
        evenements = self.browse([evenement.id for evenement in crees])
        # En sudo pour TROUVER les réservations : qui crée un événement sans
        # droit sur les réservations ne doit pas tomber sur une AccessError.
        # La synchronisation, elle, se fait au nom de l'usager, comme avant,
        # et sans les valeurs par défaut de l'agenda.
        #
        # Les participants qu'elle ajoute naissent avec l'événement : le
        # contexte nomme donc les réservations, comme pour une création
        # ordinaire (7.1), et l'usager d'une combinaison attribuée
        # automatiquement n'est pas accepté d'office. Sans lui, le repli sur
        # l'événement existant l'acceptait.
        #
        # Un événement à la fois, chacun avec SES réservations : quand un seul
        # appel en crée plusieurs, l'usager d'une combinaison choisie à la
        # main sur l'un ne doit pas être accepté d'office sur un autre.
        Booking = self.env["resource.booking"].with_context(
            clean_context(self.env.context)
        )
        for evenement in evenements:
            liees = evenement.sudo().resource_booking_ids
            if liees:
                Booking.with_context(
                    resource_booking_ids=[Command.set(liees.ids)],
                ).browse(liees.ids)._sync_meeting()
        return evenements

    def _refuser_une_reservation_deja_planifiee(self, vals_list):
        """Une réservation déjà planifiée ne se lie pas à un nouvel événement.

        L'agenda ouvert par « Planifier » garde `default_resource_booking_ids` :
        un deuxième événement créé dans la même vue y déplaçait la réservation,
        et le premier restait au nom du client, client invité. Pour changer
        l'heure, on déplace l'événement.

        De même, une réservation ne se lie pas à deux événements créés
        ensemble : elle finissait sur le dernier, et les autres restaient en
        base sans elle, leurs invitations déjà parties (API seulement : deux
        événements qui la nomment, ou deux événements ordinaires sous
        `default_resource_booking_ids`).
        """
        defaut = self.env.context.get("default_resource_booking_ids")
        ids = set()
        doublons = set()
        for vals in vals_list:
            commandes = self._commandes_de_reservations(
                vals.get("resource_booking_ids", defaut)
            )
            liees = set()
            for commande in commandes:
                if not isinstance(commande, (list, tuple)) or not commande:
                    continue
                if commande[0] == 6:
                    liees.update(commande[2] or [])
                elif commande[0] == 4:
                    liees.add(commande[1])
            doublons |= ids & liees
            ids |= liees
        if not ids:
            return
        if self.env["resource.booking"].sudo().browse(doublons).exists():
            raise UserError(
                _(
                    "Une réservation ne se lie qu'à un seul événement : "
                    "créez un événement par réservation."
                )
            )
        planifiees = (
            self.env["resource.booking"]
            .sudo()
            .browse(ids)
            .exists()
            .filtered("meeting_id")
        )
        if planifiees:
            raise UserError(
                _(
                    "Cette réservation est déjà planifiée. Pour changer son heure, "
                    "déplacez son événement dans l'agenda."
                )
            )

    @api.model
    def _commandes_de_reservations(self, valeur):
        """La valeur de `resource_booking_ids` en commandes, comme l'ORM la lit.

        L'ORM accepte aussi une liste d'ids, un tuple ou un recordset, et les
        lit comme un `Command.set` : sans cela, les gardes ci-dessus ne
        voyaient aucune réservation.
        """
        if isinstance(valeur, tuple):
            return [Command.set(valeur)]
        if isinstance(valeur, models.BaseModel) and valeur._name == "resource.booking":
            return [Command.set(valeur._ids)]
        # Une liste de dicts est une suite de `Command.create` : rien à lier.
        if (
            isinstance(valeur, list)
            and valeur
            and not isinstance(valeur[0], (list, tuple, dict))
        ):
            return [Command.set(tuple(valeur))]
        return valeur or []

    def write(self, vals):
        avant = {evenement.id: (evenement.start, evenement.stop) for evenement in self}
        result = super().write(vals)
        if {"start", "stop", "start_date", "stop_date", "allday", "duration"} & set(
            vals
        ):
            deplaces = self.filtered(lambda e: avant.get(e.id) != (e.start, e.stop))
            deplaces._verifier_reservations_modifiables()
        return result

    def unlink(self):
        self._verifier_reservations_modifiables()
        return super().unlink()

    def _sync_activities(self, fields):
        """Odoo vient de dater les activités de l'événement au jour de la
        personne qui ÉCRIT (``start``), ou de les réassigner à l'organisateur
        sans changer leur échéance (``user_id``) : celles d'une réservation
        reprennent le jour de leur assignée. La réservation
        réécrit ``start`` et ``user_id`` sur son événement à chaque
        enregistrement, et l'événement peut aussi être déplacé ou changer
        d'organisateur dans l'agenda, sans passer par la réservation.

        En ``sudo`` : la personne a le droit d'écrire l'événement mais peut ne
        pas lire la réservation. Les valeurs écrites sur les activités en
        découlent (jour du début, événement de la réservation) : elle ne les
        choisit pas.
        """
        super()._sync_activities(fields)
        if {"start", "user_id"} & set(fields):
            self.sudo().mapped("resource_booking_ids").filtered(
                "start"
            )._sync_activities()

    def _participants_acceptes_d_office(self):
        """Les partenaires à faire naître « acceptés » : les usagers d'une combinaison
        choisie à la main (7.1)."""
        Booking = self.env["resource.booking"]
        Combinaison = self.env["resource.booking.combination"]
        # Toutes les formes que l'ORM lit comme un lien comptent : une liste
        # d'ids, un tuple, un recordset (lus comme un `set`) et `link`. Seul
        # `Command.set` faisait accepter d'office.
        commandes = self._commandes_de_reservations(
            self.env.context.get("resource_booking_ids")
        )
        partenaires = self.env["res.partner"]
        if commandes:
            for commande in commandes:
                if not isinstance(commande, (list, tuple)):
                    continue
                if commande[0] == 0:
                    # Une création désigne les usagers de SA combinaison, comme
                    # les autres formes. Elle acceptait son `partner_id`, le
                    # demandeur, qui n'avait pas répondu.
                    valeurs = commande[2] or {}
                    if valeurs.get("combination_auto_assign", True):
                        continue
                    combinaison = valeurs.get("combination_id") or []
                    if isinstance(combinaison, models.BaseModel):
                        combinaison = combinaison.ids
                    partenaires |= (
                        Combinaison.sudo()
                        .browse(combinaison)
                        .resource_ids.user_id.partner_id
                    )
                elif commande[0] in (4, 6):
                    ids = commande[2] if commande[0] == 6 else [commande[1]]
                    manuelles = (
                        Booking.sudo()
                        .browse(ids or [])
                        .filtered(lambda b: not b.combination_auto_assign)
                    )
                    partenaires |= (
                        manuelles.combination_id.resource_ids.user_id.partner_id
                    )
            return partenaires
        # Repli : un événement qui existe déjà (participants ajoutés après coup).
        # Même règle que le contexte : seules les combinaisons choisies à la main
        # (18.0.2.2.7). Le repli acceptait aussi la personne d'une
        # attribution automatique quand elle changeait sur un événement existant.
        if self:
            reservations = (
                self.sudo()
                .mapped("resource_booking_ids")
                .filtered(lambda b: not b.combination_auto_assign)
            )
            partenaires |= reservations.combination_id.resource_ids.user_id.partner_id
        return partenaires

    def _attendees_values(self, partner_commands):
        commandes = super()._attendees_values(partner_commands)
        acceptes = self._participants_acceptes_d_office()
        if not acceptes:
            return commandes
        for commande in commandes:
            if commande[0] == 0 and commande[2].get("partner_id") in acceptes.ids:
                commande[2]["state"] = "accepted"
        return commandes

    def get_interval(self, interval, tz=None):
        """Une partie de l'heure de début (jour, nom du jour, mois, heure).

        Sert aux avis.

        Le fuseau est celui de l'horaire du type de la réservation liée, s'il y
        en a une ; sinon, celui qu'on demande.
        """
        self.ensure_one()
        fuseau_type = (
            self.sudo().resource_booking_ids[:1].type_id.resource_calendar_id.tz
        )
        fuseau = fuseau_type or tz
        parent = getattr(super(), "get_interval", None)
        if parent:
            return parent(interval, tz=fuseau)
        debut = pytz.utc.localize(self.start)
        if fuseau and not self.allday:
            debut = debut.astimezone(pytz.timezone(fuseau))
        langue = self.env.context.get("lang") or self.env.user.lang or "en_US"
        return format_datetime(
            debut, _FORMATS_INTERVALLE.get(interval, interval), locale=langue
        )
