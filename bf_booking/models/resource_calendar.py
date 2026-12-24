# Copyright 2026 Les services de consultation Blue Fox, Inc.
# License BUSL-1.1 (see LICENSE).
"""Horaires et ressources : les rendez-vous déjà pris comptent comme des absences.

Changer un horaire ou une ressource ne doit pas faire sortir une réservation
déjà placée de ses disponibilités : deux contraintes `_check_bookings_scheduling`
cherchent les réservations concernées et les contrôlent. Les contraintes du même
nom sur la combinaison et le type passent aussi par `_controler_en_sudo`.

Le contrôle n'a pas à dépendre de qui écrit : il est fait en sudo, entier. Au nom
de l'usager courant, un usager sans groupe Réservations (un agent RH qui crée un
employé, un administrateur qui crée une société ou retouche un horaire de
travail) levait une AccessError, et toute l'écriture tombait ; un usager à qui
une règle cache une partie des réservations ne contrôlait que celles qu'il
voyait.

⚠️ Le refus de `_check_scheduling` NOMME chaque réservation en conflit. Qui ne
peut pas lire TOUTES les réservations en cause reçoit donc un refus générique ;
la décision, elle, reste la même. Un appel déjà en sudo (la famille rejoue la
contrainte ainsi, puis choisit elle-même son message) reçoit le refus tel quel.
"""

import pytz

from odoo import _, api, fields, models
from odoo.exceptions import UserError, ValidationError

from odoo.addons.resource.models.utils import Intervals

from .resource_booking import _availability_is_fitting


class Busy(Exception):
    """Signal : la ressource est occupée par l'événement examiné."""


def _utc_naif(valeur):
    return valeur.astimezone(pytz.utc).replace(tzinfo=None)


def _controler_en_sudo(enregistrements, domaine):
    """Contrôler en sudo les réservations de `domaine`, sans rien en dévoiler.

    Un appel déjà en sudo laisse passer le refus tel quel. Sinon, l'usager qui
    ne peut pas lire toutes les réservations contrôlées reçoit un refus qui
    n'en nomme aucune.
    """
    reservations = enregistrements.env["resource.booking"].sudo().search(domaine)
    try:
        reservations._check_scheduling()
    except ValidationError:
        if enregistrements.env.su or reservations.with_env(
            enregistrements.env
        ).has_access("read"):
            raise
        raise ValidationError(
            enregistrements.env._(
                "Modification refusée : des rendez-vous déjà réservés ne tiendraient "
                "plus dans les heures libres de la ressource.\n"
                "Demandez à un gestionnaire des rendez-vous de les déplacer d'abord."
            )
        ) from None


class ResourceCalendar(models.Model):
    _inherit = "resource.calendar"

    @api.constrains("attendance_ids", "leave_ids", "global_leave_ids", "tz")
    def _check_bookings_scheduling(self):
        """Un horaire retouché ne doit pas déloger une réservation confirmée à venir."""
        _controler_en_sudo(
            self,
            [
                ("state", "=", "confirmed"),
                ("stop", ">=", fields.Datetime.now()),
                "|",
                ("combination_id.forced_calendar_id", "in", self.ids),
                ("combination_id.resource_ids.calendar_id", "in", self.ids),
            ],
        )

    @api.model
    def _calendar_event_busy_intervals(
        self, start_dt, end_dt, resource, analyzed_booking_id
    ):
        """Les heures où des événements d'agenda retiennent cette ressource.

        Deux sources d'événements, cherchées l'une après l'autre puis réunies :
        ceux des réservations dont la combinaison compte la ressource, et, pour
        une ressource qui est un usager actif, ceux de son propre agenda (il
        organise, ou il participe sans avoir décliné). L'événement de la
        réservation analysée est toujours mis de côté.
        """
        Evenement = self.env["calendar.event"]
        if not resource:
            return Intervals([])
        fenetre = [
            ("active", "=", True),
            ("start", "<", _utc_naif(end_dt)),
            ("stop", ">", _utc_naif(start_dt)),
        ]
        # Une réservation archivée (annulée) ne retient rien, même si elle a
        # gardé son événement : la famille le garde exprès, marqué
        # annulé et libre.
        par_reservation = Evenement.search(
            fenetre
            + [
                (
                    "resource_booking_ids",
                    "any",
                    [
                        ("active", "=", True),
                        ("combination_id.resource_ids", "in", resource.ids),
                    ],
                )
            ]
        )
        par_agenda = Evenement
        usager = resource.user_id if resource.resource_type == "user" else None
        if usager and usager.active:
            par_agenda = Evenement.search(
                fenetre
                + [
                    "|",
                    ("user_id", "=", usager.id),
                    (
                        "attendee_ids",
                        "any",
                        [
                            ("partner_id", "=", usager.partner_id.id),
                            ("state", "!=", "declined"),
                        ],
                    ),
                ]
            )
        retenus = (par_reservation | par_agenda).filtered(
            lambda ev: analyzed_booking_id not in ev.resource_booking_ids.ids
        )
        fuseau = start_dt.tzinfo or pytz.utc
        rien = self.env["resource.calendar.leaves"]
        return Intervals(
            [
                (
                    pytz.utc.localize(ev.start).astimezone(fuseau),
                    pytz.utc.localize(ev.stop).astimezone(fuseau),
                    rien,
                )
                for ev in retenus
            ]
        )

    def _leave_intervals_batch(
        self, start_dt, end_dt, resources=None, domain=None, tz=None, any_calendar=False
    ):
        """Pendant l'analyse d'une réservation, les rendez-vous sont des absences."""
        absences = super()._leave_intervals_batch(
            start_dt,
            end_dt,
            resources=resources,
            domain=domain,
            tz=tz,
            any_calendar=any_calendar,
        )
        analysee = self.env.context.get("analyzing_booking")
        if analysee is None or analysee is False or not resources:
            return absences
        for ressource in resources:
            occupe = self._calendar_event_busy_intervals(
                start_dt, end_dt, ressource, analysee
            )
            if occupe:
                absences[ressource.id] = absences[ressource.id] | occupe
        return absences


