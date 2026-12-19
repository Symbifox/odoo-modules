# -*- coding: utf-8 -*-
"""Les personnes consultées, et la distinction obligatoire / facultatif."""

import hashlib
import hmac
import logging
import secrets
from datetime import timedelta

import pytz

from odoo import _, api, fields, models  # noqa: F401

from .appointment_poll_calendar_hold import HOLD_ANSWERS

_logger = logging.getLogger(__name__)

# Rythme des relances, en jours après l'ouverture. Deux, puis on s'arrête.
_REMINDER_DAYS = (2, 5)

# Code à usage unique. Quinze minutes : assez pour aller chercher le courriel,
# trop court pour qu'un code oublié dans une boîte serve trois jours plus tard.
_OTP_TTL_MIN = 15
# Cinq essais, puis le code est brûlé. Six chiffres tirés au sort donnent une
# chance sur deux cent mille de tomber juste en cinq coups.
_OTP_MAX_ATTEMPTS = 5
# Une minute entre deux envois : de quoi renvoyer si le premier s'est perdu,
# sans faire du bouton un robinet à courriels.
_OTP_RESEND_SECONDS = 60


class AppointmentPollParticipant(models.Model):
    _name = "appointment.poll.participant"
    _description = "Poll participant"
    _order = "required desc, id"

    poll_id = fields.Many2one(
        "appointment.poll",
        string="Poll",
        required=True,
        ondelete="cascade",
        index=True,
    )
    partner_id = fields.Many2one(
        "res.partner",
        string="Contact",
        help="Optional: a participant can be just an address. The contact "
             "is created when the meeting is scheduled, not before: a "
             "poll that goes nowhere should not leave records behind.",
    )
    name = fields.Char(string="Name")
    email = fields.Char(string="Email", required=True)
    tz = fields.Selection(
        lambda self: [(t, t) for t in sorted(pytz.all_timezones)],
        string="Timezone",
        help="The time zone in which this person reads times. A zone "
             "chosen on the voting page (or set here) comes first, then "
             "the one on their contact record, then the one captured from "
             "their browser. Failing that, the availability calendar's, "
             "then the default time zone set in Settings.",
    )
    tz_chosen = fields.Boolean(
        string="Time zone chosen",
        default=False,
        help="Checked when the time zone was chosen on purpose: by the "
             "person on the voting page, or set here. Unchecked when it was "
             "only captured from a browser, in which case the contact "
             "record wins.",
    )
    required = fields.Boolean(
        string="Attendance required",
        default=False,
        help="A slot stops being viable as soon as a required person "
             "answers No to it. Answers from optional people count in the "
             "tally without ever ruling out a slot.",
    )

    self_signup = fields.Boolean(
        string="Signed up via link",
        readonly=True,
        copy=False,
        help="The person came in on their own through the sign-up link; "
             "they were not invited by name. They are optional, and their "
             "identity rests only on the address they entered: that is "
             "why changing answers already given requires a code.",
    )
    otp_hash = fields.Char(
        string="Code hash",
        readonly=True,
        copy=False,
        groups="base.group_system",
        help="⚠️ The code is never kept in plaintext. A hash signed with "
             "the database secret and the participant's ID is stored: it "
             "is worthless elsewhere, and cannot be reversed.",
    )
    otp_expires_at = fields.Datetime(
        string="Code valid until", readonly=True, copy=False)
    otp_attempts = fields.Integer(
        string="Code attempts", default=0, readonly=True, copy=False)
    otp_sent_at = fields.Datetime(
        string="Code sent on", readonly=True, copy=False)
    invitation_sent_on = fields.Datetime(
        string="Invitation sent on",
        readonly=True,
        copy=False,
        help="Empty = this person has never received an invitation from "
             "the module. This is what the \"Send invitations\" button "
             "checks so as not to email the same person twice.",
    )
    vote_url = fields.Char(
        string="Voting link",
        compute="_compute_vote_url",
        groups="base.group_user",
        help="This person's personal link. Copy it to include in your own "
             "email, or to follow up with someone by hand.",
    )

    access_token = fields.Char(
        string="Token",
        copy=False,
        groups="base.group_user",
        help="Identifies the person voting. It is the personal link sent "
             "in the invitation.",
    )
    vote_ids = fields.One2many(
        "appointment.poll.vote", "participant_id", string="Answers"
    )
    proposed_slot_ids = fields.One2many(
        "appointment.poll.slot", "proposed_by_id", string="Slots this "
                                                          "person proposed"
    )
    proposed_count = fields.Integer(
        compute="_compute_proposed_count", string="Number of slots proposed"
    )
    responded_at = fields.Datetime(string="Answered on", readonly=True)
    reminder_count = fields.Integer(string="Reminders sent", default=0, readonly=True)
    last_reminder_date = fields.Datetime(string="Last reminder", readonly=True)

    # Retenues provisoires dans l'agenda de la personne consultée.
    calendar_holds = fields.Boolean(
        string="Holds in their calendar",
        readonly=True,
        copy=False,
        help="The person asked, from their poll page, for a tentative "
             "invitation for each slot they answered Yes or If need be. "
             "The holds follow their answers and are withdrawn once the "
             "date is set.",
    )
    calendar_hold_ids = fields.One2many(
        "appointment.poll.calendar.hold", "participant_id",
        string="Calendar holds", readonly=True,
    )

    _sql_constraints = [
        (
            "email_unique_per_poll",
            "UNIQUE(poll_id, email)",
            "This address is already invited to this poll.",
        ),
    ]

    @api.depends("proposed_slot_ids")
    def _compute_proposed_count(self):
        for participant in self:
            participant.proposed_count = len(participant.proposed_slot_ids)

    @api.model_create_multi
    def create(self, vals_list):
        for vals in vals_list:
            if not vals.get("access_token"):
                vals["access_token"] = secrets.token_urlsafe(24)
            if not vals.get("name") and vals.get("email"):
                vals["name"] = vals["email"].split("@")[0]
            # Un fuseau ÉCRIT (fiche du participant, essai, import)
            # est un choix. Seul le témoin du navigateur dit le contraire, et
            # il passe `tz_chosen` lui-même.
            if "tz" in vals and "tz_chosen" not in vals:
                vals["tz_chosen"] = bool(vals["tz"])
        return super().create(vals_list)

    @api.depends("access_token")
    def _compute_vote_url(self):
        for participant in self:
            participant.vote_url = (
                participant._vote_url() if participant.access_token else False
            )

    def _vote_url(self):
        self.ensure_one()
        base = self.env["ir.config_parameter"].sudo().get_param("web.base.url", "")
        return f"{base}/appointment/poll/{self.access_token}"

    def _display_tz(self):
        """Le fuseau dans lequel ÉCRIRE à cette personne.

        🔴 Ne consulte JAMAIS `env.context['tz']`. C'est là qu'était le défaut :
        le fuseau de la session qui déclenche l'envoi gagnait, et l'organisateur
        travaillant depuis la Nouvelle-Zélande a expédié des confirmations en
        heure d'Auckland à des gens de Montréal. Le lecteur d'un courriel n'est
        jamais celui qui l'expédie.

        L'ordre dit qui sait le mieux : la personne elle-même (captée de son
        navigateur), sa fiche de contact, le calendrier de disponibilité du
        type de rencontre, puis le fuseau par défaut des Paramètres.
        """
        self.ensure_one()
        # Un fuseau seulement CAPTÉ passe après la fiche. Un organisateur qui
        # ouvrait depuis un autre continent le lien d'une répondante y laissait
        # le fuseau de SON navigateur, et la répondante voyait toutes les
        # plages décalées. Le témoin
        # dit où est l'appareil qui a ouvert le lien, pas qui le lit.
        choisi = self.tz if self.tz_chosen else None
        return self.env["bf.timezone"].resolve([
            choisi,
            self.partner_id.tz,
            self.tz,
            self.poll_id.type_id.resource_calendar_id.tz
            if self.poll_id.type_id else None,
        ])

    def _device_tz_differs(self, tzid, tz_lecteur):
        """Le fuseau de l'appareil à PROPOSER, ou False.

        La page s'affiche dans le fuseau de la fiche ; si l'appareil de qui la
        lit annonce une autre heure, on le dit et on offre de basculer, au
        lieu de choisir à sa place. Rien à dire quand la personne a déjà
        choisi, ni quand les deux fuseaux donnent la même heure aujourd'hui
        (Montréal et Toronto, par exemple).
        """
        self.ensure_one()
        if self.tz_chosen or not tzid:
            return False
        propre = self.env["bf.timezone"].normalize_name(tzid)
        if not propre or propre not in pytz.all_timezones or propre == tz_lecteur:
            return False
        try:
            # 🔴 Un INSTANT UTC, converti dans chaque fuseau. `utcoffset(naïf)`
            # lisait l'heure UTC comme une heure locale : il levait dans le trou
            # de l'heure d'été et dans l'heure doublée (erreur 500 sur la page
            # de vote, une heure par changement d'heure), et se trompait de
            # décalage autour du changement.
            maintenant = pytz.utc.localize(fields.Datetime.now())
            if (maintenant.astimezone(pytz.timezone(propre)).utcoffset()
                    == maintenant.astimezone(
                        pytz.timezone(tz_lecteur)).utcoffset()):
                return False
        except (pytz.UnknownTimeZoneError, AttributeError, ValueError):
            return False
        return propre

    def _remember_tz(self, tzid):
        """Retient le fuseau du navigateur, sans jamais écraser un choix connu.

        Le site pose un témoin `tz` avec `Intl.DateTimeFormat()`. On le prend
        au passage : c'est la seule occasion d'apprendre où lit vraiment
        quelqu'un qui n'a pas de fiche de contact.
        """
        for participant in self:
            if participant.tz or not tzid:
                continue
            propre = self.env["bf.timezone"].normalize_name(tzid)
            if propre and propre in pytz.all_timezones:
                participant.sudo().write({"tz": propre, "tz_chosen": False})
        return True

    def _set_tz(self, tzid):
        """Retient un fuseau CHOISI à l'écran.

        Contrairement à `_remember_tz`, celui-ci écrase : la personne vient de
        dire elle-même dans quel fuseau elle lit, ce qui vaut mieux que ce que
        son navigateur annonce et que ce que porte sa fiche de contact. Le
        choix suit donc jusqu'à la confirmation, qui partira dans le même
        fuseau que la page où elle a répondu.
        """
        self.ensure_one()
        propre = self.env["bf.timezone"].normalize_name(tzid or "")
        if not propre or propre not in pytz.all_timezones:
            return False
        self.sudo().write({"tz": propre, "tz_chosen": True})
        return True

    @api.model
    def _tz_choices(self, courant=None):
        """La courte liste offerte à l'écran, plus le fuseau en cours.

        ⚠️ Pas les six cents fuseaux de la base : une liste déroulante de cette
        taille ne se lit pas, et personne ne cherche « America/Argentina/Salta »
        pour répondre à un sondage. On offre ce qu'un sondage de Blue Fox
        traverse réellement, et on ajoute TOUJOURS le fuseau courant — sinon
        quelqu'un venu d'ailleurs ne se verrait pas dans sa propre liste.
        """
        usuels = [
            "America/Toronto", "America/Montreal", "America/Halifax",
            "America/Winnipeg", "America/Edmonton", "America/Vancouver",
            "America/New_York", "America/Chicago", "America/Denver",
            "America/Los_Angeles", "America/Mexico_City", "America/Sao_Paulo",
            "Europe/London", "Europe/Paris", "Europe/Brussels", "Europe/Madrid",
            "Europe/Zurich", "Europe/Lisbon", "Europe/Bucharest",
            "Africa/Casablanca", "Africa/Abidjan", "Asia/Dubai",
            "Asia/Kolkata", "Asia/Shanghai", "Asia/Tokyo",
            "Australia/Sydney", "Pacific/Auckland", "UTC",
        ]
        connus = [t for t in usuels if t in pytz.all_timezones]
        if courant and courant not in connus and courant in pytz.all_timezones:
            connus.insert(0, courant)
        villes = self.env["bf.timezone"]
        return [(t, villes.tz_city(t) or t) for t in connus]

    # ------------------------------------------------------------------
    # Modifier ses réponses : prouver qu'on tient l'adresse
    # ------------------------------------------------------------------

    def _edit_needs_otp(self):
        """Cette personne doit-elle prouver qu'elle tient l'adresse ?

        🔴 Les inscrits libres SEULEMENT, et seulement une fois qu'ils ont
        répondu. Leur identité ne tient qu'à une adresse saisie, et
        `_self_signup_join` est idempotent dessus : sans ce verrou, connaître
        le lien d'inscription et l'adresse de quelqu'un suffisait à voir ET à
        modifier ses réponses. C'était écrit dans le README comme une
        contrepartie assumée ; ça ne l'est plus.

        Les personnes invitées nommément gardent leur lien tel quel : il leur
        est parvenu par courriel, ce qui prouve déjà qu'elles contrôlent
        l'adresse. Et rien n'est protégé tant qu'il n'y a pas de réponse : on
        ne met pas un code devant une page vide.
        """
        self.ensure_one()
        return bool(self.self_signup and self.responded_at)

    def _otp_digest(self, code):
        """Empreinte liée AU participant, signée avec le secret de la base.

        L'identifiant entre dans l'empreinte : sans lui, une empreinte volée
        sur un participant vaudrait sur un autre à code égal.
        """
        self.ensure_one()
        cle = self.env["ir.config_parameter"].sudo().get_param("database.secret") or ""
        message = "%s:%s" % (self.id, (code or "").strip())
        return hmac.new(cle.encode(), message.encode(), hashlib.sha256).hexdigest()

    def _otp_issue(self):
        """Pose un code neuf et rend sa version EN CLAIR, pour le courriel seul.

        ⚠️ Le clair ne retourne jamais en base. Une table de participants se
        lit par bien des chemins, et un code en clair y vaudrait le droit de
        modifier les réponses de quelqu'un.
        """
        self.ensure_one()
        code = "%06d" % secrets.randbelow(1000000)
        self.sudo().write({
            "otp_hash": self._otp_digest(code),
            "otp_expires_at": fields.Datetime.now() + timedelta(minutes=_OTP_TTL_MIN),
            "otp_attempts": 0,
            "otp_sent_at": fields.Datetime.now(),
        })
        return code

    def _otp_can_resend(self):
        self.ensure_one()
        if not self.sudo().otp_sent_at:
            return True
        ecoule = fields.Datetime.now() - self.sudo().otp_sent_at
        return ecoule.total_seconds() >= _OTP_RESEND_SECONDS

    def _otp_check(self, code):
        """(ok, motif). Compte les essais, et brûle le code au succès.

        Les motifs sont nommés pour la page, pas pour l'attaquant : ils disent
        « expiré » ou « épuisé », jamais si l'adresse existe — le participant
        est déjà résolu par son jeton à ce stade, il n'y a rien à énumérer.
        """
        self.ensure_one()
        moi = self.sudo()
        if not moi.otp_hash or not moi.otp_expires_at:
            return False, "absent"
        if moi.otp_expires_at <= fields.Datetime.now():
            return False, "expire"
        if moi.otp_attempts >= _OTP_MAX_ATTEMPTS:
            return False, "brule"
        moi.otp_attempts += 1
        # ⚠️ Comparaison à temps constant : un `==` sur une chaîne courte laisse
        # fuir la position du premier caractère faux.
        if not hmac.compare_digest(moi.otp_hash, moi._otp_digest(code)):
            return False, "faux"
        moi.write({"otp_hash": False, "otp_expires_at": False, "otp_attempts": 0})
        return True, ""

    def _otp_send(self):
        """Expédie le code.

        ⚠️ C'est le SEUL courriel que ce module envoie vers une adresse entrée
        par le lien d'inscription, et le choix de n'en envoyer aucun était
        délibéré : une confirmation expédiée à une adresse que personne n'a
        validée ferait du lien un relais signé DKIM. Celui-ci ne part qu'à une
        adresse DÉJÀ inscrite au sondage — l'ensemble atteignable est donc
        borné par le sondage lui-même, pas par ce qu'un inconnu saisit.
        """
        self.ensure_one()
        gabarit = self.env.ref(
            "bf_appointment_poll.mail_template_poll_otp", raise_if_not_found=False)
        if not gabarit:
            _logger.warning("Sondage : gabarit de code introuvable, rien envoyé")
            return False
        code = self._otp_issue()
        try:
            # `force_send` parce qu'un code qui attend le cron de la file
            # arriverait après son expiration. ⚠️ Et l'envoi est enveloppé :
            # un SMTP qui hoquette ne doit ni renvoyer une page en erreur, ni
            # laisser la page annoncer un code qui n'est jamais parti.
            gabarit.sudo().with_context(bf_poll_otp=code).send_mail(
                self.id, force_send=True)
        except Exception as exc:  # noqa: BLE001
            _logger.warning("Sondage %s : envoi du code refusé pour %s (%s)",
                            self.poll_id.id, self.id, exc)
            return False
        _logger.info("Sondage %s : code envoyé au participant %s",
                     self.poll_id.id, self.id)
        return True

    def _ensure_partners(self):
        """Rend (en les créant au besoin) les contacts des participants.

        Appelé au moment de fixer la rencontre seulement : tant que le sondage
        n'a pas abouti, une simple adresse reste une simple adresse.
        """
        Partner = self.env["res.partner"].sudo()
        partners = Partner.browse()
        for participant in self:
            partner = participant.partner_id
            if not partner:
                partner = Partner.search(
                    [("email", "=ilike", participant.email)], limit=1
                )
            if not partner:
                # 🔴 `res.partner.tz` prend par défaut le fuseau de la SESSION
                # qui crée la fiche. Un organisateur travaillant depuis la
                # Nouvelle-Zélande fabriquait donc des contacts montréalais
                # estampillés « Pacific/Auckland » — et la fiche survit au
                # sondage, dans le carnet d'adresses, pour tous les courriels
                # qui suivront. On pose le fuseau qu'on connaît, à défaut celui
                # des Paramètres, jamais celui de qui clique.
                partner = Partner.create({
                    "name": participant.name or participant.email,
                    "email": participant.email,
                    "tz": participant._display_tz(),
                })
            participant.partner_id = partner
            partners |= partner
        return partners

    # -- Courriels ---------------------------------------------------------

    def _send_invitation(self):
        """Envoie l'invitation à voter, sous la marque du locataire.

        Le gabarit sort de `data/poll_mail_templates.xml` et suit la même
        mise en marque que les autres courriels du module de rendez-vous —
        c'est un livrable client, pas un envoi technique. Un gabarit absent
        (module partiellement désinstallé) est journalisé, pas fatal.
        """
        template = self.env.ref(
            "bf_appointment_poll.mail_template_poll_invitation",
            raise_if_not_found=False,
        )
        if not template:
            _logger.warning("Gabarit d'invitation au sondage introuvable")
            return False
        now = fields.Datetime.now()
        for participant in self:
            template.send_mail(participant.id, force_send=False)
            participant.invitation_sent_on = now
        return True

    def _send_scheduled_notice(self):
        """Annonce la rencontre fixée, sous la marque du locataire.

        🔴 Le sondage n'écrivait à PERSONNE en fixant la rencontre. La
        confirmation brandée du module parent existe, mais elle n'est envoyée
        que par la page publique de réservation, et elle s'adresse à un seul
        destinataire (`object.partner_id`). Faute de quoi il fallait attraper
        le bouton « Partager » d'Odoo, qui expédie un texte générique parlant
        d'« accéder au/à la resource booking » — à un client.

        Chaque personne reçoit son propre courriel, avec le fichier d'agenda :
        un `.ics` par envoi, pour que chacun garde le sien.
        """
        template = self.env.ref(
            "bf_appointment_poll.mail_template_poll_scheduled",
            raise_if_not_found=False,
        )
        if not template:
            _logger.warning("Gabarit de confirmation du sondage introuvable")
            return False
        for participant in self:
            booking = participant.poll_id.booking_id
            valeurs = {}
            if booking:
                # Le .ics du demandeur porte ses liens à jeton
                # (« Voir », « Modifier », « Annuler ») : ils donnent la main
                # sur la réservation. Le demandeur seul les garde, parce que
                # c'est le SEUL .ics à jetons qu'il reçoit à la fixation :
                # `_bf_create_booking` n'envoie rien, et « Renvoyer les
                # invitations » repasse par ici. Les autres participants
                # reçoivent le fichier d'invité (bf_appointment 18.0.3.3.1).
                # ⚠️ Écart voulu au README du parent 3.3.1, qui donnait ce
                # .ics à tous les participants d'un sondage.
                demandeur = bool(participant.partner_id) and (
                    participant.partner_id == booking.partner_id)
                piece = (booking._get_ics_attachment() if demandeur
                         else booking._get_ics_attachment(audience="guest"))
                if piece:
                    valeurs["attachment_ids"] = [(6, 0, piece.ids)]
            try:
                template.send_mail(participant.id, force_send=False,
                                   email_values=valeurs or None)
            except Exception as exc:  # noqa: BLE001
                # ⚠️ Un envoi qui échoue ne doit pas défaire la rencontre : à
                # ce stade elle est fixée, l'agenda est écrit, et un rollback
                # la retirerait pour un courriel manqué.
                _logger.warning(
                    "Sondage %s : confirmation non partie pour %s (%s)",
                    participant.poll_id.id, participant.id, exc)
        return True

    def _send_reminders(self):
        """Relance les personnes sans réponse, deux fois au plus."""
        template = self.env.ref(
            "bf_appointment_poll.mail_template_poll_reminder",
            raise_if_not_found=False,
        )
        if not template:
            return False
        now = fields.Datetime.now()
        for participant in self:
            poll = participant.poll_id
            if poll.state != "open" or participant.responded_at:
                continue
            if participant.reminder_count >= len(_REMINDER_DAYS):
                continue
            opened = poll.date_opened
            if not opened:
                continue
            due_after = _REMINDER_DAYS[participant.reminder_count]
            if (now - opened).days < due_after:
                continue
            template.send_mail(participant.id, force_send=False)
            participant.write({
                "reminder_count": participant.reminder_count + 1,
                "last_reminder_date": now,
            })
        return True

    # -- Retenues dans l'agenda du répondant ------------------------------

    def _wanted_hold_slots(self):
        """Les plages qui doivent être retenues chez cette personne MAINTENANT.

        « Oui » et « Si nécessaire », à venir, sondage ouvert, bouton cliqué.
        """
        self.ensure_one()
        Slot = self.env["appointment.poll.slot"]
        if not self.calendar_holds or self.poll_id.state != "open":
            return Slot
        now = fields.Datetime.now()
        # Une plage écartée par un participant OBLIGATOIRE (`is_viable` faux)
        # ne peut plus être retenue : on ne la garde pas dans l'agenda des
        # autres, comme la retenue de l'organisateur est libérée au même moment.
        return self.vote_ids.filtered(
            lambda v: v.answer in HOLD_ANSWERS and v.slot_id.start
            and v.slot_id.start > now and v.slot_id.is_viable
        ).mapped("slot_id")

    def _sync_calendar_holds(self):
        """Aligne les retenues envoyées sur les réponses du moment.

        N'écrit qu'aux personnes qui ont cliqué, et seulement ce qui CHANGE :
        un vote réenregistré à l'identique n'envoie rien. Un sondage clos garde
        ses retenues telles quelles : c'est la fixation (ou l'annulation) qui
        les retire.
        """
        Hold = self.env["appointment.poll.calendar.hold"].sudo()
        now = fields.Datetime.now()
        for participant in self:
            # Clos : on ne touche à rien. Sans cette garde, `wanted` vide ferait
            # retirer toutes les retenues d'un sondage qui attend sa fixation.
            if participant.poll_id.state != "open":
                continue
            wanted = participant._wanted_hold_slots()
            actives = participant.calendar_hold_ids.filtered(
                lambda h: h.state == "active")
            # Une plage déjà commencée n'est plus touchée : ni retirée, ni
            # envoyée. Elle n'a plus rien à protéger.
            actives.filtered(
                lambda h: h.start > now and h.slot_id not in wanted
            )._send_cancel("answers")
            nouvelles = wanted - actives.mapped("slot_id")
            if nouvelles:
                Hold.create([{
                    "participant_id": participant.id,
                    "slot_id": slot.id,
                    "start": slot.start,
                    "stop": slot.stop,
                } for slot in nouvelles])._send_request()
        return True

    def _set_calendar_holds(self, active):
        """Le bouton de la page : retenir mes plages, ou les retirer."""
        self.write({"calendar_holds": bool(active)})
        if active:
            self._sync_calendar_holds()
        else:
            self.calendar_hold_ids._send_cancel("optout")
        return True

    def _calendar_hold_count(self):
        self.ensure_one()
        return len(self.calendar_hold_ids.filtered(lambda h: h.state == "active"))

    def write(self, vals):
        # 🔴 Une adresse corrigée laissait la retenue dans
        # l'ANCIEN agenda pour toujours, l'avis partant vers la nouvelle. On
        # retire d'abord, à l'ancienne adresse (le gabarit lit `email` au
        # moment du rendu), puis on renvoie à la nouvelle.
        #
        # ⚠️ On ne renvoie RIEN à la nouvelle adresse. Une
        # ligne réécrite pour une autre personne lui ferait recevoir des
        # retenues qu'elle n'a jamais demandées ; le bouton revient donc à zéro
        # et c'est elle qui reclique. Une simple différence de casse n'est pas
        # un changement d'adresse.
        if "email" in vals:
            neuve = (vals["email"] or "").strip().lower()
            deplaces = self.filtered(
                lambda p: (p.email or "").strip().lower() != neuve)
            deplaces.calendar_hold_ids._send_cancel("address")
            deplaces.filtered("calendar_holds").write({"calendar_holds": False})
        if "tz" in vals and "tz_chosen" not in vals:
            vals = dict(vals, tz_chosen=bool(vals["tz"]))
        return super().write(vals)

    def unlink(self):
        # Retirée du sondage : ses retenues partent avec elle, avis compris.
        # Après, la cascade SQL emporterait les lignes sans rien envoyer.
        self.calendar_hold_ids._send_cancel("removed")
        # Par l'ORM, pour emporter les `.ics` rattachés (la cascade SQL les
        # laisserait orphelins, avec nom, adresse et lien de vote).
        self.calendar_hold_ids.unlink()
        return super().unlink()

    def _record_response(self):
        self.write({"responded_at": fields.Datetime.now()})
        return True
