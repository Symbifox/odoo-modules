# -*- coding: utf-8 -*-
"""Un créneau candidat, et la retenue non bloquante qu'il pose dans l'agenda."""

import logging

import pytz

from odoo import _, api, fields, models

_logger = logging.getLogger(__name__)


class AppointmentPollSlot(models.Model):
    _name = "appointment.poll.slot"
    _description = "Slot put to the vote"
    _order = "start"

    poll_id = fields.Many2one(
        "appointment.poll",
        string="Poll",
        required=True,
        ondelete="cascade",
        index=True,
    )
    start = fields.Datetime(string="Start", required=True)
    stop = fields.Datetime(string="End", required=True)
    vote_ids = fields.One2many(
        "appointment.poll.vote", "slot_id", string="Answers"
    )

    proposed_by_id = fields.Many2one(
        "appointment.poll.participant",
        string="Proposed by",
        ondelete="set null",
        help="Empty when the slot comes from the organizer. Filled in \"a "
             "guest seeds\" and \"everyone proposes\" modes.",
    )
    is_shortlisted = fields.Boolean(
        string="Selected",
        default=False,
        help="Used in \"everyone proposes\" mode: you first select a few "
             "slots from the overlap, and the calendar hold only covers "
             "those.",
    )

    hold_event_id = fields.Many2one(
        "calendar.event",
        string="Calendar hold",
        readonly=True,
        copy=False,
        ondelete="set null",
        help="Event marked \"free\" that makes the poll visible in the "
             "organizer's calendar without blocking public bookings on "
             "that slot.",
    )

    yes_count = fields.Integer(compute="_compute_counts", string="Yes")
    ifneedbe_count = fields.Integer(
        compute="_compute_counts", string="If need be"
    )
    no_count = fields.Integer(compute="_compute_counts", string="No")
    is_viable = fields.Boolean(
        compute="_compute_is_viable",
        store=True,
        string="Still viable",
        help="False as soon as a REQUIRED participant has answered No.",
    )
    is_bookable = fields.Boolean(
        compute="_compute_is_bookable",
        string="Still bookable",
        help="False when the availability calendar no longer offers this "
             "slot: a closure, another appointment, or too close to now. "
             "It can then no longer be voted on or scheduled.",
    )
    is_complete = fields.Boolean(
        compute="_compute_is_complete",
        string="All required people have answered",
        help="A viable but incomplete slot stays pending: the answer of "
             "at least one person whose attendance is required is missing.",
    )
    poll_state = fields.Selection(
        related="poll_id.state", string="Poll state", readonly=True)
    vote_summary = fields.Char(
        compute="_compute_vote_summary",
        string="Who answered what",
        help="The detail behind the counters. Three \"yes\" answers are "
             "not equal depending on who gave them, and the screen only "
             "showed the number. The asterisk marks a required attendee, "
             "as on the public page.",
    )

    # ⚠️ Trois calculs distincts, et non un seul. Odoo avertit qu'un calcul
    # mêlant champs stockés et non stockés peut recalculer et RÉÉCRIRE le champ
    # stocké en lisant simplement un compteur, ce qui produit des écritures
    # inattendues. `is_viable` est stocké (il sert au tri et aux domaines),
    # les compteurs ne le sont pas : ils vivent séparés.

    def _compute_is_bookable(self):
        """Non stocké, et SANS `depends` : la réponse change avec l'agenda
        (une fermeture, un autre rendez-vous), que rien ici ne voit bouger.
        Un calcul par sondage, pas par plage."""
        for poll in self.poll_id:
            fermees = poll._unbookable_slots()
            for slot in self.filtered(lambda s: s.poll_id == poll):
                slot.is_bookable = slot not in fermees
        for slot in self.filtered(lambda s: not s.poll_id):
            slot.is_bookable = True

    @api.depends("vote_ids.answer")
    def _compute_counts(self):
        for slot in self:
            votes = slot.vote_ids
            slot.yes_count = len(votes.filtered(lambda v: v.answer == "yes"))
            slot.ifneedbe_count = len(
                votes.filtered(lambda v: v.answer == "ifneedbe")
            )
            slot.no_count = len(votes.filtered(lambda v: v.answer == "no"))

    @api.depends("vote_ids.answer", "vote_ids.participant_id.required")
    def _compute_is_viable(self):
        for slot in self:
            slot.is_viable = not slot.vote_ids.filtered(
                lambda v: v.answer == "no" and v.participant_id.required
            )

    @api.depends("vote_ids.answer",
                 "vote_ids.participant_id.name",
                 "vote_ids.participant_id.email",
                 "vote_ids.participant_id.required")
    def _compute_vote_summary(self):
        """« Oui : Isabelle* , Mathieu · Non : Sophie ».

        Encore un calcul SÉPARÉ, pour la raison inscrite plus haut : mêler ce
        libellé au calcul de `is_viable`, qui est stocké, ferait réécrire ce
        dernier à la simple lecture d'une colonne.
        """
        libelles = [
            ("yes", _("Yes")),
            ("ifneedbe", _("If need be")),
            ("no", _("No")),
        ]
        for slot in self:
            morceaux = []
            for cle, libelle in libelles:
                noms = [
                    "%s%s" % (
                        v.participant_id.name or v.participant_id.email or "?",
                        "*" if v.participant_id.required else "",
                    )
                    for v in slot.vote_ids.filtered(lambda v: v.answer == cle)
                ]
                if noms:
                    # La ponctuation suit la langue (« Oui : » en français, « Yes: » en anglais).
                    morceaux.append(_("%(reponse)s: %(noms)s", reponse=libelle, noms=", ".join(noms)))
            slot.vote_summary = " · ".join(morceaux)

    @api.depends("vote_ids.participant_id.required",
                 "poll_id.participant_ids.required")
    def _compute_is_complete(self):
        for slot in self:
            requis = slot.poll_id.participant_ids.filtered("required")
            repondus = slot.vote_ids.filtered(
                lambda v: v.participant_id.required
            ).mapped("participant_id")
            slot.is_complete = bool(requis) and repondus == requis

    def action_schedule_here(self):
        """Fixe la rencontre sur CE créneau, depuis sa ligne.

        Le raccourci quand on sait déjà lequel on veut. Le chemin normal passe
        par l'assistant, qui montre le classement avant de demander — mais
        obliger à ouvrir une fenêtre pour un choix déjà fait serait une étape
        de trop.
        """
        self.ensure_one()
        self.poll_id.action_schedule(self)
        return self.poll_id.action_view_booking()

    # -- Retenues dans l'agenda -------------------------------------------

    def _create_hold(self):
        """Pose la retenue d'agenda, au niveau demandé par le sondage.

        Deux niveaux, et la différence n'est pas cosmétique :

        * `visible` → `show_as='free'`. Depuis le correctif 18.0.2.32.0 du
          module parent, un événement marqué disponible ne bloque plus le
          sélecteur public. On voit le sondage en cours dans l'agenda, et les
          clients continuent de réserver sur ces plages.
        * `blocking` → `show_as='busy'`. La plage est réellement fermée à toute
          autre réservation le temps du sondage. C'est ce qu'il faut pour une
          rencontre qu'on ne peut pas se permettre de perdre, et c'est aussi
          pour ça que ce n'est jamais le défaut.
        """
        Event = self.env["calendar.event"]
        # Une retenue de sondage est une PROPOSITION : le créneau est soumis au
        # vote, et quatre des cinq qu'on pose seront libérés à la clôture.
        # C'est mot pour mot ce que veut dire STATUS:TENTATIVE (RFC 5545 §3.8.1.11).
        #
        # 🔴 Sans cette ligne elles naissaient « confirmée », parce que le
        # `create()` de `bf_calendar_invite` stampe tout nouvel événement ainsi.
        # Le défaut ne s'est vu que le jour où la grille s'est mise à afficher
        # le statut : les retenues d'un sondage portaient la marque des
        # rencontres confirmées alors qu'aucune date n'était arrêtée.
        # La marque n'a pas créé l'erreur, elle l'a rendue lisible — et cette
        # valeur partait déjà vers Nextcloud dans le `STATUS` de l'ICS.
        #
        # ⚠️ Posé sous condition parce que ce module ne dépend PAS de
        # `bf_calendar_invite` (`depends` n'a que `bf_appointment`) : passer une
        # clé inconnue à `create()` lève. Là où le champ n'existe pas, la
        # retenue se crée comme avant.
        extra = ({"bf_event_status": "tentative"}
                 if "bf_event_status" in Event._fields else {})
        for slot in self.filtered(lambda s: not s.hold_event_id):
            poll = slot.poll_id
            if poll.hold_mode == "none":
                continue
            bloquant = poll.hold_mode == "blocking"
            # La retenue est posée à l'agenda de l'organisateur, quelle que soit la
            # personne qui ouvre le sondage : dans SA langue.
            lu = slot.with_context(lang=poll._bf_organizer_lang())
            slot.hold_event_id = Event.with_context(
                no_mail_to_attendees=True, dont_notify=True
            ).create({
                "name": lu.env._("Poll: %s", poll.name),
                "start": slot.start,
                "stop": slot.stop,
                "user_id": poll.user_id.id,
                "partner_ids": [(6, 0, poll.user_id.partner_id.ids)],
                "show_as": "busy" if bloquant else "free",
                "description": lu.env._(
                    "Slot put to the vote. This event is released "
                    "automatically when the poll closes."
                ),
                **extra,
            })
        return True

    def _release_hold(self):
        """Libère les retenues. Appelé à la clôture, à l'annulation, et dès
        qu'un participant obligatoire écarte le créneau."""
        events = self.mapped("hold_event_id")
        if events:
            events.with_context(dont_notify=True).unlink()
        return True

    def unlink(self):
        self._release_hold()
        self.env["appointment.poll.calendar.hold"].sudo().search([
            ("slot_id", "in", self.ids), ("state", "=", "active"),
        ])._send_cancel("slot")
        return super().unlink()

    def write(self, vals):
        result = super().write(vals)
        if {"start", "stop"} & set(vals):
            # Une plage déplacée l'est aussi chez ceux qui la
            # retiennent. Même UID, SEQUENCE plus grand : l'agenda remplace
            # l'entrée au lieu d'en ajouter une.
            holds = self.env["appointment.poll.calendar.hold"].sudo().search([
                ("slot_id", "in", self.ids), ("state", "=", "active"),
            ])
            now = fields.Datetime.now()
            # Déplacée dans le passé : retirée sans avis. Sondage clos : on ne
            # renvoie rien.
            passees = holds.filtered(lambda h: h.slot_id.start <= now)
            for hold in passees:
                # La nouvelle heure d'abord : c'est elle qui rend le retrait muet.
                hold.write({"start": hold.slot_id.start, "stop": hold.slot_id.stop})
            passees._send_cancel("slot")
            vivantes = (holds - passees).filtered(
                lambda h: h.poll_id.state == "open")
            for hold in vivantes:
                hold.write({
                    "start": hold.slot_id.start,
                    "stop": hold.slot_id.stop,
                    "ics_sequence": hold.ics_sequence + 1,
                })
            vivantes._send_request()
        return result

    # ------------------------------------------------------------------
    # Rendu pour la page publique
    #
    # Le fuseau et les noms de jours sont un piège éprouvé de ce module :
    # `strftime('%A')` suit la locale C du serveur et rendait des jours en
    # anglais à des lecteurs francophones. On passe donc par babel, comme le
    # parent, et jamais par strftime pour un nom de jour ou de mois.
    # ------------------------------------------------------------------

    def _poll_tzname(self):
        """Fuseau d'affichage du sondage.

        Faute de détection côté navigateur sur cette page, on rend dans le
        calendrier de disponibilité du type et on l'ÉTIQUETTE. Annoncer une
        heure sans dire dans quel fuseau est le défaut qui a déjà fait
        annoncer deux heures différentes pour une même rencontre.
        """
        self.ensure_one()
        return self.env["bf.timezone"].resolve([
            self.env.context.get("tz"),
            self.poll_id.type_id.resource_calendar_id.tz
            if self.poll_id.type_id else None,
        ])

    def _local(self, value):
        if not value:
            return None
        aware = pytz.utc.localize(value) if value.tzinfo is None else value
        return aware.astimezone(pytz.timezone(self._poll_tzname()))

    def display_day(self, en=False):
        """« mardi 25 août » / « Tuesday 25 August »."""
        self.ensure_one()
        local = self._local(self.start)
        if not local:
            return ""
        locale = "en_CA" if en else (
            (self.env.context.get("lang") or self.env.lang or "fr_CA").replace("-", "_")
        )
        try:
            from babel.dates import format_date
            return format_date(local.date(), format="EEEE d MMMM", locale=locale)
        except Exception:  # pragma: no cover - babel absent ou locale inconnue
            return local.strftime("%Y-%m-%d")

    def display_time(self):
        """« 14:00 – 15:00 »."""
        self.ensure_one()
        debut, fin = self._local(self.start), self._local(self.stop)
        if not debut:
            return ""
        if not fin:
            return debut.strftime("%H:%M")
        return "%s – %s" % (debut.strftime("%H:%M"), fin.strftime("%H:%M"))

    def display_tz_label(self):
        """Ville du fuseau, pour lever toute ambiguïté sur l'heure annoncée."""
        self.ensure_one()
        tzname = self._poll_tzname()
        return self.env["bf.timezone"].sudo().tz_city(tzname) or tzname

    @api.depends("start", "stop")
    def _compute_display_name(self):
        """« jeudi 27 août · 15:30 – 16:00 », et pas un horodatage UTC.

        Odoo 18 a RETIRÉ `name_get` : une surcharge y est du code mort, et le
        modèle retombe alors sur un libellé technique dans les widgets. Ce nom
        se lit maintenant dans la liste déroulante de l'assistant qui fixe la
        rencontre : un horodatage brut y demandait un calcul mental, en UTC de
        surcroît.
        """
        for slot in self:
            if not slot.start:
                slot.display_name = _("Slot")
                continue
            slot.display_name = "%s · %s" % (
                slot.display_day(), slot.display_time())
