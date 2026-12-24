# Copyright 2026 Les services de consultation Blue Fox, Inc.
# License BUSL-1.1 (see LICENSE).
"""La réservation : un demandeur, un type, une combinaison de ressources, un créneau."""

import calendar
from collections import defaultdict
from datetime import date, datetime, time, timedelta

import pytz
from dateutil.relativedelta import relativedelta
from markupsafe import Markup

from odoo import Command, _, api, fields, models
from odoo.exceptions import ValidationError

from odoo.addons.resource.models.utils import Intervals

#: Une heure de fin de journée qu'Odoo écrit pour « 24:00 ».
_FIN_DE_JOURNEE = time.max
#: Échéance donnée aux activités d'une réservation qui n'a pas encore d'heure.
_SANS_ECHEANCE = relativedelta(years=1000)


def _souder(intervalles):
    """Les intervalles triés, ceux qui se touchent soudés en un seul.

    Une fin à 23:59:59.999999 vaut minuit : c'est ainsi qu'Odoo termine une
    présence qui va jusqu'à 24 h, et sans cette lecture deux journées
    consécutives resteraient séparées d'une microseconde.
    """
    soudes = []
    for debut, fin, quoi in sorted(intervalles, key=lambda i: (i[0], i[1])):
        if fin.timetz().replace(tzinfo=None) == _FIN_DE_JOURNEE:
            fin = fin + timedelta(microseconds=1)
        if soudes and debut <= soudes[-1][1]:
            precedent = soudes[-1]
            soudes[-1] = (precedent[0], max(precedent[1], fin), precedent[2])
        else:
            soudes.append((debut, fin, quoi))
    return soudes


def _availability_is_fitting(available_intervals, start_dt, end_dt):
    """Vrai quand un seul bloc de disponibilité couvre tout [start_dt, end_dt]."""
    return any(
        debut <= start_dt and end_dt <= fin
        for debut, fin, _quoi in _souder(available_intervals)
    )


def _heures_minutes(heures):
    """« HH:MM » pour un nombre d'heures décimal."""
    minutes = round((heures or 0.0) * 60)
    heures_entieres, reste = divmod(minutes, 60)
    return f"{heures_entieres:02d}:{reste:02d}"