class ResourceResource(models.Model):
    _inherit = "resource.resource"

    @api.constrains("calendar_id", "resource_type", "tz", "user_id")
    def _check_bookings_scheduling(self):
        """Une ressource retouchée ne déloge pas les réservations qui la tiennent."""
        _controler_en_sudo(self, [("combination_id.resource_ids", "in", self.ids)])

    @api.ondelete(at_uninstall=False)
    def _unlink_except_planned_bookings(self):
        """Refuser de supprimer une ressource qu'une réservation planifiée tient.

        La base retire la ressource de ses combinaisons (table de liaison,
        `ON DELETE CASCADE`) sans passer par l'ORM : aucune contrainte ne le
        voit. La réservation restait planifiée sur une combinaison vidée de
        cette ressource, et son créneau ne la retenait plus. Même
        portée que la garde de la combinaison : toute réservation qui a un
        événement, archivée comprise, cherchée en sudo. Le refus n'en nomme
        aucune. Supprimer un employé supprime sa ressource : il est refusé de
        même.
        """
        planifiees = (
            self.env["resource.booking"]
            .sudo()
            .with_context(active_test=False)
            .search_count(
                [
                    ("combination_id.resource_ids", "in", self.ids),
                    ("meeting_id", "!=", False),
                ],
                limit=1,
            )
        )
        if planifiees:
            raise UserError(
                _(
                    "Cette ressource fait partie d'une combinaison qui tient encore "
                    "des réservations planifiées. Déplanifiez-les ou donnez-leur une "
                    "autre combinaison avant de la supprimer."
                )
            )

    def write(self, vals):
        if "active" in vals and not vals["active"]:
            # Le droit d'abord : sans lui, le refus dirait à qui ne peut pas
            # écrire qu'une réservation tient la ressource.
            self.check_access("write")
            self.filtered("active")._check_archive_except_upcoming_bookings()
        return super().write(vals)

    def _check_archive_except_upcoming_bookings(self):
        """Refuser d'archiver une ressource qu'une réservation à venir tient.

        Archivée, la ressource sortait de sa combinaison à la lecture
        (`active_test`) : la réservation restait planifiée, le rendez-vous
        restait pris au nom d'une ressource partie, sans refus ni avis.
        Archiver un employé archive sa ressource (champ lié) : il
        est refusé de même. Portée de la garde de suppression, moins le passé :
        une réservation dont l'événement est fini ne retient pas, sans quoi
        une ressource qui a servi ne s'archiverait plus jamais. Une réservation
        archivée (annulée) ne retient pas non plus ; une
        combinaison archivée, si. Le refus n'en nomme aucune.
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
                    ("combination_id.resource_ids", "in", self.ids),
                    ("meeting_id.stop", ">", fields.Datetime.now()),
                ],
                limit=1,
            )
        )
        if a_venir:
            raise UserError(
                _(
                    "Cette ressource fait partie d'une combinaison qui tient encore "
                    "des réservations planifiées à venir. Déplanifiez-les ou "
                    "donnez-leur une autre combinaison avant de l'archiver."
                )
            )

    def is_available(self, start_dt, end_dt, domain=None, tz=None):
        """Vrai si la ressource est libre sur tout le créneau, rendez-vous compris."""
        self.ensure_one()
        horaire = self.calendar_id
        if not horaire:
            return False
        libre = horaire.with_context(analyzing_booking=-1)._work_intervals_batch(
            start_dt, end_dt, self, domain=domain, tz=tz
        )[self.id]
        return _availability_is_fitting(libre, start_dt, end_dt)