class ResourceBooking(models.Model):
    _name = "resource.booking"
    _inherit = ("mail.thread", "mail.activity.mixin", "portal.mixin")
    _description = "Réservation"
    _order = "start desc"
    _sql_constraints = (
        (
            "unique_meeting_id",
            "UNIQUE(meeting_id)",
            "Un événement ne peut appartenir qu'à une seule réservation.",
        ),
    )

    active = fields.Boolean(string="Active", default=True)
    name = fields.Char(string="Titre", index=True)
    description = fields.Html(string="Description")
    type_id = fields.Many2one(
        "resource.booking.type",
        string="Type",
        required=True,
        index=True,
        ondelete="cascade",
        tracking=True,
    )
    categ_ids = fields.Many2many("calendar.event.type", string="Étiquettes")
    partner_ids = fields.Many2many(
        "res.partner",
        "res_partner_resource_booking_rel",
        "resource_booking_id",
        "res_partner_id",
        string="Participants",
        required=True,
        tracking=True,
    )
    # Stocké depuis 18.0.2.1.0. Calculé, il valait ``partner_ids[:1]``,
    # qui suit l'ordre de `res.partner` (« Société, Nom », puis id) et non
    # l'ordre d'ajout : la personne qui a réservé cédait sa place à tout
    # participant dont le nom triait avant le sien, et c'est à lui que
    # partaient confirmation, rappels et liens à jeton.
    partner_id = fields.Many2one(
        "res.partner",
        string="Demandeur",
        compute="_compute_partner_id",
        inverse="_inverse_partner_id",
        store=True,
        readonly=False,
        precompute=True,
        index=True,
        help="La personne qui a réservé : c'est à elle que partent les "
        "courriels du rendez-vous. Par défaut, le premier participant "
        "inscrit ; il le reste tant qu'il est participant.",
    )
    user_id = fields.Many2one(
        "res.users",
        string="Organisateur",
        compute="_compute_user_id",
        store=True,
        readonly=False,
        index=True,
        tracking=True,
        default=lambda self: self.env.user,
    )
    combination_id = fields.Many2one(
        "resource.booking.combination",
        string="Combinaison de ressources",
        compute="_compute_combination_id",
        store=True,
        readonly=False,
        index=True,
        tracking=True,
        copy=False,
        domain="[('type_rel_ids.type_id', '=', type_id)]",
    )
    combination_auto_assign = fields.Boolean(
        string="Attribution automatique",
        default=True,
        help="Cochée, la combinaison est choisie selon les disponibilités à chaque "
        "changement d'heure ou de type.",
    )
    bf_partenaires_engages_ids = fields.Many2many(
        "res.partner",
        "resource_booking_partenaires_engages_rel",
        "booking_id",
        "partner_id",
        string="Personnes engagées à l'événement",
        copy=False,
        readonly=True,
        help="Les personnes des ressources que la dernière synchronisation a "
        "mises à l'événement. Sert à retirer celle que la réservation n'engage "
        "plus, même quand la combinaison a changé sans passer par la "
        "réservation (événement déplacé dans l'agenda).",
    )
    meeting_id = fields.Many2one(
        "calendar.event",
        string="Événement",
        index=True,
        copy=False,
        ondelete="set null",
        context={"default_res_model": False, "default_res_id": False},
    )
    start = fields.Datetime(
        string="Début",
        compute="_compute_start",
        store=True,
        readonly=False,
        index=True,
        tracking=True,
        copy=False,
    )
    duration = fields.Float(
        string="Durée",
        compute="_compute_duration",
        store=True,
        readonly=False,
        tracking=True,
        help="En heures.",
    )
    stop = fields.Datetime(
        string="Fin",
        compute="_compute_stop",
        store=True,
        index=True,
        tracking=True,
        copy=False,
    )
    location = fields.Char(
        string="Lieu",
        compute="_compute_location",
        store=True,
        readonly=False,
    )
    videocall_location = fields.Char(
        string="Lien de la rencontre",
        compute="_compute_videocall_location",
        store=True,
        readonly=False,
    )
    requester_advice = fields.Text(
        string="Conseils au demandeur",
        related="type_id.requester_advice",
        readonly=True,
    )
    state = fields.Selection(
        [
            ("pending", "En attente"),
            ("scheduled", "Planifiée"),
            ("confirmed", "Confirmée"),
            ("canceled", "Annulée"),
        ],
        string="État",
        compute="_compute_state",
        store=True,
        index=True,
        tracking=True,
        default="pending",
    )
    is_overdue = fields.Boolean(string="Délai dépassé", compute="_compute_is_overdue")
    is_modifiable = fields.Boolean(
        string="Modifiable", compute="_compute_is_modifiable"
    )
    booking_activity_ids = fields.One2many(
        "mail.activity", "booking_id", string="Activités liées"
    )

    # ------------------------------------------------------------------
    # Champs calculés
    # ------------------------------------------------------------------

    @api.depends("partner_ids")
    def _compute_partner_id(self):
        """Le demandeur reste le même tant qu'il est participant.

        À la création (``precompute``), ``partner_ids`` est lu dans l'ordre des
        commandes reçues : le premier inscrit devient le demandeur. Ensuite,
        ajouter quelqu'un ne change rien ; on ne choisit un autre demandeur que
        si le sien n'est plus participant (`_bf_demandeur_par_defaut`).

        🔴 ``_origin`` partout : au ``precompute`` comme dans un formulaire, le
        calcul tourne sur un enregistrement neuf dont ``partner_ids`` porte des
        ``NewId``. Un ``NewId`` est FAUX : la colonne recevait NULL à chaque
        création, et un demandeur réel (un entier) n'était jamais « dans » des
        ``NewId``, ce qui le remplaçait au premier changement d'étiquette.
        """
        for reservation in self:
            demandeur = reservation.partner_id._origin
            if demandeur and demandeur in reservation._bf_participants():
                continue
            reservation.partner_id = reservation._bf_demandeur_par_defaut()

    def _bf_participants(self):
        """Tous les participants, archivés compris (``_origin``).

        ``partner_ids`` cache les contacts archivés (``active_test``) : un
        demandeur archivé n'y était plus « participant » et cédait sa place au
        prochain changement des participants. Archiver un contact ne
        le retire pas de la réservation.

        🔴 Relu en base pour une réservation enregistrée : en écrivant
        ``partner_ids`` (un ajout, par exemple), l'ORM bâtit la nouvelle valeur
        en cache à partir de la liste FILTRÉE, et le contact archivé en sort
        même sous ``active_test=False``, alors que la table le garde.
        """
        self.ensure_one()
        if isinstance(self.id, int):
            self.invalidate_recordset(["partner_ids"])
        return self.with_context(active_test=False).partner_ids._origin

    def _bf_demandeur_par_defaut(self):
        """Le demandeur à prendre quand il n'y en a pas (ou plus) : le premier
        participant, en enregistrement réel (``_origin``). Après la création,
        ``partner_ids`` suit l'ordre de `res.partner` : ce repli ne sert qu'au
        retrait du demandeur."""
        self.ensure_one()
        return self.partner_ids._origin[:1]

    def _inverse_partner_id(self):
        """Désigner un demandeur l'ajoute aux participants, sans retirer les
        autres (avant 18.0.2.1.0, la liste était remplacée par lui seul)."""
        for reservation in self:
            demandeur = reservation.partner_id._origin
            if demandeur and demandeur not in reservation._bf_participants():
                reservation.partner_ids = [Command.link(demandeur.id)]

    def _bf_combler_demandeur(self):
        """Un demandeur vidé à la main, alors qu'il reste des participants, est
        remplacé par le défaut : les courriels du rendez-vous n'auraient plus
        de destinataire.

        Une réservation répétée dans le recordset n'est comblée qu'une fois :
        chaque écriture réécrivait son événement."""
        uniques = self.browse(dict.fromkeys(self._ids))
        for reservation in uniques.filtered(
            lambda r: r.partner_ids and not r.partner_id
        ):
            reservation.partner_id = reservation._bf_demandeur_par_defaut()

    @api.depends("meeting_id.user_id")
    def _compute_user_id(self):
        for reservation in self:
            # R3 : l'usager courant n'est qu'une valeur par défaut ; un
            # organisateur vidé exprès reste vide.
            reservation.user_id = reservation.meeting_id.user_id or reservation.user_id

    @api.depends("meeting_id.start")
    def _compute_start(self):
        for reservation in self:
            # Une réservation enregistrée lit son heure sur l'événement ; une
            # réservation en saisie garde ce qu'on vient d'y écrire.
            if isinstance(reservation.id, int):
                reservation.start = reservation.meeting_id.start
            else:
                reservation.start = reservation.start

    @api.depends("type_id", "meeting_id.duration")
    def _compute_duration(self):
        for reservation in self:
            if not reservation._origin.id:
                reservation.duration = (
                    self.env.context.get("default_duration")
                    or reservation.type_id.duration
                )
            elif (
                not reservation.duration
                or reservation.type_id != reservation._origin.type_id
            ):
                reservation.duration = reservation.type_id.duration
            elif reservation.meeting_id:
                reservation.duration = reservation.meeting_id.duration
            else:
                reservation.duration = reservation.duration

    @api.depends("start", "duration")
    def _compute_stop(self):
        for reservation in self:
            if reservation.start and reservation.duration:
                # À la minute, comme l'agenda (`calendar.event._compute_stop`) :
                # la durée de l'événement est arrondie au centième d'heure
                # (20 min = 0,33 h), et une fin en heures tombait 12 s avant
                # celle de l'événement (18.0.2.2.7).
                reservation.stop = reservation.start + timedelta(
                    minutes=round(reservation.duration * 60)
                )
            else:
                reservation.stop = False

    def _valeur_du_type_ou_de_l_evenement(self, champ):
        """R9 : la valeur du type si le champ est vide ou le type changé.

        Sinon, celle de l'événement.
        """
        for reservation in self:
            if (
                not reservation[champ]
                or reservation.type_id != reservation._origin.type_id
            ):
                reservation[champ] = reservation.type_id[champ]
            elif reservation.meeting_id:
                reservation[champ] = reservation.meeting_id[champ]
            else:
                reservation[champ] = reservation[champ]

    @api.depends("type_id", "meeting_id.location")
    def _compute_location(self):
        self._valeur_du_type_ou_de_l_evenement("location")

    @api.depends("type_id", "meeting_id.videocall_location")
    def _compute_videocall_location(self):
        self._valeur_du_type_ou_de_l_evenement("videocall_location")

    @api.depends("start", "type_id", "combination_auto_assign")
    def _compute_combination_id(self):
        for reservation in self:
            if reservation.start and reservation.combination_auto_assign:
                reservation.combination_id = reservation._get_best_combination()
            else:
                reservation.combination_id = reservation.combination_id

    @api.depends("active", "meeting_id.attendee_ids.state")
    def _compute_state(self):
        devenues_confirmees = self.browse()
        for reservation in self:
            avant = reservation.state
            if not reservation.active:
                etat = "canceled"
            elif reservation.meeting_id:
                etat = "scheduled"
                for participant in reservation.meeting_id.attendee_ids:
                    if participant.partner_id in reservation.partner_ids:
                        if participant.state == "accepted":
                            etat = "confirmed"
                        break
            else:
                etat = "pending"
            reservation.state = etat
            if etat == "confirmed" and avant != "confirmed":
                devenues_confirmees |= reservation
        devenues_confirmees._check_scheduling()

    @api.depends("start", "type_id.modifications_deadline")
    def _compute_is_overdue(self):
        maintenant = fields.Datetime.now()
        for reservation in self:
            if not reservation.start:
                reservation.is_overdue = False
                continue
            limite = reservation.start - timedelta(
                hours=reservation.type_id.modifications_deadline
            )
            reservation.is_overdue = maintenant > limite

    @api.depends("is_overdue")
    @api.depends_context("uid", "using_portal")
    def _compute_is_modifiable(self):
        restreint = bool(
            self.env.context.get("using_portal")
        ) or not self.env.user.has_group("bf_booking.group_manager")
        for reservation in self:
            reservation.is_modifiable = not (reservation.is_overdue and restreint)

    # `partner_id` : stocké depuis 18.0.2.1.0, il peut changer sans
    # que `partner_ids` bouge, et `_nom_compose` le lit.
    @api.depends("name", "partner_ids", "partner_id", "type_id", "meeting_id")
    @api.depends_context("using_portal")
    def _compute_display_name(self):
        portail = self.env.context.get("using_portal")
        for reservation in self:
            if portail:
                nom = f"# {reservation.id or ''}"
                if reservation.name:
                    nom = f"{nom} - {reservation.name}"
            elif not reservation.name and isinstance(reservation.id, int):
                nom = reservation._nom_compose()
                if reservation.meeting_id:
                    nom = f"{nom} - {reservation.meeting_id.display_time}"
            else:
                nom = reservation.name or ""
            reservation.display_name = nom

    def _nom_compose(self):
        """« <demandeur> - <type> »."""
        self.ensure_one()
        demandeur = self.partner_id.display_name or ""
        return f"{demandeur} - {self.type_id.display_name or ''}"

    def _compute_access_url(self):
        super()._compute_access_url()
        for reservation in self:
            reservation.access_url = f"/my/bookings/{reservation.id}"

    # ------------------------------------------------------------------
    # Formulaire
    # ------------------------------------------------------------------

    @api.onchange("type_id")
    def _onchange_type_id_categ_ids(self):
        for reservation in self:
            reservation.categ_ids = reservation.type_id.categ_ids

    # ------------------------------------------------------------------
    # Disponibilités
    # ------------------------------------------------------------------

    def _contexte_d_analyse(self):
        """Le contexte de tout calcul de disponibilité de cette réservation."""
        numero = -1
        if len(self) == 1:
            if isinstance(self.id, int):
                numero = self.id
            elif self._origin.id:
                numero = self._origin.id
        return {"analyzing_booking": numero, "exclude_public_holidays": True}

    def _combinaisons_analysees(self, combination=None):
        """Celle qu'on désigne, sinon celle de la réservation, sinon celles du type.

        Moins celles qui portent une ressource archivée : elles ne sont jamais
        libres, même quand un module réécrit `_get_intervals` de la combinaison
        (un groupe « K parmi N ») ou relit ces combinaisons pour y ajouter des
        heures (les plages ouvertes).
        """
        combinaisons = (
            combination
            or self.combination_id
            or self.type_id.combination_rel_ids.combination_id
        )
        return combinaisons - combinaisons._porteuses_d_une_ressource_archivee()

    def _get_intervals(self, start_dt, end_dt, combination=None):
        """Les heures où cette réservation peut avoir lieu (R14)."""
        contexte = self._contexte_d_analyse()
        reservation = self.with_context(**contexte)
        type_reservation = reservation.type_id
        if not type_reservation:
            return Intervals([])
        horaire = type_reservation.resource_calendar_id
        dispo = horaire._work_intervals_batch(start_dt, end_dt)[False]
        if not dispo:
            return dispo
        combinaisons = reservation._combinaisons_analysees(combination)
        if not combinaisons:
            return Intervals([])
        return dispo & combinaisons.with_context(**contexte)._get_intervals(
            start_dt, end_dt
        )

    def _en_fuseau(self, valeur):
        """Un instant (naïf UTC ou déjà situé) dans le fuseau du contexte."""
        if valeur.tzinfo:
            valeur = valeur.astimezone(pytz.utc).replace(tzinfo=None)
        return fields.Datetime.context_timestamp(self, valeur)

    def _get_best_combination(self):
        """La première combinaison libre sur tout le créneau (R8)."""
        self.ensure_one()
        actuelle = self.combination_id
        if not self.start:
            return actuelle
        # Le passé n'est pas touché : une réservation finie garde la
        # combinaison qu'elle a tenue, même si une ressource en a été archivée
        # depuis (la retoucher la déplaçait, et invitait la remplaçante).
        if (
            actuelle
            and self.stop
            and self.stop < fields.Datetime.now()
            and actuelle._porteuses_d_une_ressource_archivee()
        ):
            return actuelle
        debut = self._en_fuseau(self.start)
        fin = self._en_fuseau(self.stop or self.start)
        candidates = actuelle | self.type_id._get_combinations_priorized()
        for combinaison in candidates:
            if _availability_is_fitting(
                self._get_intervals(debut, fin, combination=combinaison), debut, fin
            ):
                return combinaison
        if self.env.context.get("using_portal"):
            raise ValidationError(
                _(
                    "Aucune combinaison de ressources n'est libre pour ce créneau : %s",
                    self.env["calendar.event"]._get_display_time(
                        self.start, self.stop or self.start, self.duration, False
                    ),
                )
            )
        return self.env["resource.booking.combination"]

    @api.constrains("active", "combination_id", "meeting_id", "type_id")
    def _check_scheduling(self):
        """Une réservation planifiée tient dans les heures offertes (R12).

        Une réservation archivée est annulée : elle ne retient rien et n'a rien
        à tenir. La désarchiver la soumet de nouveau au contrôle.
        """
        planifiees = self.filtered(lambda b: b.meeting_id and b.active)
        sans_ressource = planifiees.filtered(
            lambda b: not b.with_context(active_test=False).combination_id.resource_ids
        )
        if sans_ressource:
            raise ValidationError(
                _(
                    "Aucune ressource n'est attribuée à :\n%s\n"
                    "Choisissez une combinaison parmi celles que le type offre.",
                    "\n".join(sans_ressource.mapped("display_name")),
                )
            )
        maintenant = fields.Datetime.now()
        a_venir = planifiees.filtered(
            lambda b: b.start and not (b.stop and b.stop < maintenant)
        )
        porteuses = a_venir.combination_id._porteuses_d_une_ressource_archivee()
        partie = a_venir.filtered(lambda b: b.combination_id in porteuses)
        if partie:
            raise ValidationError(
                _(
                    "Une ressource de la combinaison est archivée pour :\n%s\n"
                    "Choisissez une autre combinaison, ou désarchivez la ressource.",
                    "\n".join(partie.mapped("display_name")),
                )
            )
        hors_creneau = self.browse()
        for booking in a_venir:
            debut = booking._en_fuseau(booking.start)
            fin = booking._en_fuseau(booking.stop or booking.start)
            if not _availability_is_fitting(
                booking._get_intervals(debut, fin), debut, fin
            ):
                hors_creneau |= booking
        if hors_creneau:
            raise ValidationError(
                _(
                    "Créneau indisponible pour :\n%s\n"
                    "Vérifiez l'horaire du type, celui des ressources et leurs autres "
                    "rendez-vous.",
                    "\n".join(hors_creneau.mapped("display_name")),
                )
            )

    def _get_available_slots(self, start_dt, end_dt):
        """Les départs offerts entre start_dt et end_dt, par jour (R15)."""
        self.ensure_one()
        maintenant = self._en_fuseau(fields.Datetime.now())
        plancher = max(
            start_dt,
            maintenant + timedelta(hours=self.type_id.modifications_deadline),
        )
        fuseau = plancher.tzinfo
        minuit = datetime.combine(plancher.date(), time.min)
        minuit = (
            fuseau.localize(minuit)
            if hasattr(fuseau, "localize")
            else minuit.replace(tzinfo=fuseau)
        )
        pas = timedelta(hours=self.type_id.slot_duration or self.duration or 1.0)
        longueur = timedelta(hours=self.duration)
        creneaux = {}
        for debut, fin, _quoi in _souder(self._get_intervals(minuit, end_dt)):
            depart = debut
            while depart + longueur <= fin:
                if depart >= plancher:
                    creneaux.setdefault(depart.date(), []).append(depart)
                depart += pas
        return creneaux

    def _get_calendar_context(self, year=None, month=None, now=None):
        """Les valeurs du calendrier du portail pour un mois (R16)."""
        self.ensure_one()
        maintenant = self._en_fuseau(now or fields.Datetime.now())
        fuseau = maintenant.tzinfo
        premier = datetime.combine(
            date(year or maintenant.year, month or maintenant.month, 1), time.min
        )
        debut = (
            fuseau.localize(premier)
            if hasattr(fuseau, "localize")
            else premier.replace(tzinfo=fuseau)
        )
        Lang = self.env["res.lang"]
        langue = Lang._lang_get(self.env.context.get("lang") or self.env.user.lang)
        if not langue:
            langue = Lang._lang_get(self.env.user.lang)
        premier_jour = int(langue.week_start) - 1 if langue else 0
        return {
            "booking": self,
            "calendar": calendar.Calendar(premier_jour),
            "now": maintenant,
            "res_lang": langue,
            "slots": self._get_available_slots(
                debut, debut + relativedelta(months=1) + timedelta(hours=self.duration)
            ),
            "start": debut,
            "weekday_names": dict(
                Lang._fields["week_start"]._description_selection(self.env)
            ),
        }

    # ------------------------------------------------------------------
    # Événement et activités
    # ------------------------------------------------------------------

    def _prepare_meeting_vals(self):
        """Les valeurs de l'événement d'agenda de cette réservation (R18)."""
        self.ensure_one()
        partenaires = (
            self.partner_ids
            | self.combination_id.resource_ids.filtered(
                lambda r: r.resource_type == "user"
            ).user_id.partner_id
        )
        return {
            "alarm_ids": [Command.set(self.type_id.alarm_ids.ids)],
            "categ_ids": [Command.set(self.categ_ids.ids)],
            "description": self.type_id.requester_advice,
            "duration": self.duration,
            "location": self.location,
            "name": self.name or self._nom_compose(),
            "partner_ids": [Command.link(p.id) for p in partenaires],
            "resource_booking_ids": [Command.set(self.ids)],
            "show_as": "busy",
            "start": self.start,
            "stop": self.stop,
            "user_id": self.user_id.id,
            "videocall_location": self.videocall_location,
            "res_model_id": False,
            "res_id": False,
        }

    def _bf_partenaires_des_ressources(self):
        """Les partenaires des usagers des ressources que la réservation engage.

        Ceux que `_prepare_meeting_vals` met à l'événement en plus du demandeur
        et des invités. Une couche qui n'engage qu'une partie de la combinaison
        surcharge ce calcul.
        """
        self.ensure_one()
        return self.combination_id.resource_ids.filtered(
            lambda r: r.resource_type == "user"
        ).user_id.partner_id

    def _bf_retirer_les_personnes_parties(self, avant):
        """Retirer de l'événement les personnes que la réservation n'engage plus.

        La synchronisation ne fait qu'AJOUTER des participants : quand la
        combinaison change, l'ancienne personne restait sur l'événement, à son
        agenda et dans les avis (18.0.2.2.7). On ne retire que les
        personnes des ressources d'AVANT l'écriture, et seulement si elles ne
        sont plus ni des ressources, ni demandeur ou invitées, ni organisatrices.
        Un participant ajouté à la main sur l'événement reste.

        ``avant`` : {id de réservation : partenaires des ressources avant}. On y
        joint ceux que la dernière synchronisation a posés
        (`bf_partenaires_engages_ids`) : un événement glissé dans l'agenda
        change la combinaison sans écrire la réservation, et l'état d'avant
        l'écriture suivante désigne déjà la nouvelle personne.
        """
        maintenant = fields.Datetime.now()
        for reservation in self:
            evenement = reservation.meeting_id
            if not evenement or reservation.id not in avant:
                continue
            # Le passé ne bouge pas : une réservation finie garde qui l'a tenue,
            # même si sa ressource a été archivée ou remplacée depuis (les
            # crons d'anonymisation et de rappel l'écrivent encore).
            if reservation.stop and reservation.stop < maintenant:
                continue
            parties = (
                avant[reservation.id]
                - reservation._bf_partenaires_des_ressources()
                - reservation.partner_ids
                - evenement.user_id.partner_id
            ) & evenement.partner_ids
            if parties:
                # Sans `dont_notify` : le cœur rafraîchit alors les rappels, et
                # la personne retirée ne garde pas celui de l'événement.
                evenement.with_context(no_mail_to_attendees=True).write(
                    {"partner_ids": [Command.unlink(p.id) for p in parties]}
                )

    def _sync_meeting(self):
        """Faire suivre l'événement d'agenda à la réservation (R17)."""
        deja = self.env.context.get("syncing_booking_ids") or []
        # Une réservation répétée dans le recordset (`browse([b, b])`, un
        # `write` par API sur des ids répétés) se synchronise une seule fois.
        # Sinon elle demandait deux événements, que la garde de
        # `calendar.event.create` refuse, ou réécrivait deux fois le sien, et
        # ses participants recevaient deux avis de changement.
        a_faire = self.browse(dict.fromkeys(self._ids)).filtered(
            lambda b: b.id not in deja
        )
        if not a_faire:
            return
        a_faire = a_faire.with_context(syncing_booking_ids=list(deja) + a_faire.ids)
        a_creer = []
        for booking in a_faire:
            evenement = booking.meeting_id
            if not booking.start:
                if evenement:
                    evenement.unlink()
                continue
            valeurs = booking._prepare_meeting_vals()
            if evenement:
                if (
                    evenement.start != booking.start
                    or evenement.stop != booking.stop
                    or evenement.duration != booking.duration
                ):
                    evenement = evenement.with_context(from_ui=True)
                evenement.write(valeurs)
            else:
                a_creer.append(valeurs)
        if a_creer:
            a_faire.env["calendar.event"].create(a_creer)
        a_faire._bf_memoriser_les_personnes_engagees()

    def _bf_memoriser_les_personnes_engagees(self):
        """Retenir les personnes des ressources que l'événement porte à présent.

        Tenue interne : écrite en ``sudo`` et sans repasser par ``write`` (qui
        resynchroniserait), seulement quand l'ensemble change.
        """
        for reservation in self:
            evenement = reservation.meeting_id
            if not evenement:
                continue
            engagees = (
                reservation._bf_partenaires_des_ressources() & evenement.partner_ids
            )
            if engagees != reservation.bf_partenaires_engages_ids:
                super(ResourceBooking, reservation.sudo()).write(
                    {"bf_partenaires_engages_ids": [Command.set(engagees.ids)]}
                )

    def _jour_du_debut_chez(self, usager):
        """Le jour où la réservation commence, dans le fuseau de ``usager``.

        Sans fuseau sur sa fiche, celui du contexte : la règle d'avant.
        """
        self.ensure_one()
        reservation = self.with_context(tz=usager.tz) if usager.tz else self
        return reservation._en_fuseau(self.start).date()

    def _sync_activities(self):
        """Les activités liées suivent la réservation (R20).

        L'échéance est le jour du début chez la personne ASSIGNÉE à chaque
        activité, pas chez celle qui écrit : par l'API, le contexte vaut
        America/Toronto, et une réservation d'après-midi à Montréal tombait la
        veille pour une assignée d'Auckland. Même règle que
        ``bf_activity_calendar_link`` 18.0.1.3.0 pour les activités d'un
        événement. N'écrit que les activités dont l'échéance ou le lien change.
        """
        lointain = fields.Date.context_today(self) + _SANS_ECHEANCE
        for booking in self:
            par_jour = defaultdict(lambda: self.env["mail.activity"])
            evenement = booking.meeting_id
            for activite in booking.booking_activity_ids:
                echeance = (
                    booking._jour_du_debut_chez(activite.user_id)
                    if booking.start
                    else lointain
                )
                if (
                    activite.date_deadline != echeance
                    or activite.calendar_event_id != evenement
                ):
                    par_jour[echeance] |= activite
            for echeance, activites in par_jour.items():
                activites.write(
                    {
                        "date_deadline": echeance,
                        "calendar_event_id": evenement.id,
                    }
                )

    # ------------------------------------------------------------------
    # ORM
    # ------------------------------------------------------------------

    @api.model
    def _bf_creer_les_participants_neufs(self, vals_list):
        """Un participant créé dans la même écriture (``Command.create``) est,
        au ``precompute`` du demandeur, un ``NewId`` sans enregistrement : le
        calcul le sautait, et le suivant, déjà en base, devenait le demandeur
        On le crée d'abord, à sa place dans la liste, pour que le
        premier inscrit reste le premier. Seulement quand le demandeur n'est
        pas désigné."""
        Partenaire = self.env["res.partner"]
        for vals in vals_list:
            commandes = vals.get("partner_ids")
            if vals.get("partner_id") or not isinstance(commandes, (list, tuple)):
                continue
            if not any(
                isinstance(c, (list, tuple)) and c and c[0] == Command.CREATE
                for c in commandes
            ):
                continue
            vals["partner_ids"] = [
                Command.link(Partenaire.create(dict(c[2] or {})).id)
                if isinstance(c, (list, tuple)) and c and c[0] == Command.CREATE
                else c
                for c in commandes
            ]
        return vals_list

    @api.model_create_multi
    def create(self, vals_list):
        vals_list = self._bf_creer_les_participants_neufs(vals_list)
        records = super().create(vals_list)
        records._bf_combler_demandeur()
        # Créée par un événement qui naît : voir `write`.
        if not self.env.context.get("bf_booking_evenement_naissant"):
            records._sync_meeting()
        records._sync_activities()
        return records

    def write(self, vals):
        avant = {
            reservation.id: reservation._bf_partenaires_des_ressources()
            | reservation.bf_partenaires_engages_ids
            for reservation in self
            if reservation.meeting_id
        }
        result = super().write(vals)
        if "partner_id" in vals or "partner_ids" in vals:
            self._bf_combler_demandeur()
        # Liée par un événement qui naît : il se synchronisera à la fin de sa
        # création (`calendar.event.create`), pas pendant.
        if not self.env.context.get("bf_booking_evenement_naissant"):
            self._sync_meeting()
            self._bf_retirer_les_personnes_parties(avant)
        if vals.get("start") or "meeting_id" in vals:
            self._sync_activities()
        return result

    def unlink(self):
        evenements = self.mapped("meeting_id")
        activites = self.mapped("booking_activity_ids")
        result = super().unlink()
        activites.exists().unlink()
        evenements.exists().unlink()
        return result

    # ------------------------------------------------------------------
    # Fil de discussion
    # ------------------------------------------------------------------

    def _mail_get_partner_fields(self, introspect_fields=False):
        return ["partner_id"]

    def _message_get_suggested_recipients(self):
        recipients = super()._message_get_suggested_recipients()
        motif = self._fields["partner_ids"].get_description(self.env)["string"]
        for partenaire in self.partner_ids:
            self._message_add_suggested_recipient(
                recipients, partner=partenaire, reason=motif
            )
        return recipients

    def _message_auto_subscribe_followers(self, updated_values, default_subtype_ids):
        abonnes = super()._message_auto_subscribe_followers(
            updated_values, default_subtype_ids
        )
        combinaison_id = updated_values.get("combination_id")
        if not combinaison_id:
            return abonnes
        combinaison = (
            self.env["resource.booking.combination"].sudo().browse(combinaison_id)
        )
        for usager in combinaison.resource_ids.user_id:
            partenaire = usager.partner_id
            if not partenaire.active:
                continue
            gabarit = (
                "bf_booking.message_combination_assigned"
                if usager != self.env.user
                else False
            )
            abonnes.append((partenaire.id, default_subtype_ids, gabarit))
        return abonnes

    # ------------------------------------------------------------------
    # Actions
    # ------------------------------------------------------------------

    def action_schedule(self):
        self.ensure_one()
        contexte = dict(
            self.env.context,
            default_res_model_id=False,
            default_res_id=False,
            calendar_slot_duration=_heures_minutes(self.duration),
            default_resource_booking_ids=[Command.set(self.ids)],
            default_name=self.name or "",
        )
        return {
            "type": "ir.actions.act_window",
            "name": _("Planifier la réservation"),
            "res_model": "calendar.event",
            "view_mode": "calendar,list,form",
            "views": [(False, "calendar"), (False, "list"), (False, "form")],
            "target": "current",
            "context": contexte,
        }

    def action_confirm(self):
        moi = self.env.user.partner_id
        for booking in self.filtered("meeting_id"):
            evenement = booking.meeting_id
            a_ajouter = (
                booking.partner_ids
                | booking.combination_id.resource_ids.user_id.partner_id
            )
            nouveaux = a_ajouter - evenement.partner_ids
            if nouveaux:
                evenement.partner_ids = [Command.link(p.id) for p in nouveaux]
            a_accepter = booking.partner_ids
            if self.env.context.get("confirm_own_attendance"):
                a_accepter |= moi
            evenement.attendee_ids.filtered(
                lambda a, qui=a_accepter: a.partner_id in qui and a.state != "accepted"
            ).write({"state": "accepted"})

    def action_unschedule(self):
        evenements = self.mapped("meeting_id")
        self.mapped("booking_activity_ids").filtered("calendar_event_id").write(
            {"calendar_event_id": False}
        )
        evenements.unlink()
        self.write({"meeting_id": False})

    def action_cancel(self):
        self.action_unschedule()
        self.write({"active": False, "access_token": False})

    def action_open_portal(self):
        self.ensure_one()
        return {
            "type": "ir.actions.act_url",
            "url": self.get_portal_url(),
            "target": "self",
        }

    def _description_avec_commentaire(self, commentaire):
        """La description, suivie d'une ligne « Commentaire : … »."""
        self.ensure_one()
        ligne = _("Commentaire : %s", commentaire)
        if not self.description:
            return Markup("<p>%s</p>") % ligne
        return Markup("%s<br/>%s") % (self.description, ligne)
