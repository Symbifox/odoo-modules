import base64
import hmac
import logging
import re
import uuid
from datetime import timedelta

try:
    from zoneinfo import ZoneInfo
except ImportError:
    from backports.zoneinfo import ZoneInfo

import psycopg2.errors
from markupsafe import Markup

from odoo import _, api, fields, models
from odoo.exceptions import UserError, ValidationError
from odoo.osv import expression
from odoo.tools import float_compare
from odoo.tools.misc import hmac as hmac_base

from odoo.addons.bf_booking.models.resource_booking import (
    _availability_is_fitting,
)

# bf_securetransfer owns the VoIP.ms transport. This module deliberately does
# not depend on it: the tenants carry different addon sets, and a booking page
# has no business being uninstallable because an unrelated module is missing.
# Without it the SMS channel simply never fires and every reminder leaves by
# e-mail, which is the same fallback every other failure takes.
try:
    from odoo.addons.bf_securetransfer.models import sms as sms_api
except ImportError:  # pragma: no cover — depends on the tenant's addon set
    sms_api = None

from . import _sms_text
from ._meeting_link import clean_meeting_link, meeting_link_hosts

_logger = logging.getLogger(__name__)


def _talk_token(url):
    """Le jeton d'une adresse de salle Talk (`…/call/<jeton>`), ou False.

    ⚠️ L'expression est lue dans `privacy_appointment` au moment de l'appel,
    pas importée en tête : importer ce fichier ici le chargerait avant son
    tour dans `models/__init__.py`, et ses classes changeraient de place dans
    l'ordre d'héritage de `resource.booking`.
    """
    from .privacy_appointment import _TALK_CALL_RE

    match = _TALK_CALL_RE.search((url or "").strip())
    return match.group(1) if match else False


def _escape_ics(value):
    """Escape a string for use in ICS property values per RFC 5545."""
    if not value:
        return ""
    # Backslash must be escaped first
    value = value.replace("\\", "\\\\")
    # Semicolons and commas are special in ICS
    value = value.replace(";", "\\;")
    value = value.replace(",", "\\,")
    # Newlines must be escaped as literal \n
    value = value.replace("\r\n", "\\n")
    value = value.replace("\r", "\\n")
    value = value.replace("\n", "\\n")
    return value


def _escape_ics_param(value):
    """Assainit une chaîne destinée à un paramètre ICS ENTRE GUILLEMETS (CN="…").

    Règles différentes de _escape_ics : dans un paramètre entre guillemets, « ; »
    et « , » sont littéraux, mais le guillemet double termine la valeur. Laisser
    passer un nom contenant un guillemet permettait de fermer CN= et d'ajouter
    ses propres paramètres (SENT-BY, DIR, un second CN) sur la ligne ATTENDEE —
    le nom vient du formulaire public, où seul .strip() est appliqué. Les
    retours de ligne sont repliés en espace pour qu'aucune propriété ne puisse
    être ouverte non plus.
    """
    if not value:
        return ""
    value = value.replace("\r\n", " ").replace("\r", " ").replace("\n", " ")
    value = "".join(c for c in value if c.isprintable())
    return value.replace('"', "'")


# Minimal VTIMEZONE block for America/Toronto (EST/EDT). Hard-coded because it
# covers every BF booking today, and including a VTIMEZONE is required by
# RFC 5545 when TZID references are used in DTSTART/DTEND.
_VTIMEZONE_AMERICA_TORONTO = (
    "BEGIN:VTIMEZONE\r\n"
    "TZID:America/Toronto\r\n"
    "BEGIN:STANDARD\r\n"
    "DTSTART:19701101T020000\r\n"
    "TZOFFSETFROM:-0400\r\n"
    "TZOFFSETTO:-0500\r\n"
    "TZNAME:EST\r\n"
    "RRULE:FREQ=YEARLY;BYMONTH=11;BYDAY=1SU\r\n"
    "END:STANDARD\r\n"
    "BEGIN:DAYLIGHT\r\n"
    "DTSTART:19700308T020000\r\n"
    "TZOFFSETFROM:-0500\r\n"
    "TZOFFSETTO:-0400\r\n"
    "TZNAME:EDT\r\n"
    "RRULE:FREQ=YEARLY;BYMONTH=3;BYDAY=2SU\r\n"
    "END:DAYLIGHT\r\n"
    "END:VTIMEZONE\r\n"
)


class ResourceBooking(models.Model):
    _inherit = "resource.booking"

    video_room_token = fields.Char(
        string="Video room token",
        copy=False,
        help="Unique token for the video room URL.",
    )
    video_room_host_id = fields.Many2one(
        "res.users",
        string="Video room host",
        copy=False,
        readonly=True,
        help="The organizer for whom the dedicated Talk room was created: "
             "its moderators are this host's. A reschedule that changes "
             "the host creates a new room instead of keeping this one.",
    )
    reminder_sent = fields.Boolean(
        string="Reminder sent",
        default=False,
        copy=False,
        help="Whether the reminder email has been sent.",
    )
    sent_schedule_ids = fields.Many2many(
        "appointment.email.schedule",
        string="Scheduled emails sent",
        copy=False,
    )
    intake_answer_ids = fields.One2many(
        "appointment.intake.answer",
        "booking_id",
        string="Intake form answers",
    )
    guest_ids = fields.One2many(
        "resource.booking.guest", "booking_id", string="Additional guests",
    )
    guest_state = fields.Selection(
        [
            ("none", "None"),
            ("pending", "Awaiting your confirmation"),
            ("confirmed", "Guests confirmed"),
            ("declined", "Guests dismissed"),
        ],
        string="Guest status",
        compute="_compute_guest_state",
        help="As long as it is pending, no invitation has gone out.",
    )

    # --- Présence du demandeur (2.69.0) ------------------------------------
    # Demandé par un conseiller qui se déplace en région : un aller-retour pour
    # rien coûte une journée. Le rappel porte donc un bouton, et l'état se lit
    # au backend avant de prendre la route.
    bf_attendance_state = fields.Selection(
        [
            ("pending", "Unanswered"),
            ("confirmed", "Attendance confirmed"),
            ("declined", "Attendance declined"),
        ],
        string="Requester attendance",
        default="pending",
        copy=False,
        readonly=True,
        index=True,
        help="Answer given by the requester from the link in their "
             "reminder. \"Unanswered\" does not mean absent: most people "
             "do not reply.",
    )
    bf_attendance_confirmed_at = fields.Datetime(
        string="Attendance confirmed on", copy=False, readonly=True,
    )
    bf_attendance_declined_at = fields.Datetime(
        string="Attendance declined on",
        copy=False,
        readonly=True,
        help="Both timestamps coexist when the person confirmed and then "
             "withdrew: the status decides, not the presence of a date.",
    )

    cancellation_reason = fields.Text(
        string="Cancellation reason",
        copy=False,
        help="The reason entered by the client (or the organizer) when "
             "cancelling the appointment. Optional.",
    )
    cancelled_start = fields.Datetime(
        string="Start before cancellation",
        copy=False,
        help="The date and time scheduled at the moment of cancellation. "
             "`action_cancel` unschedules the booking and clears `start`: "
             "without this copy, the cancellation email can no longer say "
             "WHICH appointment has just been cancelled.",
    )
    bf_ics_sequence = fields.Integer(
        string=".ics revision",
        copy=False,
        readonly=True,
        help="Floor for the SEQUENCE (RFC 5545) of the .ics files sent "
             "for this appointment. It goes up on reschedule and on "
             "cancellation, so that a calendar recognizes the next file "
             "as more recent. The SEQUENCE sent is the greater of this "
             "floor and the calendar event's.",
    )

    # --- Provenance (lot d'ouverture 2.40.0) -------------------------------
    # ⚠️ Volontairement NON typé. Un Many2one vers `appointment.poll` (ou vers
    # tout autre modèle satellite) ferait de ce module une dépendance DURE de
    # `bf_appointment` : Odoo résout `comodel_name` au chargement du registre,
    # bien avant qu'une garde dans un calcul ait voix au chapitre. Le défaut ne
    # se verrait QUE sur une installation neuve, chez le premier locataire qui
    # installe le module de rendez-vous sans le satellite.
    #
    # On stocke donc une référence textuelle « modele,id » et on la résout au
    # clic : une action `res_model` est une chaîne, elle ne crée pas de lien.
    bf_source = fields.Char(
        string="Origin",
        copy=False,
        index=True,
        help="The module or mechanism this booking came from (\"poll\", "
             "\"onetime\", \"outreach\"…). Empty for a booking made on "
             "the public form.",
    )
    bf_source_ref = fields.Char(
        string="Origin reference",
        copy=False,
        help="The originating record, in \"model,id\" form. Resolved on "
             "demand — this is NOT a relational field, so that "
             "bf_appointment stays installable without its satellites.",
    )

    # --- Titre public (2.65.0) ----------------------------------------------
    # Ce que les pages à jeton et la salle Talk affichent d'une réservation
    # prise au formulaire public : bâti sur ce que la personne a TAPÉ, jamais
    # sur la fiche que son adresse a retrouvée. Voir `bf_page_title()`.
    bf_public_title = fields.Char(
        string="Public title",
        copy=False,
        help="The title shown on the public pages of the booking and in "
             "the Talk room name, built on the public form from the "
             "company or the name typed. Empty: the full title of the "
             "booking.",
    )

    # --- Fuseau du visiteur (2.56.0) ---------------------------------------
    # Ce que le client voit doit d'abord suivre l'horloge de SON navigateur.
    # La fiche du contact ne peut pas tenir ce rôle : `res_partner.tz` est
    # rempli par des imports et des valeurs par défaut, presque jamais par la
    # personne elle-même. Sur une base réelle, des centaines de fiches
    # québécoises portaient
    # `Europe/Paris` — un lot importé — et une page de créneaux à Montréal
    # proposait donc des heures de Paris (mesuré en production, 2026-09-10).
    bf_visitor_tz = fields.Char(
        string="Visitor time zone",
        copy=False,
        help="The time zone detected in the person's browser at the "
             "moment they book. It drives everything they see: the slot "
             "grid, the confirmation page, the emails, the .ics. Empty, "
             "we fall back on the type's display time zone (Montreal).",
    )

    # --- Lien unique (2.42.0) ----------------------------------------------
    # Une réservation « en attente » porte déjà un jeton et une page de choix de
    # créneau : c'est, tel quel, un lien de réservation personnel. Ce qui
    # manquait n'était pas le mécanisme, c'était une durée de vie, un usage
    # unique, et de quoi le fabriquer sans passer par le shell.
    link_expires_at = fields.Datetime(
        string="The link expires on",
        copy=False,
        help="Past this moment, the link no longer opens the slot picker. "
             "Empty = no expiry. A personal link left sitting in an inbox "
             "for months ends up being followed at the wrong moment.",
    )
    link_single_use = fields.Boolean(
        string="Single-use link",
        default=False,
        copy=False,
        help="Once the appointment is booked, the link no longer allows "
             "choosing another one. The person keeps access to their "
             "confirmation page, so they can still view or cancel it.",
    )
    link_used_at = fields.Datetime(
        string="Link used on",
        readonly=True,
        copy=False,
    )
    link_state = fields.Selection(
        [
            ("none", "Not a personal link"),
            ("active", "Active"),
            ("used", "Already used"),
            ("expired", "Expired"),
        ],
        string="Link status",
        compute="_compute_link_state",
        search="_search_link_state",
        help="What the person who follows the link will see.",
    )
    one_time_url = fields.Char(
        string="Booking link",
        compute="_compute_one_time_url",
        help="Personal address to pass on. It acts as an access token: "
             "whoever has it can book.",
    )

    # --- Consentements (2.49.0) --------------------------------------------
    # La validation des consentements vivait ENTIÈREMENT dans le POST du
    # formulaire d'accueil public. Les trois autres chemins de création — lien
    # personnel, `_bf_create_booking()` d'un satellite, saisie au back-office —
    # n'y passent jamais : une réservation pouvait donc naître, se confirmer et
    # produire une rencontre enregistrée sans qu'aucun consentement ait été ni
    # vérifié ni demandé. L'état ci-dessous rend ce trou VISIBLE, et
    # `_bf_ensure_consents()` le rebouche depuis n'importe quel chemin.
    #
    # ⚠️ Non stocké, et c'est délibéré : la vérité est portée par le CONTACT,
    # pas par la réservation. Un consentement accordé ailleurs (autre
    # réservation, portail, retrait) change l'état de toutes les réservations
    # de la personne d'un coup, et aucune chaîne de `depends` ne voit ça. Un
    # champ stocké afficherait « manquant » sur une rencontre déjà couverte.
    bf_consent_state = fields.Selection(
        [
            ("none", "Not applicable"),
            ("granted", "On file"),
            ("requested", "Requested"),
            ("refused", "Refused"),
            ("missing", "Missing"),
            # Voir `recording_notice.py`.
            ("informed", "Informed, no refusal"),
        ],
        string="Recording consent",
        compute="_compute_bf_consent_state",
        search="_search_bf_consent_state",
        help="The status of consent to recording and transcription for "
             "the requester. \"Missing\" does not block the appointment: "
             "it says the meeting must not be recorded.",
    )

    # K-of-N support: actual subset of combination resources that took the slot.
    # Equal to combination_id.resource_ids when min_required is 0 / >= N
    # (standard core behavior). For K-of-N (min_required = K < N), holds the K
    # resources that were free at booking time. Used by _prepare_meeting_vals
    # to add only those partners as calendar.event attendees.
    # Stored computed so it's set BEFORE _sync_meeting fires (which is
    # triggered on the same write that sets `start`).
    attendee_resource_ids = fields.Many2many(
        "resource.resource",
        "rb_attendee_resource_rel",
        "booking_id",
        "resource_id",
        string="Assigned resources",
        compute="_compute_attendee_resources",
        store=True,
        copy=False,
        help="Subset of the combination's resources actually assigned to "
             "this booking (relevant for K-of-N combinations).",
    )

    @api.depends("start", "stop", "combination_id", "combination_id.resource_ids",
                 "combination_id.min_required")
    def _compute_attendee_resources(self):
        """Le sous-ensemble K-of-N qui prend réellement le créneau.

        ⚠️ Deux détails alignent ce calcul sur celui qui a PROPOSÉ le créneau
        (`resource.booking.combination._get_intervals`) — sans eux, les deux
        peuvent ne pas désigner les mêmes personnes :

        * `exclude_public_holidays=True`. La grille de disponibilité l'emploie ;
          ici il manquait. Un jour férié rendait donc une ressource « occupée »
          au moment d'attribuer alors qu'elle comptait comme libre au moment de
          proposer, et l'on retombait sur le repli arbitraire `[:k]`.
        * les disponibilités sont lues UNE FOIS par ressource, hors de la boucle
          des sous-ensembles. Elles ne dépendent pas du sous-ensemble : les
          relire dedans refaisait le même calcul de calendrier jusqu'à C(N-1,K-1)
          fois par ressource, sur un compute stocké déclenché à chaque écriture
          de `start`.
        """
        from itertools import combinations as _icombs

        import pytz

        from odoo.addons.resource.models.utils import Intervals
        for rec in self:
            combo = rec.combination_id
            if not combo:
                rec.attendee_resource_ids = [(5, 0, 0)]
                continue
            n = len(combo.resource_ids)
            k = combo.min_required
            if k <= 0 or k >= n or not rec.start or not rec.stop:
                rec.attendee_resource_ids = [(6, 0, combo.resource_ids.ids)]
                continue
            start_aware = pytz.utc.localize(rec.start) if rec.start.tzinfo is None else rec.start
            stop_aware = pytz.utc.localize(rec.stop) if rec.stop.tzinfo is None else rec.stop
            base = Intervals([(start_aware, stop_aware, combo)])
            sorted_resources = combo.resource_ids.sorted(lambda r: r.id)
            combo_ctx = combo.with_context(exclude_public_holidays=True)
            res_free = {}
            for res in sorted_resources:
                calendar = combo_ctx.forced_calendar_id or res.calendar_id
                res_free[res.id] = calendar.with_context(
                    exclude_public_holidays=True
                )._work_intervals_batch(start_aware, stop_aware, res)[res.id]
            picked = None
            for subset in _icombs(sorted_resources, k):
                subset_intervals = base
                for res in subset:
                    subset_intervals &= res_free[res.id]
                    if not subset_intervals:
                        break
                if subset_intervals:
                    picked = subset
                    break
            ids_picked = [r.id for r in picked] if picked else combo.resource_ids[:k].ids
            rec.attendee_resource_ids = [(6, 0, ids_picked)]

    # QWeb mail templates have non-deterministic behaviour with
    # format_datetime(tz=...) in some render paths, so we precompute the
    # localized date/time strings here for the booking type's resource calendar
    # timezone (defaults to America/Toronto).
    start_date_local = fields.Char(
        compute="_compute_start_local_strings",
        string="Start date (local)",
    )
    start_time_local = fields.Char(
        compute="_compute_start_local_strings",
        string="Start time (local)",
    )

    @api.depends("start", "type_id.resource_calendar_id.tz",
                 "bf_visitor_tz")
    @api.depends_context("tz")
    def _compute_start_local_strings(self):
        """Render the booking start in the most relevant TZ for the reader.

        ``depends_context("tz")`` keys the field cache on the context tz so
        the SAME booking rendered for the booker (Montréal) and then the
        organizer (Auckland) in one transaction does not return the first
        render's cached value to the second — the bug that would otherwise
        send the organizer the booker's local time and vice-versa.

        Priority: explicit ``tz`` context (set by _send_appointment_email
        per recipient — Auckland for the organizer, the booker display tz
        for the booker) → the visitor's browser tz (``bf_visitor_tz``) →
        booking type's display calendar tz (Montréal) → configured default.

        The organizer's ``user_id.tz`` is deliberately NOT a fallback: with
        no context tz this method renders booker-facing content, and the
        organizer (Auckland) must never leak into it. The organizer path
        supplies its tz explicitly through the context.
        """
        for rec in self:
            rec.start_date_local, rec.start_time_local = rec._bf_local_strings(rec.start)

    def _bf_reader_tzname(self):
        """Fuseau du lecteur courant, selon la priorité décrite ci-dessus."""
        self.ensure_one()
        return self.env["bf.timezone"].resolve([
            self.env.context.get("tz"),
            self._bf_trusted_visitor_tz(),
            self.type_id.resource_calendar_id.tz if self.type_id else None,
        ])

    def _bf_local_strings(self, value):
        """(date, heure) locales d'un datetime naïf-UTC pour le lecteur courant.

        Factorisé pour que le créneau annulé (`cancelled_start`) se rende
        exactement comme le créneau actif, sans dupliquer la résolution de
        fuseau.
        """
        self.ensure_one()
        if not value:
            return "", ""
        import pytz
        try:
            if isinstance(value, str):
                value = fields.Datetime.from_string(value)
            aware_utc = (
                pytz.utc.localize(value) if value.tzinfo is None
                else value.astimezone(pytz.utc)
            )
            local_dt = aware_utc.astimezone(pytz.timezone(self._bf_reader_tzname()))
            return local_dt.strftime("%Y-%m-%d"), local_dt.strftime("%H:%M")
        except Exception as e:
            _logger.warning("start_local compute failed for booking %s: %s", self.id, e)
            return value.strftime("%Y-%m-%d"), value.strftime("%H:%M")

    def get_timezone_label(self):
        """Étiquette du fuseau dans lequel l'heure vient d'être rendue.

        Le MÊME rendez-vous part au client en heure de Montréal et à
        l'organisateur en heure d'Auckland — `_send_appointment_email` pose le
        fuseau par destinataire, c'est voulu. Mais sans étiquette, les deux
        courriels annoncent deux heures (et parfois deux dates) différentes
        pour une seule rencontre, et rien ne permet de trancher. Constaté au
        QA du 2026-07-30 : « 2026-08-31 18:30 » au client, « 2026-09-01 10:30 »
        à l'organisateur.

        Abréviation quand la locale en a une (« HAE » en fr_CA), nom de ville
        sinon (« Auckland ») : Babel rend « +1200 » pour la Nouvelle-Zélande,
        ce qui n'aide personne.
        """
        self.ensure_one()
        when = self.start or self.cancelled_start
        if not when:
            return ""
        import pytz
        try:
            from babel.dates import format_datetime
            if isinstance(when, str):
                when = fields.Datetime.from_string(when)
            aware_utc = pytz.utc.localize(when) if when.tzinfo is None else when
            tz = pytz.timezone(self._bf_reader_tzname())
            locale = self._appt_locale()
            local_dt = aware_utc.astimezone(tz)
            short = format_datetime(local_dt, "zzz", tzinfo=tz, locale=locale)
            if short and not short[0].isdigit() and short[0] not in "+-":
                return short
            return format_datetime(local_dt, "VVV", tzinfo=tz, locale=locale)
        except Exception as e:
            _logger.warning("tz label unavailable for booking %s: %s", self.id, e)
            return ""

    def get_cancelled_start_display(self):
        """(date, heure) du créneau perdu, pour les courriels d'annulation.

        `action_cancel` déprogramme la réservation, donc `start` est déjà vide
        quand le courriel se rend : on retombe sur la copie prise à
        l'annulation.
        """
        self.ensure_one()
        return self._bf_local_strings(self.start or self.cancelled_start)

    def bf_previous_start_display(self):
        """(date, heure) du créneau que le client TENAIT avant de déplacer.

        🔴 PUBLIQUE : le gabarit de l'organisateur l'appelle, et le QWeb d'un
        `mail.template` refuse les méthodes en `_`.

        ⚠️ La valeur ne vit PAS ici. Une annulation efface `start` et on en
        garde une copie dans `cancelled_start` ; un déplacement, lui, le
        REMPLACE, et il n'y a rien à copier au moment où ça arrive. Ce qui
        garde l'ancienne heure est la référence posée sur l'événement d'agenda
        par `bf_calendar_invite` : c'est par définition « ce que
        les invités tiennent », donc exactement ce que l'organisateur doit
        lire ici.

        Lien MOU : sans ce module, on rend un couple vide et le gabarit saute
        sa ligne, comme il le fait déjà pour une annulation sans date connue.
        """
        self.ensure_one()
        evenement = self.meeting_id
        if not evenement or "bf_change_baseline" not in evenement._fields:
            return self._bf_local_strings(False)
        try:
            reference = evenement.sudo()._bf_change_baseline_read()
        except Exception:  # noqa: BLE001 - un courriel ne tombe pas sur sa date
            _logger.warning(
                "bf_appointment : référence de changement illisible sur la "
                "réservation %s.", self.id,
            )
            return self._bf_local_strings(False)
        return self._bf_local_strings(
            fields.Datetime.to_datetime(reference.get("start")) or False
        )

    def get_start_display(self):
        """(date longue, heure) du créneau, dans le fuseau du LECTEUR.

        La page publique de confirmation rendait ces deux valeurs avec
        ``t-field="booking_sudo.start"``. Ça ne pouvait pas fonctionner : le
        convertisseur QWeb (``ir_qweb_fields.record_to_html``) fait
        ``record.with_context(**self.env.context)`` — il ÉCRASE le contexte du
        record par celui du rendu. Le ``with_context(tz=...)`` posé par le
        contrôleur est donc lettre morte, et ``context_timestamp`` retombe sur
        ``env.user.tz`` : l'usager ``public`` n'en a aucun, donc UTC. Un
        rendez-vous de 14:30 à Montréal s'affichait « 18:30 » juste au-dessus
        de l'étiquette « Montréal ». Invisible en interne : un employé connecté
        a un fuseau, donc la page lui semble correcte.

        ⚠️ C'est la raison de fond pour laquelle le fuseau « revenait » :
        le module a DEUX régies de rendu et une seule est sûre. Tout le reste
        (courriels, .ics, sélecteur de créneaux) passe par le modèle —
        ``start_date_local``, ``get_cancelled_start_display``,
        ``appt_format_*`` — qui résolvent le fuseau du lecteur eux-mêmes. Les
        correctifs de juin 2026 ont durci cette régie-là ; la page, elle,
        lisait encore le champ brut. Toute nouvelle surface publique doit
        passer par une méthode du modèle, jamais par ``t-field`` sur un
        Datetime.

        Rapporté le 2026-08-19 : une personne a repris trois fois la même
        réservation de 16:00 parce que la page lui répondait 20:00.
        """
        self.ensure_one()
        if not self.start:
            return "", ""
        import pytz
        from babel.dates import format_datetime
        value = self.start
        if isinstance(value, str):
            value = fields.Datetime.from_string(value)
        # Même priorité que _send_appointment_email : le fuseau explicite du
        # contexte quand le contrôleur en pose un, sinon celui du réservant.
        tz_name = self.env.context.get("tz") or self._get_booker_display_tz()
        try:
            local_dt = pytz.utc.localize(value).astimezone(pytz.timezone(tz_name))
        except Exception as e:  # pragma: no cover - fuseau invalide
            _logger.warning(
                "get_start_display: fuseau %s inutilisable sur la réservation "
                "%s (%s), rendu en UTC", tz_name, self.id, e,
            )
            local_dt = pytz.utc.localize(value)
        # Naïf volontairement : babel ne reconvertit pas, il imprime l'horloge
        # murale telle quelle. Passer le datetime averti ferait dépendre le
        # résultat du paramètre tzinfo de babel.
        naive_local = local_dt.replace(tzinfo=None)
        locale = self._appt_locale()
        return (
            format_datetime(naive_local, "EEEE d MMMM yyyy", locale=locale),
            format_datetime(naive_local, "HH:mm", locale=locale),
        )

    def _sync_meeting(self):
        """Suppress calendar.event invite/update notifications, then guarantee
        the expected attendees are on the event.

        The core's _sync_meeting creates and writes the linked
        calendar.event with mail_notify_author=True (set in the core's
        calendar_event create override) and from_ui=True on reschedule.
        Both paths fire the stock Odoo "Date mise à jour" notification to
        the booker, on top of our own branded confirmation/reminder
        emails. Inject suppression context before delegating so attendees
        do not get the duplicate calendar invite.

        Puis on ré-affirme les participants. `_prepare_meeting_vals` construit
        la bonne liste, mais elle n'atterrit que si l'événement la reçoit au
        moment où il est créé : les commandes `(4, id)` sont additives, donc un
        événement né sans ses participants ne se répare jamais tout seul. Vécu
        sur un rendez-vous réel (2026-07-15), sorti avec le seul partenaire
        de l'organisateur — ajouté 13
        minutes plus tard par le recalcul de `partner_ids` — sans jamais voir ni
        le client ni la ressource. La fenêtre exacte nous a échappé : la même
        méthode rejoue aujourd'hui la bonne liste. On arrête donc d'en dépendre
        et on vérifie à chaque synchro.
        """
        result = super(
            ResourceBooking,
            self.with_context(
                no_mail_to_attendees=True,
                mail_notify_author=False,
                mail_create_nosubscribe=True,
                mail_create_nolog=True,
                mail_notrack=True,
                tracking_disable=True,
                dont_notify=True,
            ),
        )._sync_meeting()
        self._bf_ensure_meeting_attendees()
        return result

    def _bf_ensure_meeting_attendees(self):
        """Ajoute au calendar.event les participants attendus qui manquent.

        Purement additif : ce que quelqu'un a ajouté à la main sur l'événement
        reste en place. Le retrait des ressources non retenues d'un K-of-N reste
        la responsabilité d'`action_confirm`.
        """
        # Même garde de récursion que la synchronisation du cœur (R17).
        already_syncing = self.env.context.get("syncing_booking_ids") or []
        for reservation in self - self.browse(already_syncing):
            meeting = reservation.meeting_id
            if not (meeting and reservation.start):
                continue
            missing = (
                reservation.partner_ids | reservation._bf_assigned_partners()
            ) - meeting.partner_ids
            if missing:
                meeting.with_context(
                    no_mail_to_attendees=True,
                    dont_notify=True,
                ).partner_ids = [(4, partner.id, 0) for partner in missing]

    def write(self, vals):
        """Sérialiser les prises de créneau quand un créneau a plusieurs places.

        ⚠️ Le contrôle de disponibilité est une LECTURE, et deux lectures
        simultanées voient la même place libre. Avec le plafond habituel de 1,
        c'est sans conséquence : la contrainte du cœur repose sur l'événement
        d'agenda déjà écrit, et la deuxième transaction échoue. Au-delà de 1,
        deux visiteurs peuvent lire « 2 réservations sur 3 » en même temps et
        écrire tous les deux, ce qui donne 4 personnes pour 3 places.

        On pose donc un verrou sur la LIGNE DU TYPE, et seulement quand l'heure
        est écrite sur un type à plusieurs places : la page publique, qui ne
        fait que regarder la grille, n'attend jamais.

        Un déplacement monte aussi la révision du `.ics` (`_bf_ics_revisions`),
        dans la même écriture : une écriture à part repasserait par la
        synchronisation de l'événement.
        """
        if self and {"start", "duration"} & set(vals) and self._bf_is_staff_user():
            # Déplacement par l'équipe, voir `_bf_moved_by_staff`.
            self = self.with_context(bf_staff_reschedule=True)
        if "start" in vals:
            types = self.mapped("type_id").filtered(
                lambda t: (t.slot_capacity or 1) > 1
            )
            if types:
                self.env.cr.execute(
                    "SELECT id FROM resource_booking_type WHERE id IN %s "
                    "ORDER BY id FOR UPDATE",
                    (tuple(types.ids),),
                )
        revisions = self._bf_ics_revisions(vals)
        if not revisions:
            return super().write(vals)
        if len(self) == 1:
            return super().write(dict(vals, bf_ics_sequence=revisions[self.id]))
        resultat = True
        for reservation in self:
            valeurs = vals
            if reservation.id in revisions:
                valeurs = dict(vals, bf_ics_sequence=revisions[reservation.id])
            resultat = super(ResourceBooking, reservation).write(valeurs) and resultat
        return resultat

    # ------------------------------------------------------------------
    # Identité du .ics
    # ------------------------------------------------------------------

    def _bf_ics_uid(self):
        """L'UID de tout `.ics` envoyé pour cette réservation.

        🔴 La formule est celle que la confirmation emploie depuis toujours, à
        l'octet : les réservations déjà confirmées ont reçu cet UID, et leurs
        avis suivants doivent retrouver la même entrée d'agenda. La changer
        doublerait la rencontre dans l'agenda de chacune.
        """
        self.ensure_one()
        base_url = self.get_base_url()
        hote = base_url.split("//")[1] if "//" in base_url else "odoo"
        return f"bf-appointment-{self.id}@{hote}"

    def _bf_ics_sequence(self):
        """Le SEQUENCE du prochain `.ics` de cette réservation.

        Le plus grand du plancher de la réservation et de la révision de son
        événement d'agenda, quand `bf_calendar_invite` en tient une (lien mou) :
        l'avis de changement de ce module part avec celle de l'événement, et le
        rappel suivant ne doit pas reculer derrière lui.
        """
        self.ensure_one()
        sequence = self.bf_ics_sequence or 0
        evenement = self.sudo().meeting_id
        if evenement and "bf_ics_sequence" in evenement._fields:
            sequence = max(sequence, evenement.bf_ics_sequence or 0)
        return sequence

    def _bf_ics_revisions(self, vals):
        """{id: nouveau plancher} des réservations que `vals` déplace.

        Un déplacement est un changement de `start` ou de `duration` sur une
        réservation qui avait déjà une heure : la première prise de créneau
        n'est pas une révision. Retirer l'heure en est une : l'événement
        disparaît avec elle, et celui de la prochaine heure repart de zéro,
        alors que les agendas tiennent encore l'ancien `.ics`.
        """
        revisions = {}
        if not {"start", "duration"} & set(vals):
            return revisions
        for reservation in self:
            if not reservation.start or not reservation.active:
                continue
            bouge = (
                "start" in vals
                and fields.Datetime.to_datetime(vals["start"]) != reservation.start
            ) or (
                "duration" in vals
                and float(vals["duration"] or 0) != float(reservation.duration or 0)
            )
            if bouge:
                revisions[reservation.id] = reservation._bf_ics_sequence() + 1
        return revisions

    # ------------------------------------------------------------------
    # Déplacer par l'équipe, depuis l'agenda ou la fiche (2.62.0)
    # ------------------------------------------------------------------

    @api.model
    def _bf_is_staff_user(self):
        """L'utilisateur courant gère-t-il les rendez-vous, au back-office ?

        ⚠️ `env.user` et non `env.su` : la page publique écrit en `sudo()`, et
        `sudo()` garde l'utilisateur public. Un client ne passe donc jamais
        par ici, pas plus que ce qui porte `using_portal`.
        """
        if self.env.context.get("using_portal"):
            return False
        user = self.env.user
        return bool(user) and user._is_internal() and user.has_group(
            "bf_booking.group_manager"
        )

    def _bf_moved_by_staff(self):
        """Le contrôle en cours juge-t-il un DÉPLACEMENT fait par un gestionnaire ?

        Les disponibilités d'un type disent ce qu'on OFFRE au client. Elles ne
        disent pas où l'équipe a le droit de placer une rencontre qu'elle a
        négociée elle-même. Mesuré en production : déplacer un rendez-vous hors
        des heures offertes rendait le refus anglais de l'ancien cœur, qui
        disait qu'aucune ressource n'était choisie, sans issue.

        🔴 Le rôle ne suffit pas, il faut aussi le drapeau
        `bf_staff_reschedule`, posé par les deux portes d'un déplacement : la
        fiche (`write` ci-dessus) et l'agenda (`calendar.event.write`). Sans
        lui, toute CRÉATION faite par un compte gestionnaire passerait outre
        les disponibilités, et ces comptes-là ne sont pas tous des humains :
        le super-utilisateur, les automatisations, les formulaires d'accueil.
        """
        return bool(self.env.context.get("bf_staff_reschedule")) and (
            self._bf_is_staff_user()
        )

    def _get_best_combination(self):
        """Ne jamais lâcher la ressource en place, hors de la page publique.

        🔴 C'est ICI que naissait le faux motif. À chaque changement d'heure,
        `_compute_combination_id` du cœur repasse par cette méthode. Quand
        aucune combinaison n'est libre au nouvel horaire, elle rend un vide et
        la ressource est effacée. Ensuite, de deux choses l'une : la contrainte
        Python refuse une réservation « sans ressource » (le message rencontré
        en production), ou la contrainte SQL `combination_required_if_event` part
        la première et l'écran montre une erreur de base de données.

        Garder la combinaison ramène la décision là où elle doit se prendre,
        dans `_check_scheduling`, qui laisse passer un gestionnaire et donne la
        vraie raison aux autres. La page publique n'est pas touchée : le cœur y
        lève son propre refus avant d'arriver au vide.

        La combinaison n'est gardée que si le type l'offre encore : après un
        changement de type, une ressource étrangère au nouveau type n'a pas à
        survivre.
        """
        best = super()._get_best_combination()
        if best or not self.combination_id:
            return best
        if self.combination_id not in self.type_id.combination_rel_ids.combination_id:
            return best
        return self.combination_id

    def _check_scheduling(self):
        """Laisser passer un gestionnaire, et dire la vraie raison aux autres.

        Un gestionnaire garde un seul contrôle : une rencontre planifiée doit
        tenir une ressource, sinon plus rien ne la retient dans les créneaux.
        Tout le reste (heures offertes, créneau déjà pris) est un choix qu'il
        fait en connaissance de cause, et le suivi de `start` dit qui l'a fait.

        Pour les autres, la décision reste celle du cœur : on n'en réécrit que
        le message, parce qu'une ressource vidée par l'attribution automatique
        veut dire « personne n'est libre », pas « personne n'a été choisi », et
        pour donner le motif de chaque réservation. Le message de l'ancien cœur
        était de plus en anglais (son fr.po était vide).
        """
        if self._bf_moved_by_staff():
            sans_ressource = self.filtered("meeting_id") - self.with_context(
                active_test=False,
            ).filtered("combination_id.resource_ids")
            if sans_ressource:
                raise ValidationError(sans_ressource._bf_scheduling_message())
            return
        try:
            return super()._check_scheduling()
        except ValidationError:
            message = self._bf_scheduling_message()
            if not message:
                # Notre lecture ne retrouve pas le refus du cœur : son message
                # vaut mieux qu'aucun.
                raise
            raise ValidationError(message) from None

    def _bf_scheduling_problems(self):
        """Même lecture que le contrôle de planification du cœur (R12), pour que
        le motif affiché soit celui qui a réellement bloqué.
        """
        problemes = []
        maintenant = fields.Datetime.now()
        for reservation in self.filtered("meeting_id"):
            combinaison = reservation.with_context(active_test=False).combination_id
            if not combinaison.resource_ids:
                if reservation.combination_auto_assign:
                    motif = _("no resource free at this time")
                else:
                    motif = _("no resource assigned")
                problemes.append((reservation, motif))
                continue
            if not reservation.start or (
                reservation.stop and reservation.stop < maintenant
            ):
                continue
            debut = reservation._en_fuseau(reservation.start)
            fin = reservation._en_fuseau(reservation.stop or reservation.start)
            disponible = reservation._get_intervals(debut, fin)
            if not _availability_is_fitting(disponible, debut, fin):
                problemes.append((reservation, _("slot not free")))
        return problemes

    def _bf_scheduling_message(self):
        problemes = self._bf_scheduling_problems()
        if not problemes:
            return ""
        lignes = "\n".join(
            f"{booking.display_name} : {motif}" for booking, motif in problemes
        )
        message = _(
            "Time refused for:\n%s\nCheck the type's schedule, the "
            "resource's schedule and its other appointments.",
            lignes,
        )
        if not self._bf_is_staff_user():
            message += "\n\n" + _(
                "An appointment manager can move them anyway."
            )
        return message

    def action_confirm(self):
        """Confirmer : salle visio, participants K-of-N, puis consentements.

        ⚠️ UNE SEULE définition d'`action_confirm` dans cette classe, et ça
        n'est pas une préférence de style. Le lot 2.49.0 a ajouté l'accroche
        des consentements dans un SECOND `def action_confirm` plus bas dans le
        même corps de classe : Python garde le dernier, sans un mot. La
        génération de l'URL de vidéoconférence — dont ce corps-ci est le seul
        appelant — a donc cessé d'exister le jour du déploiement, et les
        rendez-vous confirmés ensuite sont sortis avec le lien de la salle
        GÉNÉRIQUE partagée au lieu de leur salle dédiée. Aucun test ne
        touchait la visio, d'où le silence (voir `test_video_room.py`, écrit
        pour ça, et le contrôle statique qui refuse une méthode définie deux
        fois).

        Ordre volontaire : tout ce qui peut lever ou être annulé passe AVANT
        la demande de consentement, qui peut écrire à un client. Un rollback
        ne rappelle pas un courriel.

        Le drapeau `bf_consents_handled` est posé par la page de choix de
        créneau, qui pose les questions SUR PLACE : sans lui, la demande
        partirait avant que la réponse donnée à l'écran soit consignée, et la
        personne recevrait un courriel lui redemandant ce qu'elle vient
        d'accorder.

        The core's action_confirm unions in `combination_id.resource_ids.user_id.partner_id`
        on the meeting (re-adding ALL combination resources, including non-attendees
        for K-of-N). We post-process to keep only `attendee_resource_ids` partners.
        """
        result = super().action_confirm()
        for booking in self:
            # K-of-N: remove non-attendee resource partners from the meeting.
            combo = booking.combination_id
            if combo and 0 < combo.min_required < len(combo.resource_ids) and booking.meeting_id:
                full_partners = combo.resource_ids.filtered(
                    lambda r: r.resource_type == "user"
                ).mapped("user_id.partner_id")
                attendee_partners = booking.attendee_resource_ids.filtered(
                    lambda r: r.resource_type == "user"
                ).mapped("user_id.partner_id")
                excluded = full_partners - attendee_partners
                if excluded:
                    booking.meeting_id.partner_ids -= excluded
            # 18.0.3.2.0 : le lien que le demandeur a fourni passe
            # devant le fournisseur du type, qui n'est alors pas sollicité du
            # tout (aucune salle Talk, aucun Meet demandé à Google). Lu ICI et
            # pas dans `_generate_video_url` : un satellite qui la surcharge
            # sans appeler `super()` pour son fournisseur sauterait la lecture.
            lien_demandeur = booking._bf_client_meeting_link()
            if lien_demandeur:
                booking._bf_apply_client_meeting_link(lien_demandeur)
            elif (
                booking.type_id.video_provider
                and booking.type_id.video_provider != "none"
            ):
                url = booking._generate_video_url()
                if url:
                    booking.videocall_location = url
        # Consentements en dernier : c'est le seul geste de cette méthode qui
        # sorte du système. Les quatre chemins de création finissent ici, y
        # compris la saisie au back-office, qui n'a ni page ni satellite pour
        # la représenter.
        if not self.env.context.get("bf_consents_handled"):
            for booking in self:
                try:
                    booking._bf_ensure_consents(source_note="action_confirm")
                except Exception:
                    _logger.exception(
                        "Consentements à la confirmation (réservation %s)", booking.id)
        return result

    def _bf_assigned_resources(self):
        """Les ressources qui prennent réellement le RDV.

        `attendee_resource_ids` (sous-ensemble K-of-N) quand il est calculé,
        sinon toute la combinaison.
        """
        self.ensure_one()
        return self.attendee_resource_ids or self.combination_id.resource_ids

    def _bf_assigned_partners(self):
        """Partenaires des ressources humaines réellement assignées."""
        self.ensure_one()
        return self._bf_assigned_resources().filtered(
            lambda res: res.resource_type == "user"
        ).mapped("user_id.partner_id")

    def _bf_assigned_user(self):
        """L'utilisateur interne unique derrière les ressources assignées.

        Vide si la combinaison n'en désigne pas exactement un (K-of-N à
        plusieurs personnes, ressources matérielles, utilisateur portail) :
        dans ce cas on laisse l'organisateur tel quel.
        """
        self.ensure_one()
        users = self._bf_assigned_resources().filtered(
            lambda res: res.resource_type == "user"
        ).mapped("user_id").filtered(lambda u: u.active and not u.share)
        return users if len(users) == 1 else self.env["res.users"].browse()

    def _bf_partenaires_des_ressources(self):
        """K-of-N : seules les ressources retenues (`attendee_resource_ids`)
        sont à l'événement (18.0.3.3.5)."""
        return self._bf_assigned_partners()

    def _prepare_meeting_vals(self):
        """Override to use attendee_resource_ids (K-of-N aware) instead of
        combination_id.resource_ids when populating calendar.event partners,
        and to pin the organizer on the resource actually assigned.

        Le contrôleur d'intake ne peut que *deviner* l'organisateur (il prend
        la 1re combinaison du type) : au moment du formulaire, le créneau n'est
        pas encore choisi. Sur un type qui offre plusieurs personnes, le RDV
        atterrissait donc toujours au nom de la 1re, même quand c'est une autre
        qui prend le créneau. Une fois la combinaison assignée, on connaît la
        réponse : on recale l'organisateur dessus.
        """
        vals = super()._prepare_meeting_vals()
        # Le sujet réel du rendez-vous, pas la consigne du formulaire.
        vals["description"] = self._bf_meeting_description()
        # 🔴 La marque d'annulation se repose ICI, et pas seulement dans
        # `action_cancel`. `_sync_meeting` du cœur tourne à CHAQUE écriture sur la
        # réservation et réécrit l'événement depuis ce dictionnaire, qui pose
        # `show_as="busy"` en dur. Marquer l'événement une fois et s'en remettre
        # au ciel, c'est le voir repasser en « occupé » à la première écriture
        # suivante — sans erreur, sans trace, et avec le statut « annulée »
        # toujours affiché par-dessus. Vécu sur ce lot : le test du créneau
        # rendu échouait pendant que celui du statut passait.
        if not self.active:
            vals["show_as"] = "free"
            if "bf_event_status" in self.env["calendar.event"]._fields:
                vals["bf_event_status"] = "cancelled"
        assigned_user = self._bf_assigned_user()
        if assigned_user:
            vals["user_id"] = assigned_user.id
        # 🔴 18.0.3.3.3 : l'heure ne part qu'à un événement qui ne l'a
        # pas déjà. `calendar.event.write` remet l'ORGANISATEUR « à répondre »
        # dès qu'un autre usager lui écrit `start` ou `stop`, même inchangés
        # (« quelqu'un d'autre a déplacé l'événement »). Ci-dessus, on fait de
        # la personne assignée l'organisatrice ; la synchronisation, qui tourne
        # à chaque enregistrement de la réservation, effaçait donc son « accepté »
        # de naissance (7.1, combinaison choisie à la main) et même la réponse
        # qu'elle avait donnée elle-même. Un VRAI déplacement écrit toujours
        # l'heure, et la remet à répondre comme Odoo le veut.
        #
        # « Même créneau » = même début et même durée à 2 décimales, l'arrondi
        # de l'agenda (`calendar.event._get_duration`), et PAS la même fin :
        # avant bf_booking 18.0.2.2.7, la réservation calculait sa fin sans
        # arrondi (20 min = 0,33 h → fin à 19 min 48 s), l'agenda la dérive de sa
        # propre durée. Comparer les fins réécrivait l'heure une fois sur deux sur
        # un créneau de 20 min, et un événement d'avant la
        # migration peut encore porter l'ancienne fin. `duration` part avec
        # l'heure : écrite seule, elle fait recalculer la fin de l'événement
        # (`_compute_stop`), qui bougeait, et la garde de délai de bf_booking
        # prenait ce recalcul pour un déplacement.
        #
        # Sauf en attribution AUTOMATIQUE quand l'organisatrice change : pour un
        # événement qui existe, le repli de 7.1 (bf_booking) faisait naître
        # « acceptée » la personne de la combinaison, attribution automatique
        # comprise. L'heure réécrite la remet à répondre, comme en 18.0.3.3.2.
        # D'où cette garde APRÈS l'organisatrice.
        # bf_booking 18.0.2.2.7 corrige le repli ; la garde reste pour
        # un cœur plus ancien.
        evenement = self.meeting_id
        if (
            evenement
            and vals.get("start")
            and evenement.start == vals["start"]
            and float_compare(
                evenement.duration, vals.get("duration") or 0.0, precision_digits=2
            )
            == 0
            and (
                not self.combination_auto_assign
                or evenement.user_id.id == vals.get("user_id")
            )
        ):
            for champ in ("start", "stop", "duration"):
                vals.pop(champ, None)
        if not self.attendee_resource_ids:
            return vals
        # Replace resource_partners with K-of-N subset
        full_resource_partners = self.combination_id.resource_ids.filtered(
            lambda res: res.resource_type == "user"
        ).mapped("user_id.partner_id")
        attendee_partners = self.attendee_resource_ids.filtered(
            lambda res: res.resource_type == "user"
        ).mapped("user_id.partner_id")
        # Remove any partners from the full set that aren't in the K subset,
        # then ensure the K subset partners are present.
        partner_cmd = list(vals.get("partner_ids", []))
        # Strip the core's add commands for non-attendee resource partners
        excluded_partner_ids = (full_resource_partners - attendee_partners).ids
        partner_cmd = [
            cmd for cmd in partner_cmd
            if not (cmd[0] == 4 and cmd[1] in excluded_partner_ids)
        ]
        # Ensure attendee subset is added
        for p in attendee_partners:
            if not any(c[0] == 4 and c[1] == p.id for c in partner_cmd):
                partner_cmd.append((4, p.id, 0))
        vals["partner_ids"] = partner_cmd
        return vals

    def toggle_active(self):
        """Reviving a cancelled booking gives it back to the queue, as before.

        ⚠️ Written because keeping the meeting quietly changed what the core's
        "Set pending" button does. `state` is computed from `meeting_id`: with
        the meeting deleted, un-archiving returned the booking to `pending`,
        which is what the label promises. With the meeting kept, the very same
        click would return it to `scheduled` — on a slot that was struck out,
        and to a guest who has been told it is not happening.

        So the kept meeting is dropped at that moment. The trace is worth
        having for a cancellation; it is not worth having for a booking someone
        has just put back in the queue for a new slot.
        """
        revived = self.filtered(lambda booking: not booking.active)
        meetings = revived.mapped("meeting_id")
        result = super().toggle_active()
        alive = meetings.exists()
        if alive:
            alive.with_context(
                no_mail_to_attendees=True,
                tracking_disable=True,
                mail_notrack=True,
            ).unlink()
        return result

    def action_unschedule(self):
        """Unschedule, unless we are cancelling and keeping the meeting.

        ⚠️ The flag is read here and set nowhere else than in `action_cancel`,
        which is the point: "unschedule" and "cancel" are two different
        buttons, and only one of them should stop deleting the event.
        Unscheduling means "this booking needs a new slot" — the old event has
        to go, or the agenda shows a meeting for a booking that is back in the
        queue. Cancelling means "this is not happening", and that is the one
        worth remembering.
        """
        if self.env.context.get("bf_cancel_keep_meeting"):
            return
        return super().action_unschedule()

    def _bf_can_keep_meetings(self):
        """Can a cancelled booking keep its meeting on the calendar?

        🔴 Answering yes reverses what this module used to do. Until now a
        cancelled booking had its `calendar.event` unlinked, on purpose: an
        event left behind kept blocking the slot in
        `resource_calendar._get_bookable_intervals`, so the same combination
        answered "no availability" on a slot nobody was using. Measured before
        touching it, on a real calendar: EVERY cancelled booking had
        `meeting_id` empty, without exception. The agenda keeps no trace at all
        of a booking that was made, held a slot, and fell through.

        What makes keeping it safe now is `show_as`, and nothing else: that
        same interval builder counts an event as busy only when
        `show_as == "busy"` (18.0.2.32.0). A cancelled meeting set to "free"
        gives the slot back on the spot while staying visible.

        ⚠️ Guarded on `bf_event_status` existing, i.e. on `bf_calendar_invite`
        being installed. Without it nothing renders the meeting as cancelled —
        the grid would show an ordinary meeting that is not happening, which is
        worse than the old behaviour, not better. On such a database this
        answers no and the old unlink runs unchanged.
        """
        return "bf_event_status" in self.env["calendar.event"]._fields


    def action_cancel(self):
        """Override to preserve access_token AND unlink the orphan calendar.event.

        Two booking-core gotchas patched here:

        1. action_cancel clears access_token, which breaks the "Voir le
           rendez-vous" link in previously-sent confirmation emails. We
           preserve the token so the booker still lands on the confirmation
           page (showing cancelled state).
        2. The old core's action_cancel set active=False on the booking but
           left the linked calendar.event behind. The orphan event kept
           blocking slots in combinations._get_intervals(), so the same
           combination showed "no availability" on slots that should be free. We unlink
           the calendar.event after cancellation. The
           calendar_event._track_subtype override already suppresses any
           tracking notifications on these events, so the unlink is silent.
        """
        tokens = {b.id: b.access_token for b in self}
        # `action_cancel` déprogramme la réservation (start vidé) AVANT que le
        # contrôleur n'envoie les courriels d'annulation : sans cette copie,
        # ceux-ci ne peuvent plus nommer le créneau perdu.
        starts = {b.id: b.start for b in self if b.start}
        keep = self._bf_can_keep_meetings()
        kept = self.mapped("meeting_id") if keep else self.env["calendar.event"]
        meeting_ids = [] if keep else [b.meeting_id.id for b in self if b.meeting_id]
        # L'annulation est une révision du `.ics` (RFC 5545 §3.8.7.4) : un
        # `METHOD:CANCEL` au même SEQUENCE que l'invitation n'est pas plus
        # récent qu'elle, et un agenda peut l'écarter. Lue AVANT : l'événement,
        # et sa révision, peuvent disparaître avec l'annulation.
        revisions = {b.id: b._bf_ics_sequence() + 1 for b in self if b.active}
        result = super(
            ResourceBooking, self.with_context(bf_cancel_keep_meeting=keep)
        ).action_cancel()
        for booking in self:
            token = tokens.get(booking.id)
            if token and not booking.access_token:
                booking.sudo().access_token = token
            start = starts.get(booking.id)
            if start and not booking.cancelled_start:
                booking.sudo().cancelled_start = start
            if booking.id in revisions:
                booking.sudo().bf_ics_sequence = max(
                    revisions[booking.id], booking._bf_ics_sequence() + 1,
                )
        if meeting_ids:
            # Belt + suspenders. The core's action_unschedule unlinks the
            # meeting before we get here, so .exists() filters those out and
            # this is usually a no-op. But if a future core regression or
            # an alternative cancel path leaves the event behind, this
            # ensures the slot is freed immediately.
            events = (
                self.env["calendar.event"]
                .sudo()
                .browse(meeting_ids)
                .exists()
            )
            if events:
                events.with_context(
                    no_mail_to_attendees=True,
                    tracking_disable=True,
                    mail_notrack=True,
                ).unlink()
        # ⚠️ Tout à la fin, après les écritures de jeton et de créneau perdu
        # ci-dessus : chacune repasse par `_sync_meeting`. `_prepare_meeting_vals`
        # sait déjà tenir la marque, ceci la pose pour le cas où rien ne
        # resynchronise (une réservation sans `start`, par exemple).
        kept._bf_mark_cancelled()
        return result

    def _bf_client_meeting_link(self):
        """Le lien de rencontre fourni par le demandeur, sinon False.

        C'est la réponse au champ du formulaire marqué « Lien de visio du
        demandeur » (`appointment.intake.field.is_meeting_link`), repassée
        par le même contrôle qu'à la saisie : une réponse écrite ou corrigée
        au back-office ne vaut pas plus qu'une réponse tapée sur la page.

        Seul un champ du type DE CETTE réservation compte : une réponse
        rattachée au champ marqué d'un autre type (réservation changée de type,
        écriture directe) ne fait pas le lien de celle-ci.
        """
        self.ensure_one()
        hotes_permis = meeting_link_hosts(self.env)
        for answer in self.sudo().intake_answer_ids.sorted(
                lambda a: (a.field_id.sequence, a.field_id.id)):
            if not answer.field_id.is_meeting_link:
                continue
            if answer.field_id.type_id != self.type_id:
                continue
            lien = clean_meeting_link(answer.value, hotes_permis)
            if lien:
                return lien
        return False

    def _bf_apply_client_meeting_link(self, lien):
        """Pose le lien du demandeur comme lien de visio de la réservation.

        Le jeton de salle est posé comme le ferait `_generate_video_url` : la
        page publique y lit la trace qu'une confirmation a eu lieu, et sans lui
        le même créneau renvoyé (double clic, retour arrière) confirmerait une
        seconde fois, courriels compris.
        """
        self.ensure_one()
        if not self.video_room_token:
            self.video_room_token = uuid.uuid4().hex[:12]
        # Une réservation partie en salle de secours garde son drapeau jusqu'à
        # ce que la réparation de la nuit (`_cron_repair_video_rooms`) lui donne
        # une salle Talk, et cette réparation RÉÉCRIT le lien. Le lien du
        # demandeur n'a rien à réparer : le drapeau tombe.
        if self.video_fallback_active:
            self.video_fallback_active = False
        if (self.videocall_location or "").strip() == lien:
            return
        self.videocall_location = lien
        hote = self.with_context(lang=self.user_id.lang or self.env.lang)
        hote._bf_client_meeting_link_note(lien)

    def _bf_client_meeting_link_note(self, lien):
        """Note au fil de la réservation, dans la langue de `self` (l'hôte)."""
        # L'adresse en fin de phrase, sans ponctuation derrière : copiée du
        # fil, elle ne doit pas emporter un point.
        self._message_log(body=_(
            "Meeting link provided by the requester, no room was created "
            "on our side: %s", lien))

    def _generate_video_url(self):
        """Generate video meeting URL based on the type's video provider."""
        self.ensure_one()
        provider = self.type_id.video_provider
        if not provider or provider == "none":
            return False
        # ⚠️ Lu AVANT de poser le jeton, qui est posé juste dessous : un jeton
        # déjà là dit qu'un appel PRÉCÉDENT a donné sa salle à la réservation.
        # Sans lui, c'est une première confirmation, et le lien qu'elle porte
        # (celui du type, recopié par le cœur, ou une salle collée à la main)
        # n'est pas le sien : on ne le reprend ni ne le renomme.
        deja_generee = bool(self.video_room_token)
        if not self.video_room_token:
            self.video_room_token = uuid.uuid4().hex[:12]
        if provider == "jitsi":
            return self._generate_jitsi_url()
        if provider == "nextcloud_talk":
            # Un déplacement repasse par `action_confirm` : la réservation qui a
            # déjà SA salle la garde. Sinon chaque nouvelle heure
            # créait une salle de plus, et les courriels successifs menaient
            # chacun à une salle différente.
            if deja_generee:
                # Le lien est SON lien court (repli Shlink, actif ou réparé) :
                # c'est lui que le client a reçu, il ne change pas ; seule sa
                # cible change.
                if self._shlink_is_ours():
                    return self._nc_talk_room_behind_shlink()
                url = self._nc_talk_reuse_room()
                if url:
                    return url
            return self._nc_talk_url_with_fallback()
        return False

    def _nc_talk_reuse_room(self):
        """L'adresse de la salle Talk propre à cette réservation, renommée à
        la nouvelle heure, ou False s'il faut en créer une.

        On n'en crée une que si la réservation n'a pas de salle à elle (salle
        de repli, lien fixe du type, aucune salle) ou si Nextcloud dit qu'elle
        n'existe plus (404). Toute autre erreur de renommage garde la salle :
        un nom périmé vaut mieux qu'un lien qui change sous les pieds du client.
        """
        self.ensure_one()
        token = self._bf_privacy_talk_token()
        if not token:
            return False
        url = self.videocall_location.strip()
        # L'hôte a changé (type à plusieurs hôtes, attribution automatique) :
        # la salle est modérée par l'ANCIEN. Salle neuve, que le chemin de
        # création donne au nouvel hôte.
        if self.video_room_host_id != self.user_id:
            _logger.info(
                "bf_appointment: hôte changé sur la réservation %s (%s -> %s), "
                "salle Talk neuve au lieu de %s", self.id,
                self.video_room_host_id.login, self.user_id.login, token,
            )
            return False
        # Jamais une salle PARTAGÉE : la salle générique de repli, le lien fixe
        # de N'IMPORTE QUEL type, ou une salle qu'une autre réservation porte
        # aussi (copie au back-office : le lien n'est pas exclu de `copy()`).
        # La renommer l'afficherait à tous, et des clients différents se
        # retrouveraient dans la même salle. Comparé par JETON : une même
        # salle s'écrit de plusieurs façons (`/index.php/call/`, `/call/`,
        # barre finale).
        if token in self._nc_talk_shared_tokens():
            return False
        autres = self.sudo().with_context(active_test=False).search([
            ("id", "!=", self.id),
            ("videocall_location", "like", "/call/%s" % token),
        ])
        if any(_talk_token(b.videocall_location) == token for b in autres):
            return False
        status = self._nc_talk_rename_room(token, self._nc_talk_room_name())
        if status == 404:
            _logger.info(
                "bf_appointment: la salle Talk %s de la réservation %s n'existe "
                "plus, une nouvelle est créée", token, self.id,
            )
            return False
        if status is None or status >= 400:
            _logger.warning(
                "bf_appointment: salle Talk %s gardée sans renommage "
                "(réservation %s, réponse %s)", token, self.id, status,
            )
        return url

    def _nc_talk_shared_tokens(self):
        """Jetons des salles Talk PARTAGÉES : la salle générique de repli et
        le lien fixe de tous les types, archivés compris."""
        liens = [
            self.env["ir.config_parameter"].sudo()
            .get_param("bf_appointment.nc_talk_generic_room_url") or ""
        ]
        liens += self.env["resource.booking.type"].sudo().with_context(
            active_test=False,
        ).search([("videocall_location", "!=", False)]).mapped("videocall_location")
        return {t for t in map(_talk_token, liens) if t}

    def _bf_backfill_video_room_host(self):
        """Réservations d'avant 18.0.2.66.2 : leur salle a été faite pour
        l'organisateur d'alors, qui est encore le leur (un déplacement au
        back-office ne touchait pas la salle). Appelé par la migration ; sans
        lui, toute salle existante serait vue comme celle d'un autre hôte et
        remplacée au premier déplacement."""
        # Ce qui attend encore en mémoire doit être en base avant l'UPDATE brut.
        self.flush_model(["video_room_host_id", "user_id", "video_room_token"])
        self.env.cr.execute("""
            UPDATE resource_booking
               SET video_room_host_id = user_id
             WHERE video_room_token IS NOT NULL
               AND video_room_host_id IS NULL
               AND user_id IS NOT NULL
        """)
        # Lu tout de suite : rien d'autre ne doit passer par le curseur avant.
        rattrapees = self.env.cr.rowcount
        self.invalidate_model(["video_room_host_id"])
        return rattrapees

    def _nc_talk_rename_room(self, token, new_name):
        """Renomme une salle Talk. Rend le code HTTP, ou None si Talk n'est
        pas configuré ou injoignable. Ne lève jamais."""
        ICP = self.env["ir.config_parameter"].sudo()
        base_url = (ICP.get_param("bf_appointment.nc_talk_base_url") or "").rstrip("/")
        talk_login = ICP.get_param("bf_appointment.nc_talk_user")
        password_enc = ICP.get_param("bf_appointment.nc_talk_password_encrypted")
        password = password_enc and self._decrypt_nc_talk_password(password_enc)
        if not (base_url and talk_login and password):
            return None
        try:
            import requests

            response = requests.put(
                f"{base_url}/ocs/v2.php/apps/spreed/api/v4/room/{token}",
                auth=(talk_login, password),
                headers={"OCS-APIREQUEST": "true", "Accept": "application/json"},
                data={"roomName": new_name[:200]},
                timeout=10,
            )
            return response.status_code
        except Exception as e:  # noqa: BLE001
            _logger.error("Failed to rename Nextcloud Talk room %s: %s", token, e)
            return None

    def _nc_talk_room_name(self):
        """Nom de la salle : le titre que les pages à jeton affichent, puis
        l'heure locale du demandeur.

        Le type seul (« Rencontre flexible ») ne disait pas de quelle rencontre
        il s'agissait, et le nom de la fiche que le formulaire public retrouve
        par l'adresse n'a rien à faire là (voir `bf_page_title`).
        """
        self.ensure_one()
        import pytz

        local_start = ""
        if self.start:
            local_start = pytz.utc.localize(self.start).astimezone(
                pytz.timezone(self._get_booker_display_tz())
            ).strftime("%Y-%m-%d %H:%M")
        # Nextcloud caps room names at 200 chars
        return " | ".join(p for p in (self.bf_page_title(), local_start) if p)[:200]

    def _generate_jitsi_url(self):
        """Generate a Jitsi Meet URL."""
        ICP = self.env["ir.config_parameter"].sudo()
        domain = ICP.get_param(
            "bf_appointment.jitsi_domain", "meet.jit.si"
        )
        room_name = f"bf-{self.id}-{self.video_room_token}"
        return f"https://{domain}/{room_name}"

    def _generate_nc_talk_url(self):
        """Generate a Nextcloud Talk room URL via API."""
        ICP = self.env["ir.config_parameter"].sudo()
        base_url = ICP.get_param("bf_appointment.nc_talk_base_url")
        user = ICP.get_param("bf_appointment.nc_talk_user")
        password_enc = ICP.get_param("bf_appointment.nc_talk_password_encrypted")
        if not all([base_url, user, password_enc]):
            _logger.warning(
                "Nextcloud Talk not configured, falling back to type videocall_location"
            )
            return False
        password = self._decrypt_nc_talk_password(password_enc)
        if not password:
            return False
        try:
            import requests

            room_name = self._nc_talk_room_name()

            api_url = f"{base_url.rstrip('/')}/ocs/v2.php/apps/spreed/api/v4/room"
            response = requests.post(
                api_url,
                auth=(user, password),
                headers={
                    "OCS-APIREQUEST": "true",
                    "Accept": "application/json",
                },
                data={
                    "roomType": 3,  # public, anyone with the link can join as guest
                    "roomName": room_name,
                },
                timeout=10,
            )
            response.raise_for_status()
            data = response.json()
            room_token = data["ocs"]["data"]["token"]
            self._nc_talk_grant_moderation(base_url, (user, password), room_token)
            # Les modérateurs posés sont ceux de CET hôte : un déplacement vers
            # un autre hôte ne gardera pas cette salle.
            self.video_room_host_id = self.user_id
            return f"{base_url.rstrip('/')}/index.php/call/{room_token}"
        except Exception as e:
            _logger.error("Failed to create Nextcloud Talk room: %s", e)
            return False

    def _nc_talk_moderator_logins(self):
        """Comptes Nextcloud à installer comme modérateurs de la salle.

        Lus depuis `bf_appointment.nc_talk_moderators`, une liste séparée par
        des virgules (ou des sauts de ligne) dont chaque entrée est soit

        * `compte_nc` — modérateur de toutes les salles du locataire ;
        * `login_odoo=compte_nc` — modérateur des seules salles dont
          `login_odoo` est l'organisateur.

        La forme appariée est celle qui compte dès qu'un locataire a plus d'un
        hôte : sur une base réelle, `info@` et `coordination@` ne doivent pas se
        retrouver modérateurs des rendez-vous l'un de l'autre.

        ⚠️ On découpe sur la virgule et le saut de ligne, jamais sur l'espace :
        un identifiant Nextcloud peut en contenir : « Jane Doe » est une
        forme valide de `user_id` sur un Nextcloud réel.
        """
        self.ensure_one()
        brut = (
            self.env["ir.config_parameter"]
            .sudo()
            .get_param("bf_appointment.nc_talk_moderators", "")
        )
        organisateur = (self.user_id.login or "").strip().lower()
        logins = []
        for entree in re.split(r"[,\n;]", brut or ""):
            entree = entree.strip()
            if not entree:
                continue
            if "=" in entree:
                login_odoo, _sep, compte_nc = entree.partition("=")
                if login_odoo.strip().lower() != organisateur:
                    continue
                entree = compte_nc.strip()
            if entree and entree not in logins:
                logins.append(entree)
        return logins

    def _nc_talk_grant_moderation(self, base_url, auth, room_token):
        """Poser les modérateurs humains sur une salle fraîchement créée.

        Sans cette passe, la salle n'a qu'un participant : le robot qui l'a
        créée. L'hôte doit entrer par le lien public comme un invité — aucun
        droit de modération, aucune notification, et la salle n'apparaît nulle
        part dans sa liste Talk. Défaut vécu le 2026-09-08 sur la salle
        `iugc5bn4`, découvert à l'heure du rendez-vous.

        Trois appels par modérateur, et il en faut trois : la création de salle
        ne prend pas de participants, l'ajout ne rend pas l'`attendeeId`, et
        c'est cet identifiant — pas le nom d'utilisateur — que la promotion
        demande.

        ⚠️ Jamais bloquant. Une salle sans modérateur reste une salle
        joignable ; un rendez-vous ne doit pas tomber parce que Nextcloud a
        hoqueté. Les échecs partent en WARNING et la salle est rendue quand
        même.

        Retourne la liste des comptes réellement promus (pour les tests et le
        rattrapage).
        """
        self.ensure_one()
        logins = self._nc_talk_moderator_logins()
        if not logins:
            return []
        import requests

        racine = "%s/ocs/v2.php/apps/spreed/api/v4/room/%s" % (
            base_url.rstrip("/"), room_token)
        entetes = {"OCS-APIRequest": "true", "Accept": "application/json"}
        poses = []
        for login in logins:
            try:
                reponse = requests.post(
                    racine + "/participants",
                    auth=auth,
                    headers=entetes,
                    data={"newParticipant": login, "source": "users"},
                    timeout=10,
                )
                if reponse.status_code >= 400:
                    _logger.warning(
                        "bf_appointment: Nextcloud refuse d'ajouter %s à la salle %s (%s %s)",
                        login, room_token, reponse.status_code, reponse.text[:200],
                    )
                    continue
                attendee_id = self._nc_talk_attendee_id(racine, auth, entetes, login)
                if not attendee_id:
                    _logger.warning(
                        "bf_appointment: %s ajouté à la salle %s mais introuvable "
                        "dans ses participants — pas de promotion",
                        login, room_token,
                    )
                    continue
                reponse = requests.post(
                    racine + "/moderators",
                    auth=auth,
                    headers=entetes,
                    data={"attendeeId": attendee_id},
                    timeout=10,
                )
                if reponse.status_code >= 400:
                    _logger.warning(
                        "bf_appointment: promotion de %s refusée sur la salle %s (%s %s)",
                        login, room_token, reponse.status_code, reponse.text[:200],
                    )
                    continue
                poses.append(login)
            except Exception:
                _logger.exception(
                    "bf_appointment: échec de la modération de %s sur la salle %s",
                    login, room_token,
                )
        return poses

    def _nc_talk_attendee_id(self, racine, auth, entetes, login):
        """L'`attendeeId` d'un compte dans une salle, ou False.

        Distinct du nom d'utilisateur : la promotion en modération ne prend que
        cet entier, et l'ajout de participant rend un corps vide.
        """
        import requests

        reponse = requests.get(
            racine + "/participants", auth=auth, headers=entetes, timeout=10)
        if reponse.status_code >= 400:
            return False
        for participant in reponse.json()["ocs"]["data"]:
            if (participant.get("actorType") == "users"
                    and participant.get("actorId") == login):
                return participant.get("attendeeId")
        return False

    def _decrypt_nc_talk_password(self, encrypted_value):
        """Decrypt Nextcloud Talk password using Fernet.

        Raises UserError if the encryption key is missing or decryption fails,
        instead of falling back to returning the raw (potentially plaintext) value.
        """
        if not encrypted_value:
            return False
        try:
            from cryptography.fernet import Fernet, InvalidToken
        except ImportError:
            _logger.error(
                "cryptography package not installed - cannot decrypt NC Talk password"
            )
            return False
        from ._crypto import get_encryption_key
        key = get_encryption_key(self.env, auto_generate=False)
        if not key:
            _logger.error(
                "bf_appointment Fernet key not set (env/odoo.conf/ICP) - cannot decrypt NC Talk password"
            )
            return False
        try:
            f = Fernet(key.encode())
            return f.decrypt(encrypted_value.encode()).decode()
        except InvalidToken:
            _logger.error(
                "NC Talk password decryption failed - key mismatch or corrupted data"
            )
            return False
        except Exception:
            _logger.exception("NC Talk password decryption error")
            return False

    def get_duration_display(self):
        """Return human-readable duration label."""
        self.ensure_one()
        minutes = int(self.duration * 60)
        if minutes >= 60:
            h = minutes // 60
            m = minutes % 60
            return f"{h}h{m:02d}" if m else f"{h}h"
        return f"{minutes} min"

    @api.depends("start")
    def _compute_is_overdue(self):
        """Le verrou de modification et d'annulation.

        Il est piloté par `type_id.modification_lock_hours`, distinct du préavis
        minimum avant réservation (`type_id.modifications_deadline`). Passé le
        verrou, le portail ne permet plus de modifier.
        """
        maintenant = fields.Datetime.now()
        for booking in self:
            verrou = timedelta(hours=booking.type_id.modification_lock_hours or 0)
            booking.is_overdue = bool(booking.start) and (
                maintenant > booking.start - verrou
            )

    # ---- Locale-aware calendar labels (public scheduling page) ----

    def _appt_locale(self):
        """Babel locale code for the current booker context.

        Defaults to fr_CA. Used instead of datetime.strftime('%A'/'%B'),
        which is driven by the server's C locale (LC_TIME) and therefore
        leaked English weekday/month names on the public slot picker even
        for a fr_CA booker.
        """
        return (self.env.context.get("lang") or self.env.lang or "fr_CA").replace("-", "_")

    def appt_format_weekday(self, day):
        """Locale-aware weekday name (e.g. 'lundi') for a slot day header.

        The template span carries `text-capitalize`, so a lowercase babel
        result is displayed capitalized without extra work here.
        """
        from babel.dates import format_date
        return format_date(day, "EEEE", locale=self._appt_locale())

    def appt_format_month(self, day):
        """Locale-aware 'month year' header (e.g. 'juillet 2026')."""
        from babel.dates import format_date
        return format_date(day, "MMMM yyyy", locale=self._appt_locale())

    def appt_format_day(self, day):
        """Le jour d'un en-tête de créneaux : « 5 janvier », « January 5 ».

        18.0.3.3.0. Le format court de la langue rendait « 2027-01-05 »
        chez une langue réglée en ISO, à côté de « Mardi » : une clé de tri, pas
        un jour. Le squelette `MMMMd` laisse babel placer le mois selon la langue.
        L'année est déjà dans l'en-tête du mois, juste au-dessus.
        """
        from babel.dates import format_skeleton
        return format_skeleton("MMMMd", day, locale=self._appt_locale())

    def appt_format_long_date(self, day):
        """La date complète d'un créneau, pour la fenêtre de réservation.

        « Mardi 5 janvier 2027 », « Tuesday, January 5, 2027 ». Majuscule au
        premier mot seulement : `text-capitalize` en mettait une à chaque mot.
        """
        from babel.dates import format_date
        return self.bf_premiere_majuscule(
            format_date(day, "full", locale=self._appt_locale()))

    @api.model
    def bf_premiere_majuscule(self, texte):
        """« mardi 5 janvier 2027 » → « Mardi 5 janvier 2027 ».

        Publique : la page de confirmation l'appelle sur la date longue de
        `get_start_display`. La classe `text-capitalize` qu'elle remplace
        capitalisait chaque mot, d'où « Mardi 5 Janvier 2027 ».
        """
        texte = texte or ""
        return texte[:1].upper() + texte[1:]

    # ---- Titre ----

    @api.model
    def _bf_build_title(self, booking_type, partner=None, booker_name=None, lang=None):
        """Titre lisible d'un rendez-vous : « Type - Organisation x Marque ».

        Sert au nom de la réservation, au titre de l'événement d'agenda et au
        SUMMARY du .ics — un seul endroit à changer. L'ancien « RDV - Prénom
        Nom » ne disait ni de quel type de rencontre il s'agissait ni avec qui,
        ce qui rend l'agenda illisible dès qu'on a plus d'un RDV par jour.

        L'organisation prime sur la personne quand on la connaît (contact
        rattaché à une société, ou société saisie au formulaire) : « Rencontre
        flexible - Acme x Notre marque » se lit mieux que le nom du signataire.
        La marque vient de `appointment_brand_name` pour rester juste sur les
        locataires qui n'affichent pas leur raison sociale.

        ⚠️ `name` est un Char NON traduit : la langue utilisée ici est figée
        pour toujours. Le formulaire public, lui, peut tourner en anglais (un
        préfixe /en/ ou un témoin `frontend_lang`) — sans `lang` explicite, un
        RDV francophone ressortait « Flexible meeting - … » dans l'agenda.
        L'appelant passe donc la langue du réservant (à défaut celle de
        l'organisateur), jamais celle de la requête HTTP.
        """
        lang = lang or (partner.lang if partner else None) or self.env.lang
        if lang:
            booking_type = booking_type.with_context(lang=lang)
            self = self.with_context(lang=lang)
        who = ""
        if partner:
            who = (
                partner.parent_id.name or partner.company_name or partner.name or ""
            ).strip()
        who = who or (booker_name or "").strip()
        company = booking_type.company_id or self.env.company
        brand = (company.appointment_brand_name or company.name or "").strip()
        type_name = (booking_type.name or _("Appointment")).strip()
        if who and brand:
            return f"{type_name} - {who} x {brand}"
        if who:
            return f"{type_name} - {who}"
        return type_name

    @api.private
    def bf_title(self):
        """Titre complet de la rencontre, celui que l'agenda affiche.

        Le nom de la réservation est recopié sur l'événement d'agenda à chaque
        écriture (`_sync_meeting` du cœur), et le SUMMARY du .ics le reprend :
        c'est le titre que l'organisateur lit dans son agenda et que la
        personne voit dans le sien. Les courriels et le .ics disent la même
        chose. Ils nommaient le TYPE (« Rencontre flexible »), plus court et
        générique, qui ne dit ni de quelle rencontre il s'agit ni avec qui.

        ⚠️ Les pages à jeton et la salle Talk passent par `bf_page_title()` :
        ce titre-ci peut nommer l'organisation du carnet, et une réservation
        du formulaire public est retrouvée par la seule adresse tapée.

        Sans underscore : les gabarits de courriel l'appellent, et le QWeb d'un
        `mail.template` refuse une méthode privée. `api.private` la retire du
        RPC : le portail n'a rien à y appeler.
        """
        self.ensure_one()
        titre = (
            self.name
            or self.meeting_id.name
            or self._bf_build_title(self.type_id, partner=self.partner_id)
        )
        return (titre or "").strip()

    @api.private
    def bf_page_title(self):
        """Titre des pages à jeton et de la salle Talk.

        🔴 Le formulaire public retrouve la fiche par l'adresse TAPÉE, sans
        preuve que la personne la possède, et le navigateur part aussitôt vers
        la page du créneau avec le jeton. Le nom de la réservation, bâti sur
        cette fiche, nomme l'organisation du carnet : l'afficher là livrerait
        à quiconque connaît une adresse le nom de la société qui s'y rattache.
        Le contrôleur pose donc `bf_public_title`, bâti sur ce que la personne
        a tapé seulement (la société tapée, sinon le nom tapé), et ces pages
        l'affichent. L'agenda, les courriels (qui partent à l'adresse) et le
        .ics gardent `bf_title()`.

        Vide (lien personnel, réservation faite par l'équipe) : le titre
        complet, celui que l'organisateur a choisi d'envoyer.
        """
        self.ensure_one()
        return (self.bf_public_title or "").strip() or self.bf_title()

    # ---- Description de l'événement d'agenda ----

    # ------------------------------------------------------------------
    # Surface d'ouverture : des liens en plus, posés par un satellite
    # ------------------------------------------------------------------

    def bf_can_reschedule(self):
        """Ce rendez-vous peut-il encore être déplacé par la personne, MAINTENANT ?

        🔴 PUBLIQUE, sans underscore : la page publique et les gabarits de
        courriel l'appellent, et le QWeb d'un `mail.template` refuse une
        méthode dont le nom commence par `_` en rendant « 'NoneType' object is
        not callable », c'est-à-dire aucune confirmation pour personne.

        Quatre conditions, et elles sont là pour qu'aucun lien mort ne soit
        jamais offert. Un lien qui mène à un refus est pire que pas de lien :
        la personne a déjà décidé de déplacer, elle clique, et elle apprend que
        non. Elle annule alors, ce qui est exactement ce qu'on cherche à éviter.

        * la réservation n'est pas annulée et porte une heure ;
        * cette heure est devant nous ;
        * le verrou de modification du type n'est pas passé (`is_overdue`,
          piloté par `modification_lock_hours`) ;
        * le lien ouvre encore le choix d'un créneau (`_link_is_usable`).
        """
        self.ensure_one()
        if self.state == "canceled" or not self.start:
            return False
        if self.start <= fields.Datetime.now():
            return False
        if self.is_overdue:
            return False
        return self._link_is_usable()

    def bf_reschedule_url(self):
        """L'adresse de la page de créneaux pour CETTE réservation.

        La page existe depuis toujours et se défend seule ; ce qui manquait
        était l'adresse dans les mains de la personne. Mesuré en production
        (2026-09-21) : pas un seul vrai déplacement parmi les changements de
        `start` tracés, presque tous des annulations. Un client qui veut
        bouger d'une heure annule et reprend, ce qui produit deux courriels qui
        ne se nomment pas l'un l'autre.
        """
        self.ensure_one()
        # ⚠️ Le jeton se garantit ICI, comme le fait déjà `_send_appointment_email`
        # avant d'écrire un lien dans un courriel. Une réservation créée au
        # back-office ou par un cron n'en a pas, et un lien sans jeton rend
        # `/appointment/b/22//schedule`, c'est-à-dire un 404 offert au client
        # au moment où il essaie de bien faire.
        if not self.access_token:
            self.sudo()._portal_ensure_token()
        if not self.access_token:
            return ""
        base = (self.get_base_url() or "").rstrip("/")
        if not base:
            return ""
        return "%s/appointment/b/%d/%s/schedule" % (
            base, self.id, self.access_token,
        )

    def bf_extra_links(self):
        """Liens supplémentaires à montrer au demandeur, rendus par ce module.

        Rend une liste de dictionnaires ``{'label', 'url', 'help'}`` — vide
        ici. Un satellite la surcharge pour ajouter le sien (premier client :
        l'ordre du jour de la rencontre). Les quatre
        surfaces que voit le demandeur la consomment : le courriel de
        confirmation et les rappels, la page publique du rendez-vous, la
        description de l'``.ics``, et celle de l'événement d'agenda.

        ⚠️ Cette méthode vit ICI et pas dans le satellite. Les gabarits de
        courriel l'appellent depuis leur ``body_html``, qui est du QWeb rendu
        sur le record : sur un locataire sans satellite, une méthode absente
        ferait lever le rendu et le demandeur ne recevrait AUCUNE
        confirmation. Un repli vide est la seule forme sûre.

        ⚠️ Ce qui sort d'ici part à TOUS les participants (la description de
        l'événement n'en porte qu'une), SAUF un lien marqué ``booker_only``
        (18.0.3.3.1) : celui-là ne sort que sur les surfaces du demandeur (page,
        courriels, son ``.ics``), jamais dans la description de l'événement ni
        dans l'``.ics`` d'un invité. Un lien qui porte le jeton de la
        réservation est traité de même, marqué ou non (`_bf_lien_du_demandeur`) :
        un satellite qui reconstruirait les dictionnaires sans la clé ne le
        rouvrirait pas à tous.

        ``help`` est facultatif : une ligne d'explication sous le bouton, que
        seules les surfaces HTML rendent.

        Le module en pose UN lui-même depuis la 18.0.2.61.0 : « Déplacer ce
        rendez-vous ». Il n'apparaît que quand le déplacement est réellement
        possible (voir `bf_can_reschedule`), donc il se retire tout seul quand
        le verrou de modification tombe, sans réglage à tenir à jour.
        """
        self.ensure_one()
        if not self.bf_can_reschedule():
            return []
        url = self.bf_reschedule_url()
        if not url:
            return []
        return [{
            "label": _("Reschedule this appointment"),
            "url": url,
            # 18.0.3.3.1 : porte le jeton du demandeur. Il ne sort que sur ses
            # surfaces à lui (page, courriels, son .ics), jamais dans la
            # description de l'événement d'agenda ni dans le .ics d'un invité,
            # que tous les participants reçoivent.
            "booker_only": True,
            # 18.0.3.3.0 : facultative, lue par la page du rendez-vous.
            # Les courriels et l'.ics ne l'affichent pas.
            "icon": "fa-calendar",
            "help": _("Pick another slot. The old one is freed and you "
                      "receive a confirmation of the new time."),
        }]

    # --- Présence du demandeur ---------------------------------------------

    def bf_attendance_open(self):
        """Vrai tant que la question « serez-vous là? » a encore un sens.

        🔴 PUBLIQUE, sans underscore, pour la même raison que
        `bf_attendance_cta_html` : la page publique l'appelle, et le QWeb refuse
        d'appeler une méthode préfixée. Écrite `_bf_attendance_open`, elle
        faisait échouer le rendu de « Gérer mon rendez-vous » — pas la fonction
        neuve, la page ENTIÈRE, pour tout le monde. Aucun essai ne le voyait :
        aucun ne rend cette page.

        Fermée sur une réservation annulée et après la fin de la rencontre :
        une confirmation qui arrive le lendemain n'épargne aucun déplacement,
        et laisser le lien muter indéfiniment donne un bouton qui réécrit un
        passé que personne ne relira.
        """
        self.ensure_one()
        if self.state not in ("confirmed", "scheduled") or not self.start:
            return False
        fin = self.stop or (self.start + timedelta(hours=self.duration or 1.0))
        return fields.Datetime.now() < fin

    def _bf_attendance_set(self, confirme):
        """Enregistre la réponse du demandeur. Rend True si l'état a changé.

        ⚠️ Appelée SEULEMENT depuis un POST (voir la route). Un GET qui
        mutait a déjà annulé un vrai rendez-vous en production le 2026-08-24,
        par le HEAD d'un antivirus de messagerie. Ici la faute serait plus
        sournoise encore : un lien préchargé marquerait « présence confirmée »
        sans qu'un humain ait cliqué, et le conseiller prendrait la route en
        s'y fiant. Une confirmation fausse est pire qu'une absence de réponse.
        """
        self.ensure_one()
        if not self.bf_attendance_open():
            return False
        etat = "confirmed" if confirme else "declined"
        if self.bf_attendance_state == etat:
            return False
        champ = (
            "bf_attendance_confirmed_at" if confirme
            else "bf_attendance_declined_at"
        )
        self.sudo().write({
            "bf_attendance_state": etat,
            champ: fields.Datetime.now(),
        })
        qui = (self.partner_id and self.partner_id.name) or ""
        self.sudo().message_post(body=Markup("<p>%s</p>") % (
            _("%s has confirmed they will attend.", qui) if confirme
            else _("%s has said they will not attend.", qui)
        ))
        # Un désistement est le signal qui épargne le déplacement : il part
        # tout de suite, sans attendre l'avis planifié de la veille.
        if not confirme:
            gabarit = self.env.ref(
                "bf_appointment.mail_template_organizer_attendance",
                raise_if_not_found=False,
            )
            if gabarit and self.user_id.email:
                self.sudo()._send_appointment_email(
                    gabarit, attach_ics=False, recipient="organizer",
                )
        return True

    def bf_attendance_cta_html(self):
        """Le bouton « Confirmer ma présence » pour un corps de courriel.

        🔴 PUBLIQUE, sans underscore : le QWeb d'un `mail.template` refuse
        d'appeler une méthode préfixée et rend « 'NoneType' object is not
        callable », c'est-à-dire un rappel qui ne part pour PERSONNE, sans
        qu'aucun test Python ne bronche. Même raison que `bf_extra_cta_html`.

        Rend un Markup vide quand la question est fermée : le `t-out` n'écrit
        alors rien et le gabarit reste identique à lui-même.
        """
        self.ensure_one()
        if not self.bf_attendance_open() or not self.access_token:
            return Markup("")
        # ⚠️ `in ("confirmed", "declined")`, PAS `!= "pending"`. Un `default=`
        # ne touche QUE les enregistrements neufs : sur un locataire déjà en
        # service, toutes les réservations d'avant portent NULL, et un champ
        # nul rend False. Écrit `!= "pending"`, le test aurait retiré le bouton
        # de toutes les réservations existantes — c'est-à-dire précisément
        # celles de la personne qui a demandé la fonction. La migration remplit
        # les anciennes lignes, et ce test ne dépend pas d'elle.
        if self.bf_attendance_state in ("confirmed", "declined"):
            return Markup("")
        anglais = (self.env.context.get("lang") or self.env.lang or "").startswith("en")
        libelle = "Confirm my attendance" if anglais else "Confirmer ma présence"
        aide = (
            "One click, then a page to confirm." if anglais
            else "Un clic, puis une page pour confirmer."
        )
        url = "%s/appointment/b/%s/%s/attendance" % (
            self.get_base_url(), self.id, self.access_token,
        )
        company = self.type_id.company_id
        couleur = (company and company.report_brand_primary) or "#714B67"
        return (
            Markup(
                '<p style="text-align:center; margin:24px 0 4px 0;">'
                '<a href="%s" style="background-color:%s; color:#ffffff; '
                'padding:12px 32px; text-decoration:none; border-radius:6px; '
                'font-weight:600; font-size:14px; display:inline-block; '
                "font-family:'Lexend','Segoe UI',Arial,sans-serif;\">%s</a></p>"
            ) % (url, couleur, libelle)
            + Markup(
                '<p style="text-align:center; margin:0 0 8px 0; font-size:13px; '
                "line-height:20px; color:#6B7280; "
                "font-family:'Lexend','Segoe UI',Arial,sans-serif;\">%s</p>"
            ) % aide
        )

    @api.private
    def bf_extra_cta_html(self):
        """Les liens supplémentaires en boutons, pour un corps de courriel.

        🔴 PUBLIQUE, sans underscore, et ce n'est pas un choix de style. Le
        QWeb d'un `mail.template` est un bac à sable qui refuse d'appeler une
        méthode dont le nom commence par `_` : le rendu ne lève pas une erreur
        lisible, il rend « 'NoneType' object is not callable » — c'est-à-dire
        un courriel de confirmation qui ne part pas, pour tout le monde, sans
        qu'aucun test Python ne bronche. Même règle pour `bf_extra_links()`,
        appelée depuis la page publique. Les deux aides qui ne servent qu'au
        Python (`_bf_extra_links_text`, `_bf_extra_links_html`) restent, elles,
        privées.

        Appelée depuis le ``body_html`` des gabarits de rendez-vous. Rend un
        Markup vide quand il n'y a rien — un ``t-out`` sur une chaîne vide
        n'écrit rien, donc le gabarit reste identique à lui-même sur un
        locataire sans satellite.

        Le bouton reprend la couleur de marque de la société du type, comme le
        bouton « Voir mon rendez-vous » juste au-dessus, pour que les deux se
        lisent comme une même famille. Depuis la mise en page commune, c'est
        `report_brand_primary`, celle de l'en-tête.

        18.0.3.3.0 : `@api.private`. Elle porte les liens à jeton des
        consentements : appelable par RPC, elle les rendrait (et les prolongerait)
        à tout usager qui lit le rendez-vous. `@api.private` ne joue qu'au RPC
        (`odoo/service/model.py`) ; le QWeb des courriels l'appelle toujours.
        """
        self.ensure_one()
        # 18.0.3.3.0 : les consentements de la rencontre suivent les
        # liens. Ce crochet ne sert qu'aux courriels de la PERSONNE QUI RÉSERVE
        # (confirmation et rappels, `email_to` = le demandeur) : ses
        # consentements et leurs liens à jeton n'ont rien à faire dans
        # `bf_extra_links`, que l'.ics porte à TOUS les participants.
        consentements = self._bf_consents_html()
        links = self.bf_extra_links()
        if not links:
            return consentements
        company = self.type_id.company_id
        couleur = (company and company.report_brand_primary) or "#714B67"
        parts = []
        for link in links:
            url = (link.get("url") or "").strip()
            label = (link.get("label") or "").strip()
            if not url or not label:
                continue
            aide = (link.get("help") or "").strip()
            parts.append(
                Markup(
                    '<p style="text-align:center; margin:0 0 8px 0;">'
                    '<a href="%s" style="background-color:%s; color:#ffffff; '
                    'padding:12px 32px; text-decoration:none; border-radius:6px; '
                    'font-weight:600; font-size:14px; display:inline-block; '
                    "font-family:'Lexend','Segoe UI',Arial,sans-serif;\">%s</a></p>"
                ) % (url, couleur, label)
            )
            if aide:
                parts.append(
                    Markup(
                        '<p style="text-align:center; margin:0 0 16px 0; '
                        "font-size:13px; line-height:20px; color:#6B7280; "
                        "font-family:'Lexend','Segoe UI',Arial,sans-serif;\">"
                        "%s</p>"
                    ) % aide
                )
        if not parts:
            return consentements
        return Markup('<div style="margin:8px 0 16px 0;">') + Markup("").join(
            parts) + Markup("</div>") + consentements

    # ------------------------------------------------------------------
    # Consentements Loi 25 de la rencontre (18.0.3.3.0)
    # ------------------------------------------------------------------

    _BF_CONSENT_LIBELLES = {
        "recording": ("Enregistrement et transcription de la rencontre",
                      "Meeting recording and transcription"),
        "marketing": ("Infolettre", "Newsletter"),
    }
    _BF_CONSENT_ETATS = {
        "granted": ("Accordé", "Given"),
        "withdrawn": ("Retiré", "Withdrawn"),
        "refused": ("Refusé", "Refused"),
        "expired": ("Expiré", "Expired"),
        "pending": ("En attente de votre réponse", "Awaiting your answer"),
    }
    # Envoi du lien par la page, par consentement : au plus un toutes les 10
    # minutes, et 3 par 24 heures (tout envoi du lien compte, équipe comprise).
    _BF_CONSENT_ENVOI_MINUTES = 10
    _BF_CONSENT_ENVOIS_PAR_JOUR = 3

    def _bf_consent_purposes(self):
        """(code, avis) des consentements qui touchent CETTE rencontre.

        L'enregistrement quand le type l'exige ; l'infolettre quand le type
        l'offre. Rien d'autre : un consentement donné ailleurs (projet, mandat)
        n'a pas sa place sur la page d'un rendez-vous.
        """
        self.ensure_one()
        typ = self.type_id
        purposes = []
        if typ.requires_recording_consent:
            purposes.append(("recording", typ.recording_notice_id))
        if getattr(typ, "offers_newsletter_signup", False):
            purposes.append(("marketing", typ.newsletter_notice_id))
        return purposes

    def _bf_demandeur_par_defaut(self):
        """Le repli du cœur, sans les invités additionnels (18.0.3.3.1).

        Depuis bf_booking 18.0.2.1.0, le demandeur est stocké : le
        premier inscrit, gardé tant qu'il est participant. Ce repli ne sert
        plus que si quelqu'un le retire des participants au back-office. Le
        cœur prendrait alors ``partner_ids[:1]``, dans l'ordre de `res.partner`
        (nom, puis id) : un invité confirmé qui trie avant les autres
        deviendrait « le demandeur » et recevrait ses courriels (confirmation,
        rappels, annulation) avec ses liens à jeton et son ``.ics``. On retire
        donc les invités ; s'il ne reste personne, on garde le repli du cœur.
        """
        demandeur = super()._bf_demandeur_par_defaut()
        # `sudo` : `resource.booking.guest` n'est lisible qu'aux usagers
        # internes, et ce champ se calcule avec les droits de qui écrit (un
        # usager du portail lèverait une AccessError).
        # `_origin` : dans un formulaire, `partner_ids` porte des `NewId` et
        # la soustraction d'enregistrements réels n'en retirait aucun.
        hors_invites = (self.partner_ids._origin
                        - self.sudo().guest_ids.partner_id._origin)
        return hors_invites[:1] or demandeur

    def _bf_consent_booker(self):
        """La personne qui a réservé, quand elle est SANS AMBIGUÏTÉ ; sinon rien.

        `partner_ids[:1]` (`_bf_consent_subject`) suit l'ordre de `res.partner`
        (nom, puis id), pas l'ordre d'ajout : les invités confirmés et les
        participants d'un sondage y entrent, et le premier par ordre alphabétique
        deviendrait « le demandeur » (`partner_id` est stocké depuis bf_booking
        18.0.2.1.0). On retire donc les invités, et
        il doit rester une seule personne, celle à qui le courriel part
        (`partner_id`). Un rendez-vous à plusieurs (sondage, réservé par
        l'équipe pour plusieurs personnes) n'affiche aucun consentement.
        """
        self.ensure_one()
        personnes = self.partner_ids
        if "guest_ids" in self._fields:
            personnes -= self.guest_ids.mapped("partner_id")
        if len(personnes) != 1 or personnes != self.partner_id:
            return self.env["res.partner"]
        return personnes

    def _bf_consent_for(self, code, notice):
        """Le consentement qui fait foi pour (le demandeur, cet objet), ou rien.

        Le PLUS RÉCENT, quel que soit son état : un retrait ou un refus est une
        réponse que la personne doit retrouver ici, pas seulement un accord.
        Les brouillons ne comptent pas : jamais envoyés, ils portent pourtant un
        jeton (`create` en pose toujours un), et leur lien mènerait à une
        réponse refusée (`/respond` exige `pending`). Société du type, ou aucune.
        """
        self.ensure_one()
        partner = self._bf_consent_booker()
        if not partner:
            return self.env["privacy.consent"]
        domain = [
            ("subject_partner_id", "=", partner.id),
            ("purpose_id.code", "=", code),
            ("active", "=", True),
            ("status", "in", tuple(self._BF_CONSENT_ETATS)),
            ("access_token", "!=", False),
        ]
        if notice:
            domain.append(("notice_id", "=", notice.id))
        company = self.type_id.company_id
        if company:
            domain.append(("company_id", "in", (company.id, False)))
        return self.env["privacy.consent"].sudo().search(domain, order="id desc", limit=1)

    @api.private
    def bf_meeting_consents(self, avec_liens=False):
        """Les consentements Loi 25 de la rencontre, prêts à afficher.

        Liste de dicts : `id`, `code`, `label`, `status`, `status_label`, `date`,
        `version`, `url`, `action_label`. Vide quand le type ne touche à aucun
        consentement, ou que la personne n'en a aucun au dossier : la page et
        le courriel n'affichent alors rien.

        🔴 `avec_liens` : SEULEMENT pour le courriel de la personne qui réserve.
        Le lien à jeton d'un consentement permet de le retirer, ou d'y répondre à
        sa place. La page du rendez-vous, elle, s'ouvre par SON jeton, qui circule
        chez des tiers : la description de chaque .ics (organisateur, invités,
        participants d'un sondage), la page de rencontre d'un module compagnon,
        le portail des abonnés. Sans `avec_liens`, `url` est vide, et rien n'est
        écrit (une page vue n'a pas à prolonger quoi que ce soit) ; la page offre
        d'envoyer le lien à l'adresse au dossier (`bf_send_consent_links`).

        Avec `avec_liens`, chaque lien est prolongé (`_extend_access_token`, 90
        jours, même jeton) : la règle de `privacy_consent` pour tout courriel
        qui le porte.
        """
        self.ensure_one()
        en = self._appt_locale().lower().startswith("en")
        i = 1 if en else 0
        lignes = []
        for code, notice in self._bf_consent_purposes():
            consent = self._bf_consent_for(code, notice)
            if not consent:
                continue
            if avec_liens:
                consent._extend_access_token()
            moment = {
                "granted": consent.granted_at,
                "withdrawn": consent.withdrawn_at,
                "refused": consent.refused_at,
                "expired": consent.expires_at,
            }.get(consent.status) or consent.requested_at or consent.create_date
            date = ""
            if moment:
                from babel.dates import format_date
                date = format_date(fields.Datetime.context_timestamp(self, moment).date(),
                                   "long", locale=self._appt_locale())
            libelle = self._BF_CONSENT_LIBELLES.get(code)
            base = (self.get_base_url() or "").rstrip("/")
            url = "%s%s/privacy/consent/%d/%s" % (
                base, consent.with_context(lang=self._appt_locale())._privacy_url_lang(),
                consent.id, consent.access_token) if base and avec_liens else ""
            actif = consent.status == "granted"
            en_attente = consent.status == "pending"
            lignes.append({
                "id": consent.id,
                "code": code,
                "label": libelle[i] if libelle else consent.purpose_id.with_context(
                    lang=self._appt_locale()).name,
                "status": consent.status,
                "status_label": self._BF_CONSENT_ETATS.get(consent.status, ("", ""))[i],
                "date": date,
                # « avis v1.2 » : le nom complet de l'avis (« F-02 — Consentement à
                # l'enregistrement ponctuel de rencontres v1.2 ») redit le libellé.
                "version": ("%s v%s" % ("notice" if en else "avis", consent.notice_version_id.version)
                            if consent.notice_version_id.version else ""),
                "url": url,
                "action_label": (
                    ("View or withdraw", "Voir ou retirer") if actif
                    else ("Answer", "Répondre") if en_attente
                    else ("View", "Voir")
                )[0 if en else 1],
            })
        return lignes

    def _bf_consents_html(self):
        """Les mêmes consentements en bloc de courriel. Markup vide sans rien."""
        self.ensure_one()
        lignes = self.bf_meeting_consents(avec_liens=True)
        if not lignes:
            return Markup("")
        en = self._appt_locale().lower().startswith("en")
        company = self.type_id.company_id
        couleur = (company and company.report_brand_primary) or "#714B67"
        police = "font-family:'Lexend','Segoe UI',Arial,sans-serif;"
        titre = ("Your consents for this meeting" if en
                 else "Vos consentements pour cette rencontre")
        chapeau = ("Under Quebec's Law 25, you can review or withdraw them at any time."
                   if en else
                   "En vertu de la Loi 25, vous pouvez les consulter ou les retirer en tout temps.")
        rangs = []
        for ligne in lignes:
            details = " · ".join(x for x in (ligne["status_label"], ligne["date"], ligne["version"]) if x)
            lien = Markup("")
            if ligne["url"]:
                lien = Markup(
                    '<a href="%s" style="color:%s; text-decoration:underline; font-weight:600;">%s</a>'
                ) % (ligne["url"], couleur, ligne["action_label"])
            rangs.append(Markup(
                '<tr><td style="padding:10px 0; border-top:1px solid #e5e7eb; font-size:14px; '
                'line-height:20px; color:#374151; %s"><strong>%s</strong><br/>'
                '<span style="font-size:13px; color:#6B7280;">%s</span></td>'
                '<td style="padding:10px 0 10px 12px; border-top:1px solid #e5e7eb; text-align:right; '
                'white-space:nowrap; font-size:13px; vertical-align:top; %s">%s</td></tr>'
            ) % (police, ligne["label"], details, police, lien))
        return Markup(
            '<div style="margin:16px 0 8px 0;">'
            '<p style="margin:0 0 2px 0; font-size:14px; font-weight:600; color:#374151; %s">%s</p>'
            '<p style="margin:0 0 6px 0; font-size:13px; line-height:20px; color:#6B7280; %s">%s</p>'
            '<table role="presentation" cellpadding="0" cellspacing="0" border="0" width="100%%" '
            'style="border-collapse:collapse;"><tbody>'
        ) % (police, titre, police, chapeau) + Markup("").join(rangs) + Markup("</tbody></table></div>")

    @api.private
    def bf_send_consent_links(self):
        """Envoyer, depuis la page, le lien de chaque consentement de la rencontre.

        Il part à l'adresse AU DOSSIER (`privacy_consent`, responsables d'un
        mineur compris), jamais à qui clique : la page s'ouvre par un jeton que
        des tiers détiennent (voir `bf_meeting_consents`). Au plus un envoi par
        consentement toutes les `_BF_CONSENT_ENVOI_MINUTES` : la page est
        publique, le bouton ne doit pas servir à inonder une boîte. Rend le
        nombre de consentements dont le lien est parti.
        """
        self.ensure_one()
        maintenant = fields.Datetime.now()
        Message = self.env["mail.message"].sudo()
        envoyes = 0
        for code, notice in self._bf_consent_purposes():
            consent = self._bf_consent_for(code, notice)
            if not consent:
                continue
            # Deux POST simultanés compteraient tous deux zéro : la ligne du
            # consentement est verrouillée jusqu'à la fin de la transaction ; le
            # second, sans attendre, n'envoie rien.
            try:
                with self.env.cr.savepoint(flush=False):
                    self.env.cr.execute(
                        "SELECT id FROM privacy_consent WHERE id = %s FOR UPDATE NOWAIT",
                        (consent.id,))
            except psycopg2.errors.LockNotAvailable:
                continue
            # `_send_consent_mail` note chaque envoi au chatter du consentement
            # (« Courriel du lien vers le consentement … »), réussi ou non.
            domaine = [
                ("model", "=", "privacy.consent"),
                ("res_id", "=", consent.id),
                ("body", "ilike", "du lien vers le consentement"),
            ]
            if Message.search_count(domaine + [("create_date", ">=", fields.Datetime.subtract(
                    maintenant, minutes=self._BF_CONSENT_ENVOI_MINUTES))]):
                continue
            if Message.search_count(domaine + [("create_date", ">=", fields.Datetime.subtract(
                    maintenant, days=1))]) >= self._BF_CONSENT_ENVOIS_PAR_JOUR:
                continue
            if consent._send_consent_link_email():
                envoyes += 1
        return envoyes

    def _bf_lien_du_demandeur(self, link):
        """Ce lien est-il réservé à la personne qui réserve ?

        Marqué ``booker_only``, ou portant le jeton de la réservation : un lien
        à jeton donne la main sur le rendez-vous (voir, déplacer, annuler), il
        ne doit pas sortir vers un invité ni dans la description de
        l'événement, même si le satellite qui l'a posé a oublié la clé.
        """
        if link.get("booker_only"):
            return True
        jeton = self.access_token
        return bool(jeton and jeton in (link.get("url") or ""))

    def _bf_extra_links_text(self, audience="booker"):
        """Les mêmes liens en lignes de texte, pour la description d'un .ics.

        ``audience="guest"`` écarte les liens ``booker_only`` (à jeton du
        demandeur) : le .ics d'un invité ne doit pas lui donner la main sur le
        rendez-vous d'un autre.
        """
        self.ensure_one()
        lignes = []
        for link in self.bf_extra_links():
            if audience != "booker" and self._bf_lien_du_demandeur(link):
                continue
            url = (link.get("url") or "").strip()
            label = (link.get("label") or "").strip()
            if url and label:
                lignes.append("%s : %s" % (label, url))
        return lignes

    def _bf_extra_links_html(self):
        """Les mêmes liens en HTML sobre, pour la description d'un événement.

        ⚠️ Cette description repasse par Nextcloud, qui la rend en texte brut
        puis la renvoie : on reste donc sur des balises que `html2plaintext`
        sait aplatir sans rien perdre, et on écrit l'URL EN CLAIR à côté du
        libellé. Un `<a href>` seul rendrait « Ordre du jour » sans son lien
        dans la moitié des clients d'agenda.
        """
        self.ensure_one()
        parts = []
        for link in self.bf_extra_links():
            # 18.0.3.3.1 : la description de l'événement part à TOUS les
            # participants (avis de changement, .ics, agenda synchronisé) : un
            # lien à jeton du demandeur n'y a pas sa place.
            if self._bf_lien_du_demandeur(link):
                continue
            url = (link.get("url") or "").strip()
            label = (link.get("label") or "").strip()
            if not url or not label:
                continue
            parts.append(
                Markup('<p><strong>%s</strong> : <a href="%s">%s</a></p>')
                % (label, url, url)
            )
        return Markup("").join(parts)

    def _bf_meeting_description(self):
        """Corps de l'événement d'agenda : ce que le demandeur a écrit.

        Le cœur pose ``description = type_id.requester_advice``, c'est-à-dire le
        texte d'accompagnement du formulaire public (« Décrivez brièvement le
        sujet pour qu'on prépare la rencontre… »). C'est une consigne adressée
        au demandeur AVANT qu'il réserve : recopiée dans l'agenda, elle occupe
        exactement la place de sa réponse et n'apprend rien à personne. Et
        comme `calendar_nextcloud_sync` repousse ce champ tel quel
        (html2plaintext) vers le calendrier, l'invitation .ics reçue affiche la
        consigne au lieu du sujet du rendez-vous — constaté sur un rendez-vous réel
        (un rendez-vous client, 2026-08-03), où « De quoi s'agit-il ? » ressortait en texte
        indicatif alors que la réponse était bien enregistrée.

        On rend donc les réponses du formulaire d'accueil — et RIEN quand il
        n'y en a pas. ⚠️ Le conseil au demandeur ne sert plus de repli : un
        lien de réservation personnel ne passe par aucun formulaire, donc la
        consigne y sortait SYSTÉMATIQUEMENT, et une description vide se lit
        mieux qu'une consigne adressée à quelqu'un d'autre, à un moment déjà
        passé. Constaté en production sur un lien personnel, où l'agenda affichait
        « Briefly describe the topic so we can prep… » à la place du sujet.

        ⚠️ Le libellé des questions (`appointment.intake.field.name`) et le
        conseil au demandeur sont des champs TRADUITS, et le formulaire public
        suit la langue de la page (préfixe /en/ ou témoin). Lus dans la langue de la
        requête, ils ressortent « What is this about? » dans l'agenda d'un RDV
        par ailleurs francophone. On fige donc la langue du demandeur, à défaut
        celle de l'organisateur — même règle que `_bf_build_title`.
        """
        self.ensure_one()
        booker = self.partner_id or self.partner_ids[:1]
        lang = booker.lang or self.user_id.lang
        record = self.with_context(lang=lang) if lang else self
        # ⚠️ Confidentialité. Cette description part dans l'invitation .ics
        # reçue par TOUS les participants, et l'agenda n'en porte qu'une : on ne
        # peut pas la personnaliser par destinataire. Dès qu'un invité
        # additionnel est confirmé, les réponses du formulaire sont donc
        # retirées, sauf si le type dit explicitement de les partager. Ce que le
        # demandeur a écrit ne regarde pas forcément les gens qu'il convie.
        partage = record.type_id.guests_see_intake
        invites = record.guest_ids.filtered(lambda g: g.state == "confirmed")
        # ⚠️ Les liens d'un satellite ne sont PAS des réponses de formulaire :
        # ils s'adressent à tous les participants, invités compris, et
        # survivent donc au retrait ci-dessus. C'est aussi pour ça qu'ils sont
        # ajoutés à la fin et pas mêlés aux réponses.
        liens = record._bf_extra_links_html()
        if invites and not partage:
            return liens

        parts = []
        for answer in record.intake_answer_ids:
            value = (answer.value or "").strip()
            if not value:
                continue
            parts.append(
                Markup("<p><strong>%s</strong><br/>%s</p>")
                % (
                    answer.field_name or "",
                    Markup("<br/>").join(value.splitlines()),
                )
            )
        if not parts and not liens:
            return ""
        if booker and parts:
            who = (booker.name or "").strip()
            if booker.email:
                # Parenthèses et non chevrons : la description repasse par
                # Nextcloud, qui la renvoie en texte brut, et un `<courriel>`
                # se fait alors avaler comme une balise au retour en HTML.
                who = ("%s (%s)" % (who, booker.email)).strip()
            if who:
                parts.append(
                    Markup("<p><strong>%s</strong> : %s</p>")
                    % (record.env._("Requester"), who)
                )
        return Markup("").join(parts) + liens

    def _bf_sync_meeting_description(self):
        """Ré-aligne la description de l'événement sur les réponses courantes.

        `_prepare_meeting_vals` ne tourne qu'à la synchro de l'événement. Une
        réponse ajoutée ou corrigée après coup — au backend, ou par tout flux
        qui pose `start` avant d'écrire les réponses — laisserait sinon l'agenda
        sur l'ancien texte. Écriture sans notification : le rendez-vous n'a pas
        bougé, seule sa description est rafraîchie.
        """
        for booking in self:
            meeting = booking.meeting_id
            if not meeting:
                continue
            description = booking._bf_meeting_description()
            if (meeting.description or "") == (description or ""):
                continue
            meeting.with_context(
                no_mail_to_attendees=True,
                dont_notify=True,
                tracking_disable=True,
                mail_notrack=True,
            ).description = description

    # ---- ICS Generation ----

    def _generate_ics_data(self, audience="booker"):
        """Generate ICS calendar data for this booking.

        ``audience="guest"`` (18.0.3.3.1) : le fichier d'un invité additionnel.
        Sans les liens à jeton du demandeur (voir, déplacer, annuler : ils
        donneraient à l'invité la main sur la réservation d'un autre), et sans
        les réponses du formulaire sauf si le type les partage
        (``guests_see_intake``), même règle que la description de l'événement.

        Une réservation annulée rend le même fichier en `METHOD:CANCEL` et
        `STATUS:CANCELLED`, sur le créneau perdu (`cancelled_start`), sous le
        même UID et avec un SEQUENCE plus grand : c'est ce qui retire l'entrée
        de l'agenda. Les invités confirmés sont des ATTENDEE comme la personne
        qui réserve.
        """
        self.ensure_one()
        annulee = self.state == "canceled"
        debut = self.start or (self.cancelled_start if annulee else False)
        if not debut:
            return False
        duration_hours = self.duration or 1.0
        # À la minute, comme la fin de la réservation et celle de l'événement
        # (bf_booking 18.0.2.2.7) : 0,33 h donnait DTEND à 19 min 48 s.
        stop = debut + timedelta(minutes=round(duration_hours * 60))
        # Localize once, in the booker display tz, and reuse for BOTH the
        # human-readable DESCRIPTION and DTSTART/DTEND below — otherwise the
        # notes text renders in naive UTC and contradicts the grid time
        # (the same bug class, just in the .ics body instead of the email).
        tzname = self._get_ics_tzname()
        tz = ZoneInfo(tzname)
        start_local = debut.replace(tzinfo=ZoneInfo("UTC")).astimezone(tz)
        end_local = stop.replace(tzinfo=ZoneInfo("UTC")).astimezone(tz)
        base_url = self.get_base_url()
        booking_url = (
            f"{base_url}/appointment/b/{self.id}/{self.access_token}"
        )
        cancel_url = f"{booking_url}/cancel"
        schedule_url = f"{booking_url}/schedule"
        # Build description with all pertinent info
        desc_parts = [self.bf_title()]
        desc_parts.append("")
        # `strftime("%A %d %B %Y")` suit la locale du PROCESSUS, pas celle du
        # destinataire : un .ics par ailleurs francophone sortait « Thursday 30
        # July 2026 ». Babel, déjà utilisé par le calendrier public, rend la
        # date dans la langue du lecteur.
        from babel.dates import format_date as _babel_format_date
        desc_parts.append(
            _("Date: %s")
            % _babel_format_date(
                start_local.date(), "EEEE d MMMM yyyy", locale=self._appt_locale()
            )
        )
        desc_parts.append(
            _("Time: %s") % start_local.strftime("%H:%M")
        )
        desc_parts.append(
            _("Duration: %s") % self.get_duration_display()
        )
        if self.partner_id:
            desc_parts.append(
                _("Attendee: %s") % self.partner_id.name
            )
        if self.videocall_location:
            desc_parts.append("")
            desc_parts.append(
                _("Video call: %s") % self.videocall_location
            )
        if self.location:
            desc_parts.append(_("Location: %s") % self.location)
        # Intake form answers
        pour_invite = audience != "booker"
        if self.intake_answer_ids and (not pour_invite or self.type_id.guests_see_intake):
            desc_parts.append("")
            for answer in self.intake_answer_ids:
                desc_parts.append(
                    f"{answer.field_name} : {answer.value}"
                )
        if not pour_invite:
            desc_parts.append("")
            desc_parts.append(_("View my appointment: %s") % booking_url)
            desc_parts.append(_("Change the time: %s") % schedule_url)
            desc_parts.append(_("Cancel: %s") % cancel_url)
        # Les liens posés par un satellite (l'ordre du jour, par exemple).
        # ⚠️ Un .ics ne part qu'une fois : ce qui n'existe pas à cette
        # seconde-là n'apparaîtra jamais dans l'agenda du destinataire, et le
        # renvoyer exige une SEQUENCE incrémentée (RFC 5545 §3.8.7.4). Le
        # satellite doit donc avoir fini son travail AVANT l'envoi.
        liens = self._bf_extra_links_text(audience=audience)
        if pour_invite and liens:
            desc_parts.append("")
        desc_parts.extend(liens)
        description = "\n".join(desc_parts)
        # Location
        location = self.videocall_location or self.location or ""
        uid = self._bf_ics_uid()
        # Format dates. Odoo stores datetimes naive-UTC. For America/Toronto we
        # ship a matching VTIMEZONE and render DTSTART/DTEND with TZID; for any
        # other zone we have no VTIMEZONE to ship, so we emit the instant in
        # UTC (DTSTART:...Z), which is unambiguous in every client. A bare TZID
        # with no matching VTIMEZONE is treated as floating local time
        # (RFC 5545 §3.2.19) and mis-renders in strict clients like Outlook
        # desktop. The DTSTAMP stays UTC per RFC 5545 (§3.8.7.2).
        dtstamp = fields.Datetime.now().strftime("%Y%m%dT%H%M%SZ")
        if tzname == "America/Toronto":
            vtimezone_block = _VTIMEZONE_AMERICA_TORONTO
            dtstart_line = f"DTSTART;TZID={tzname}:{start_local.strftime('%Y%m%dT%H%M%S')}\r\n"
            dtend_line = f"DTEND;TZID={tzname}:{end_local.strftime('%Y%m%dT%H%M%S')}\r\n"
        else:
            vtimezone_block = ""
            dtstart_line = f"DTSTART:{debut.strftime('%Y%m%dT%H%M%S')}Z\r\n"
            dtend_line = f"DTEND:{stop.strftime('%Y%m%dT%H%M%S')}Z\r\n"
        summary = _escape_ics(
            self.bf_title()
        )
        # Organizer/Attendee: METHOD:REQUEST requires an ORGANIZER (RFC 5546);
        # ATTENDEE makes the invite RSVP-able in Outlook / Google / Apple Mail.
        organizer_email = (
            self.env.company.email
            or "service@example.com"
        )
        organizer_name = _escape_ics_param(
            self.env.company.name
        )
        ics = (
            "BEGIN:VCALENDAR\r\n"
            "VERSION:2.0\r\n"
            "PRODID:-//Blue Fox Inc//BF Appointment//FR\r\n"
            "CALSCALE:GREGORIAN\r\n"
            f"METHOD:{'CANCEL' if annulee else 'REQUEST'}\r\n"
            + vtimezone_block
            + "BEGIN:VEVENT\r\n"
            f"UID:{uid}\r\n"
            f"SEQUENCE:{self._bf_ics_sequence()}\r\n"
            f"DTSTAMP:{dtstamp}\r\n"
            + dtstart_line
            + dtend_line
            + f"SUMMARY:{summary}\r\n"
            f'ORGANIZER;CN="{organizer_name}":mailto:{organizer_email}\r\n'
        )
        for attendee_name, attendee_email in self._bf_ics_attendees():
            cn = f'CN="{_escape_ics_param(attendee_name)}";' if attendee_name else ""
            ics += (
                f"ATTENDEE;{cn}ROLE=REQ-PARTICIPANT;"
                f"PARTSTAT=NEEDS-ACTION;RSVP=TRUE:"
                f"mailto:{attendee_email}\r\n"
            )
        if location:
            ics += f"LOCATION:{_escape_ics(location)}\r\n"
        if self.videocall_location:
            ics += f"URL:{self.videocall_location}\r\n"
        ics += f"DESCRIPTION:{_escape_ics(description)}\r\n"
        ics += (
            f"STATUS:{'CANCELLED' if annulee else 'CONFIRMED'}\r\n"
            "END:VEVENT\r\n"
            "END:VCALENDAR\r\n"
        )
        return ics.encode("utf-8")

    def _bf_ics_attendees(self):
        """[(nom, adresse)] des ATTENDEE du `.ics` : la personne qui réserve,
        puis les invités confirmés.

        Un même fichier part à chacun : un invité qui reçoit un `METHOD:REQUEST`
        où il ne figure pas n'a rien à accepter, et certains agendas
        l'écartent. Le nom d'un invité n'est donné que s'il est connu
        (`bf_salutation_name`) : une partie d'adresse n'est pas un nom.
        """
        self.ensure_one()
        participants = []
        vues = set()
        if self.partner_id and self.partner_id.email:
            participants.append((self.partner_id.name or "", self.partner_id.email))
            vues.add(self.partner_id.email.strip().lower())
        for invite in self.sudo().guest_ids.filtered(lambda g: g.state == "confirmed"):
            adresse = (invite.partner_id.email or invite.email or "").strip()
            if not adresse or adresse.lower() in vues:
                continue
            vues.add(adresse.lower())
            participants.append((invite.bf_salutation_name(), adresse))
        return participants

    def _get_booker_display_tz(self):
        """Timezone for ALL booker-facing renders: the web confirmation page,
        the ICS attachment, the booker's emails and the default slot picker.

        Priority: the visitor's own browser tz (``bf_visitor_tz``, detected
        on the booking page) → the booking type's display calendar tz (the
        client-facing "display window", Montréal in the NZ two-layer setup) →
        the company calendar tz → configured default.

        Deliberately EXCLUDES the organizer's ``user_id.tz``. The organizer
        sits in Auckland; letting that leak into booker-facing content is
        exactly what made a Montréal client's confirmation and ICS show NZ
        time (measured 2026-06-17). Organizer-facing comms receive the
        organizer tz explicitly via _send_appointment_email.

        Deliberately EXCLUDES ``partner_id.tz`` as well, since 2.56.0. That
        field is not filled by the person it describes: imports and defaults
        write it. On a real database, hundreds of Québec contacts carried
        ``Europe/Paris`` from
        a batch import, so a Montréal slot picker offered Paris hours
        (measured in production, 2026-09-10). The browser says where the reader
        actually is; the contact record only says what was once typed there.
        """
        self.ensure_one()
        cal_type = self.type_id.resource_calendar_id
        cal_company = self.env.company.resource_calendar_id
        return self.env["bf.timezone"].resolve([
            self._bf_trusted_visitor_tz(),
            cal_type.tz if cal_type else None,
            cal_company.tz if cal_company else None,
        ], validate=True)

    def _bf_trusted_visitor_tz(self):
        """The detected browser tz worth honouring, or None.

        "UTC" is dropped: it is what the detection returns when it FAILS, not
        a place a booker of a Québec-facing practice sits. Bookings are stored
        naive-UTC, so honouring it renders the raw UTC instant — a 13:00
        Montréal slot shown as 17:00, the +4h offset reported in production.
        """
        self.ensure_one()
        tz_name = (self.bf_visitor_tz or "").strip()
        return tz_name if tz_name and tz_name != "UTC" else None

    def _get_available_slots(self, start_dt, end_dt):
        """Re-bucket the core's portal slot grid into the booker's display timezone.

        The old core built the slot grid from intervals that each kept their own
        resource calendar's tz. In the NZ two-layer setup that meant the
        Montréal display calendar (America/Toronto) and the Auckland
        availability calendar (Pacific/Auckland) contributed slots in DIFFERENT
        offsets, grouped by ``.date()``. A Québec booker then saw Auckland-time
        bubbles mislabelled under the wrong day -- they picked "19 juin 8h" and
        it landed on the 18th (measured 2026-06-17).

        We convert every slot to ``_get_booker_display_tz()`` (or the explicit
        context tz the picker passes) and regroup by the LOCAL date, deduping
        identical instants, so the picker shows one consistent local grid. Only
        the labelling changes; the underlying instants -- and the confirm step,
        which reads ``slot.isoformat()`` -- are untouched.
        """
        raw = super()._get_available_slots(start_dt, end_dt)
        import pytz
        tz_name = self.env.context.get("tz") or self._get_booker_display_tz()
        try:
            tz = pytz.timezone(tz_name)
        except Exception:  # pragma: no cover - defensive: bad tz string
            return raw
        seen = set()
        regrouped = {}
        for day_slots in raw.values():
            for slot in day_slots:
                aware = slot if slot.tzinfo else pytz.utc.localize(slot)
                local = aware.astimezone(tz)
                key = local.replace(microsecond=0).isoformat()
                if key in seen:
                    continue
                seen.add(key)
                regrouped.setdefault(local.date(), []).append(local)
        for day in regrouped:
            regrouped[day].sort()
        return regrouped

    def _get_ics_tzname(self):
        """IANA TZ name used to render DTSTART/DTEND in the ICS.

        Always the booker display tz: the absolute UTC instant is preserved
        regardless of the TZID, so the organizer's calendar still shows the
        correct local time, while the booker (and our shipped
        VTIMEZONE:America/Toronto block) stay consistent.
        """
        self.ensure_one()
        return self._get_booker_display_tz()

    def _get_ics_attachment(self, audience="booker"):
        """Return an ir.attachment record with the ICS file for email attachment.

        ``audience="guest"`` : voir `_generate_ics_data`.
        """
        self.ensure_one()
        ics_data = self._generate_ics_data(audience=audience)
        if not ics_data:
            return self.env["ir.attachment"]
        attachment = self.env["ir.attachment"].create({
            "name": _("appointment.ics"),
            "type": "binary",
            "datas": base64.b64encode(ics_data),
            "mimetype": "text/calendar",
            "res_model": "resource.booking",
            "res_id": self.id,
        })
        return attachment

    def action_bf_resend_invitations(self):
        """Renvoie l'invitation, avec le gabarit de l'envoi automatique.

        🔴 Ce bouton ouvrait l'assistant de partage d'Odoo
        (`portal.portal_share_action`), qui expédie un texte générique :
        « Cher(e) X, Untel vous a invité à accéder au/à la **resource
        booking** ». Le nom technique du modèle, aucune date, aucune heure,
        aucun fichier d'agenda — et c'est ce qu'un client recevait. Signalé en
        production le 2026-08-26.

        Le renvoi emprunte désormais exactement le chemin de l'envoi
        automatique : même gabarit, même marque, même pièce .ics, même langue
        et même fuseau que le lecteur.
        """
        self.ensure_one()
        servis = self._bf_resend_invitations()
        if not servis:
            raise UserError(_(
                "No one to resend to: this appointment has no reachable "
                "attendee."))
        return {
            "type": "ir.actions.client",
            "tag": "display_notification",
            "params": {
                "type": "success",
                "message": _("Invitation resent to %(nb)s person(s).",
                             nb=servis),
                "next": {"type": "ir.actions.act_window_close"},
            },
        }

    def _bf_resend_invitations(self):
        """Qui reçoit le renvoi, et par quel gabarit. Rend le nombre servi.

        Point d'extension : un module satellite dont la réservation a plusieurs
        destinataires — le sondage de disponibilités en a un par participant —
        surcharge ici plutôt que de refaire le bouton.
        """
        self.ensure_one()
        template = self.env.ref(
            "bf_appointment.mail_template_appointment_confirmation",
            raise_if_not_found=False)
        if not template or not self.partner_ids:
            return 0
        self._send_appointment_email(template, recipient="booker")
        return 1

    def _bf_send_cancellation_notices(self, to_booker=True, to_organizer=True):
        """The branded cancellation notice(s), from one place.

        Factored out of the public `/cancel` controller, which was the only
        caller for a year and therefore the only path that ever told anyone.
        A cancellation done from the backend went out silent — see the wizard
        for why that is the half being closed.

        Each send is guarded on its own: a mail server that refuses the
        client's copy must not also swallow the organiser's, and neither must
        take the cancellation down with it. The cancellation is already
        committed by the time we get here; a raise would roll it back and leave
        a booking that everyone believes is cancelled.
        """
        for booking in self:
            if to_booker:
                try:
                    template = self.env.ref(
                        "bf_appointment.mail_template_appointment_cancellation",
                    ).sudo()
                    booking._send_appointment_email(
                        template, attach_ics=True, recipient="booker",
                    )
                except Exception as error:
                    _logger.error(
                        "Failed to send cancellation email for booking %d: %s",
                        booking.id, error,
                    )
                # Les invités confirmés tiennent la rencontre dans leur agenda
                # aussi : sans avis, elle y resterait. Ils suivent la case de la
                # personne qui réserve, puisque c'est elle qui les a conviés.
                try:
                    booking.sudo().guest_ids.filtered(
                        lambda g: g.state == "confirmed"
                    )._bf_send_cancellation()
                except Exception as error:  # noqa: BLE001 - voir la docstring
                    _logger.error(
                        "Failed to send guest cancellation for booking %d: %s",
                        booking.id, error,
                    )
            if not to_organizer:
                continue
            try:
                organizer_partner = booking.user_id.partner_id
                booker_emails = booking.partner_ids.mapped("email")
                if (
                    organizer_partner
                    and organizer_partner.email
                    and organizer_partner.email not in booker_emails
                ):
                    org_template = self.env.ref(
                        "bf_appointment.mail_template_organizer_cancellation",
                    ).sudo()
                    booking._send_appointment_email(
                        org_template, attach_ics=True, recipient="organizer",
                    )
            except Exception as error:
                _logger.error(
                    "Failed to notify organizer of cancellation for booking %d: %s",
                    booking.id, error,
                )

    def action_bf_cancel(self):
        """Open the cancellation dialog on these bookings."""
        return {
            "type": "ir.actions.act_window",
            "name": _("Cancel the appointment"),
            "res_model": "bf.appointment.cancel",
            "view_mode": "form",
            # 🔴 `views` et pas seulement `view_mode`. Le client web
            # préprocesse toute action par `action.views.map(...)` :
            # un dictionnaire bâti à la main qui n'a que `view_mode`
            # fait « Cannot read properties of undefined (reading
            # 'map') » et rend la boîte « Oups ! » à la place. Aucun
            # test Python ne peut le voir — l'action est bien formée
            # côté serveur, elle meurt à l'ouverture.
            "views": [(False, "form")],
            "target": "new",
            "context": {"default_booking_ids": [(6, 0, self.ids)]},
        }

    def _send_appointment_email(self, template, attach_ics=True, recipient=None):
        """Send an appointment email with optional ICS attachment.

        Respects the partner's language AND timezone for both the email
        template rendering and the ICS attachment content. This keeps a
        Montréal booker reading « 14:00 » while the same booking shows
        « 06:00 » to an organizer in Auckland, without storing two copies of
        start_*_local.

        ``recipient`` dit QUI lit : ``"organizer"`` ou ``"booker"``.

        ⚠️ À défaut, on retombe sur une inspection de l'expression
        ``email_to`` du gabarit — la présence de la chaîne « user_id ». Ça a
        marché jusqu'ici parce que les gabarits destinés à l'organisateur sont
        les seuls à nommer ``object.user_id``, mais c'est une heuristique, pas
        une règle : un gabarit qui mentionnerait ``object.user_id`` pour toute
        autre raison ferait basculer en silence le courriel d'un CLIENT dans le
        fuseau et la langue de l'organisateur, c'est-à-dire la famille de
        défauts que tout ce module passe son temps à corriger. Les appels du
        module sont donc explicites; le repli ne sert plus qu'aux appelants
        externes.

        Pass ``attach_ics=False`` for follow-up templates (suivi immédiat /
        1h / 2h après) where the booking has already happened, re-sending
        an ICS REQUEST for a past event would just clutter the recipient's
        calendar client.
        """
        self.ensure_one()
        # Guarantee access_token: portal links in templates render empty when
        # access_token is False, producing 404s like /appointment/b/22/. The
        # public flow calls _portal_ensure_token() at create time, but cron
        # paths and admin-confirmed bookings can still reach this method
        # without a token.
        if not self.access_token:
            self._portal_ensure_token()
        partner_lang, recipient_tz = self._bf_render_locale(template, recipient)
        booking_ctx = self.with_context(
            lang=partner_lang,
            tz=recipient_tz or False,
        )
        attachment = booking_ctx._get_ics_attachment() if attach_ics else False
        # Create the mail.mail without sending, attach the ICS explicitly,
        # then send. Going through email_values={'attachment_ids': ...} on
        # send_mail() lost attachments in production (confirmation arrived
        # without ICS in QA on 2026-04-25); writing to the record directly is
        # the only path Odoo 18 honors reliably.
        # Push lang+tz onto the template's context too, so the body_html
        # render (which lazily browses the record from the template's env)
        # picks up the same recipient-aware tz/lang as the ICS above.
        mail_id = template.with_context(
            lang=partner_lang,
            tz=recipient_tz or False,
        ).send_mail(self.id, force_send=False)
        mail = self.env["mail.mail"].browse(mail_id)
        if attachment:
            mail.write({"attachment_ids": [(4, attachment.id)]})
        mail.send()
        # La pièce .ics a fini son travail : elle est dans le message REMIS.
        # La garder attachée à la réservation en accumulait une par courriel
        # envoyé — confirmation, rappels, copie à l'organisateur — soit des
        # copies quasi identiques d'un fichier que personne ne rouvre depuis
        # Odoo (aucun gabarit ni aucune page ne la référence). On ne la retire
        # QUE sur un envoi réussi : un message resté en file a encore besoin
        # d'elle.
        if attachment and mail.exists() and mail.state == "sent":
            attachment.unlink()
        elif attachment and not mail.exists():
            # `auto_delete` a supprimé le mail après remise : c'est aussi un
            # succès, et la pièce n'a plus de porteur.
            attachment.unlink()

    def _bf_render_locale(self, template, recipient=None):
        """(langue, fuseau) dans lesquels rendre un courriel de rendez-vous.

        Extrait de `_send_appointment_email` pour être éprouvable seul : la
        propriété qui compte — une consigne explicite l'emporte sur
        l'heuristique — se vérifiait sinon en fouillant le corps d'un
        `mail.mail` déjà remis et parfois déjà effacé par `auto_delete`.

        ``recipient`` vaut ``"organizer"``, ``"booker"``, ou rien.

        ⚠️ À défaut, on inspecte l'expression ``email_to`` du gabarit et on
        cherche la chaîne « user_id ». Ça marche parce que les gabarits
        destinés à l'organisateur sont les seuls à nommer ``object.user_id``,
        mais c'est une heuristique : un gabarit qui le mentionnerait pour
        toute autre raison ferait basculer en silence le courriel d'un CLIENT
        dans le fuseau et la langue de l'organisateur — la famille de défauts
        que tout ce module passe son temps à corriger.
        """
        self.ensure_one()
        if recipient not in ("organizer", "booker"):
            recipient = (
                "organizer" if "user_id" in (template.email_to or "")
                else "booker"
            )
        if recipient == "organizer":
            tz = self.user_id.tz if self.user_id else False
            lang = self.user_id.lang if self.user_id else False
        else:
            # Booker-bound: render in the booker display tz. Never inherit the
            # organizer's (Auckland) tz, and never leave it empty — an empty tz
            # would let _compute_start_local_strings / the ICS fall through to
            # the organizer's tz again.
            tz = self._get_booker_display_tz()
            lang = self.partner_id.lang if self.partner_id else False
        return (lang or self.env.lang or "fr_CA"), tz

    # ---- SMS ----

    def _appointment_sms_phone(self):
        """The booker's number for SMS, normalized to 10 NANP digits, or None.

        The public form leaves the phone optional and stores whatever was
        typed on ``partner.phone`` — which may well be a landline, something
        no API can tell us. So this is best-effort by design: a None here, or
        a number that turns out not to receive texts, must never cost the
        booker their reminder. The caller falls back to e-mail either way.
        """
        self.ensure_one()
        partner = self.partner_id
        if not partner:
            return None
        for candidate in (partner.mobile, partner.phone):
            if not candidate:
                continue
            number = sms_api and sms_api.normalize_na(candidate)
            if number:
                return number
        return None

    def _render_appointment_sms(self, schedule):
        """Render ``schedule.sms_body`` for this booking, or None if unusable.

        Returns None (rather than a truncated message) when the rendered text
        breaks the GSM-7 budget: ``bf_securetransfer.sms.send()`` would cut it
        at 160 septets and VoIP.ms would likely refuse the result, so falling
        back to the e-mail template is both safer and more honest.
        """
        self.ensure_one()
        booker_tz = self._get_booker_display_tz()
        lang = (self.partner_id.lang if self.partner_id else False) \
            or self.env.lang or "fr_CA"
        rendered = self.env["mail.render.mixin"].with_context(
            lang=lang, tz=booker_tz or False,
        )._render_template(
            schedule.sms_body,
            "resource.booking",
            [self.id],
            engine="inline_template",
        )[self.id]
        rendered = (rendered or "").strip()
        if not rendered:
            return None
        error = _sms_text.check(rendered, self.env)
        if error:
            _logger.warning(
                "bf_appointment: SMS non envoyable pour la réservation %d "
                "(planification %d) — %s",
                self.id, schedule.id, error,
            )
            return None
        return rendered

    def _send_appointment_sms(self, schedule):
        """Try to deliver ``schedule``'s SMS to the booker. True when sent.

        Never raises: a False simply routes the caller to the e-mail template.
        """
        self.ensure_one()
        if sms_api is None or not sms_api.configured(self.env):
            return False
        phone = self._appointment_sms_phone()
        if not phone:
            return False
        body = self._render_appointment_sms(schedule)
        if not body:
            return False
        return sms_api.send(self.env, phone, body)

    # ---- Cron ----

    @api.model
    def _cron_send_appointment_reminders(self):
        """Backward compat alias for old cron."""
        return self._cron_send_appointment_emails()

    # Postgres advisory-lock key used to serialize cron execution.
    # Picked arbitrarily; only this cron uses it.
    _CRON_ADVISORY_LOCK_KEY = 0x4250414F4C434C4B  # "BPAOLCLK"

    # Tolérance de rattrapage d'un rappel « avant », en heures. Le cron passe
    # aux quarts d'heure, donc une heure absorbe largement un tick manqué sans
    # laisser partir un rappel devenu faux.
    _CRON_REMINDER_GRACE_HOURS = 1.0

    @api.model
    def _cron_reminder_grace_hours(self):
        """Tolérance de rattrapage, réglable par `ir.config_parameter`.

        ⚠️ Le réglage ABSENT — le cas de tous les locataires au déploiement —
        rend `False`, et `float(False)` vaut `0.0` sans lever : sans le premier
        test ci-dessous, la tolérance retombait silencieusement à zéro partout
        et PLUS AUCUN rappel ne partait. Ne pas confondre « non réglé » (défaut)
        et « réglé à zéro » (aucun rattrapage, choix légitime).
        """
        brut = self.env["ir.config_parameter"].sudo().get_param(
            "bf_appointment.reminder_grace_hours"
        )
        if brut in (None, False, ""):
            return self._CRON_REMINDER_GRACE_HOURS
        try:
            valeur = float(brut)
        except (TypeError, ValueError):
            return self._CRON_REMINDER_GRACE_HOURS
        return valeur if valeur >= 0 else self._CRON_REMINDER_GRACE_HOURS

    @api.model
    def _cron_send_appointment_emails(self):
        """Send scheduled appointment emails (reminders + follow-ups).

        Acquires a transaction-scoped Postgres advisory lock so two parallel
        runs (multi-worker cron, or scheduled tick + manual "Run Manually"
        click) cannot both pass the sent_schedule_ids check and double-send.
        Without this guard, QA on 2026-04-25 received the 24h reminder twice
        (38s apart) because the manual trigger raced the scheduled tick.
        """
        self.env.cr.execute(
            "SELECT pg_try_advisory_xact_lock(%s)",
            (self._CRON_ADVISORY_LOCK_KEY,),
        )
        if not self.env.cr.fetchone()[0]:
            _logger.info(
                "bf_appointment cron already running on another worker, skipping"
            )
            return
        now = fields.Datetime.now()
        # VoIP.ms stops accepting after roughly 27 messages and does not drain
        # until midnight — it is a daily quota, not a rate, so pacing inside
        # the run would buy nothing and would stall every other cron on the
        # tenant (max_cron_threads = 1). A per-run ceiling keeps a backlog from
        # burning the day's quota in one tick instead; the overflow leaves by
        # e-mail. Raise it once the limit is lifted with VoIP.ms (ticket + A2P
        # registration).
        sms_budget = int(self.env["ir.config_parameter"].sudo().get_param(
            "bf_appointment.sms_max_per_run", "25"
        ) or 0)
        # ⚠️ La recherche est BORNÉE, et pas seulement pour la charge.
        #
        # Le déclencheur « avant » porte son propre plafond (`now <
        # booking.start`). Le déclencheur « après », lui, n'en a aucun :
        # `now >= send_at` est vrai pour toujours. Une planification « après »
        # activée aujourd'hui sur un type — ou un vieux type repassé en public,
        # ce qui appelle `_create_default_email_schedules` — ne figure dans le
        # `sent_schedule_ids` d'AUCUNE réservation : au tick suivant, le suivi
        # serait parti d'un coup à toutes les réservations passées de ce type,
        # des années comprises. Sans cette borne, rien dans le code ne s'y
        # oppose.
        #
        # L'horizon est DÉDUIT des planifications, pas choisi au doigt mouillé :
        # une valeur en dur ferait taire en silence un suivi légitimement réglé
        # au-delà. On garde tout ce qui peut encore être dû, plus une marge qui
        # absorbe une instance arrêtée une fin de semaine.
        horizon_heures = max([
            planification["hours"]
            for planification in self.env["appointment.email.schedule"].sudo()
            .search_read([("active", "=", True), ("trigger", "=", "after")],
                         ["hours"])
        ] or [0.0])
        marge_jours = float(self.env["ir.config_parameter"].sudo().get_param(
            "bf_appointment.cron_lookback_grace_days", "2") or 2)
        plancher = now - timedelta(hours=horizon_heures) - timedelta(days=marge_jours)
        bookings = self.search([
            ("state", "in", ("confirmed", "scheduled")),
            ("start", "!=", False),
            ("start", ">", plancher),
            ("type_id.email_schedule_ids", "!=", False),
        ])
        for booking in bookings:
            # ⚠️ Chaque réservation a son propre point de reprise, et ce n'est
            # pas du confort : sans cette isolation, UNE réservation fautive
            # emporte la run entière, donc les rappels de tout le locataire.
            #
            # Vécu en production du 2026-08-30 au 2026-08-31. L'écriture de
            # `sent_schedule_ids` sur une réservation faisait lever
            # `_check_scheduling` de l'ancien cœur (son refus anglais, qui
            # disait qu'aucune ressource n'était choisie) : une automatisation du
            # locataire filtrant sur `state` force un recalcul de `state` au
            # milieu de cette écriture, et la contrainte s'exécute alors sur un
            # enregistrement à moitié écrit. L'exception remontait hors de la
            # boucle — aucun rappel n'est parti pendant 24 h, pour AUCUNE
            # réservation, et le blocage ne s'est dénoué que quand l'heure de la
            # rencontre fautive est passée.
            #
            # Le verrou consultatif est pris AVANT le point de reprise : un
            # retour en arrière ne le relâche pas.
            try:
                with self.env.cr.savepoint():
                    sms_budget = booking._cron_send_for_booking(now, sms_budget)
            except Exception:
                # Le cache de l'ORM peut porter des valeurs que le retour en
                # arrière vient d'annuler.
                self.env.invalidate_all()
                _logger.exception(
                    "bf_appointment: la réservation %d a échoué, la run "
                    "continue avec les suivantes.",
                    booking.id,
                )

    def _cron_send_for_booking(self, now, sms_budget):
        """Traite une seule réservation. Rend le budget SMS restant.

        Extrait de `_cron_send_appointment_emails` pour que la boucle appelante
        puisse borner les dégâts d'une réservation fautive à cette réservation.
        """
        self.ensure_one()
        booking = self
        for schedule in booking.type_id.email_schedule_ids.filtered("active"):
            booking.invalidate_recordset(["sent_schedule_ids"])
            if schedule in booking.sent_schedule_ids:
                continue
            # Sauté SANS réclamer la planification : la réponse peut encore
            # changer. Si personne ne confirme, le prochain tick de la fenêtre
            # enverra l'avis; si quelqu'un confirme, la fenêtre se referme
            # d'elle-même et rien ne part. Réclamer ici aurait éteint l'avis
            # pour toujours au premier tick, confirmation ou non.
            if (
                schedule.bf_only_if_unconfirmed
                and booking.bf_attendance_state == "confirmed"
            ):
                continue
            should_send = False
            if schedule.trigger == "before":
                send_at = booking.start - timedelta(hours=schedule.hours)
                # ⚠️ La fenêtre est BORNÉE des deux côtés. Avec le seul
                # `now >= send_at`, deux situations produisent un avis qui
                # ment :
                #  1. réserver à moins de X heures de l'échéance fait
                #     partir le rappel « X heures avant » dans la minute
                #     qui suit la réservation — relevé le 2026-08-26,
                #     une cliente a reçu « rappel : demain » 90 secondes
                #     après avoir réservé pour le lendemain ;
                #  2. une reprise après interruption du cron rejoue un
                #     rappel « 24 h avant » à deux heures de la rencontre.
                # La tolérance ne dépasse jamais le préavis lui-même,
                # sinon elle n'en serait plus une : un rappel « 30 min
                # avant » garde 30 minutes de rattrapage, pas une heure.
                tolerance = min(
                    timedelta(hours=self._cron_reminder_grace_hours()),
                    timedelta(hours=schedule.hours),
                )
                should_send = (
                    send_at <= now < booking.start
                    and now <= send_at + tolerance
                )
            elif schedule.trigger == "after":
                stop = booking.start + timedelta(
                    minutes=round((booking.duration or 1.0) * 60)
                )
                send_at = stop + timedelta(hours=schedule.hours)
                should_send = now >= send_at
            if not should_send:
                continue
            # Claim the schedule BEFORE sending so a transient send
            # failure does not retry forever, and so any concurrent path
            # that bypasses the advisory lock still sees the claim.
            booking.sent_schedule_ids = [(4, schedule.id)]
            # Skip ICS on "after" follow-ups, the meeting already
            # happened, so re-sending the calendar invite is noise.
            attach_ics = schedule.trigger != "after"
            sms_sent = False
            if schedule.channel in ("sms", "both") and sms_budget > 0:
                try:
                    sms_sent = booking._send_appointment_sms(schedule)
                except Exception as e:  # never let SMS sink the run
                    _logger.error(
                        "bf_appointment: SMS en erreur pour la "
                        "réservation %d (planification %d): %s",
                        booking.id, schedule.id, e,
                    )
                    sms_sent = False
                if sms_sent:
                    sms_budget -= 1
                elif booking._appointment_sms_phone():
                    # A booker with a number on file whose send still
                    # failed means the refusal came from VoIP.ms, not
                    # from our data — most likely the ~27/day quota,
                    # which does not drain until midnight. Retrying the
                    # rest of the batch would only hammer the account
                    # (suspension risk), so stand down for this run and
                    # let e-mail carry the remainder. The next tick
                    # tries again from scratch.
                    sms_budget = 0
                    _logger.warning(
                        "bf_appointment: SMS refusé pour la réservation "
                        "%d — bascule du reste de l'exécution sur le "
                        "courriel.", booking.id,
                    )
            # E-mail goes out unless the SMS alone was asked for and it
            # actually left: it is the fallback for every failure path
            # (no number, refused message, quota), so a reminder is never
            # silently dropped.
            if not (schedule.channel == "sms" and sms_sent):
                try:
                    # Pas de `recipient=` explicite ici, et c'est voulu :
                    # le gabarit d'une planification est choisi par un
                    # administrateur, donc lui seul sait à qui il écrit.
                    # C'est le cas où l'inspection d'`email_to` reste le
                    # seul signal disponible.
                    booking._send_appointment_email(
                        schedule.template_id, attach_ics=attach_ics
                    )
                except Exception as e:
                    _logger.error(
                        "Failed to send scheduled email for booking %d "
                        "(schedule %d): %s",
                        booking.id,
                        schedule.id,
                        e,
                    )
        return sms_budget

    # ------------------------------------------------------------------
    # Lot d'ouverture (2.40.0) — résolution de la provenance
    # ------------------------------------------------------------------

    def _bf_source_record(self):
        """Résout `bf_source_ref` en enregistrement, ou rend un recordset vide.

        Tolère tout : référence vide, modèle désinstallé, identifiant supprimé.
        Un satellite retiré ne doit jamais faire planter la fiche d'une
        réservation qu'il a créée de son vivant.
        """
        self.ensure_one()
        ref = (self.bf_source_ref or "").strip()
        if "," not in ref:
            return self.env["resource.booking"].browse()
        model_name, _, res_id = ref.partition(",")
        model_name = model_name.strip()
        if model_name not in self.env:
            return self.env["resource.booking"].browse()
        try:
            record = self.env[model_name].browse(int(res_id))
        except (TypeError, ValueError):
            return self.env["resource.booking"].browse()
        return record if record.exists() else self.env[model_name].browse()

    def action_bf_source(self):
        """Ouvre l'enregistrement d'origine. `res_model` est une CHAÎNE.

        Nom PUBLIC volontairement : Odoo 18 refuse qu'un bouton de vue appelle
        une méthode préfixée d'un souligné. Le résolveur `_bf_source_record`,
        lui, n'est appelé que depuis du code et reste privé.

        C'est ce qui permet au bouton « Voir l'origine » d'exister dans le
        parent sans qu'il connaisse le modèle visé : la chaîne n'est résolue
        qu'au clic, donc aucune dépendance au chargement du registre.
        """
        self.ensure_one()
        record = self._bf_source_record()
        if not record:
            return False
        return {
            "type": "ir.actions.act_window",
            "res_model": record._name,
            "res_id": record.id,
            "view_mode": "form",
            "target": "current",
        }

    # ------------------------------------------------------------------
    # Lien unique (2.42.0)
    # ------------------------------------------------------------------

    @api.depends("bf_source", "link_expires_at", "link_single_use",
                 "link_used_at", "state")
    def _compute_link_state(self):
        maintenant = fields.Datetime.now()
        for booking in self:
            if booking.bf_source != "onetime":
                booking.link_state = "none"
            elif booking.link_expires_at and booking.link_expires_at <= maintenant:
                booking.link_state = "expired"
            elif booking.link_single_use and booking.link_used_at:
                booking.link_state = "used"
            else:
                booking.link_state = "active"

    @api.depends("access_token")
    def _compute_one_time_url(self):
        base = self.env["ir.config_parameter"].sudo().get_param("web.base.url", "")
        for booking in self:
            if booking.access_token and booking.id:
                booking.one_time_url = "%s/appointment/b/%d/%s/schedule" % (
                    base, booking.id, booking.access_token)
            else:
                booking.one_time_url = ""

    def _link_is_usable(self):
        """Le lien ouvre-t-il encore le choix d'un créneau ?

        Rendu au contrôleur, qui doit DIRE pourquoi il refuse plutôt que de
        rediriger en silence. Un lien mort qui renvoie sur la page d'accueil
        laisse la personne convaincue d'avoir mal cliqué, et elle réessaie.
        """
        self.ensure_one()
        return self.link_state in ("none", "active")

    def _mark_link_used(self):
        for booking in self:
            if booking.bf_source == "onetime" and not booking.link_used_at:
                booking.sudo().link_used_at = fields.Datetime.now()
        return True

    # L'état du lien est un CALCUL (il dépend de l'heure qu'il est), donc aucun
    # domaine ne peut le viser : `[('link_state', '=', 'expired')]` lève
    # « Non-stored field link_state cannot be searched ». Sans ces deux
    # méthodes, le menu des liens personnalisés n'aurait aucun filtre.
    #
    # Le module connaît déjà la parade pour `bf_consent_state`, qui parcourt les
    # fiches en Python parce que son état croise le type, le contact et des
    # consentements. Ici c'est beaucoup moins cher : les quatre états
    # s'expriment ENTIÈREMENT sur des champs stockés et indexés, donc le
    # chercheur rend un vrai domaine et ne lit aucune fiche.
    ETATS_DU_LIEN = ("none", "active", "used", "expired")

    @api.model
    def _bf_domaine_link_state(self, etat, maintenant=None):
        """Le domaine, en champs stockés, qui sélectionne un état de lien.

        Miroir de `_compute_link_state`, PRÉSÉANCE COMPRISE : un lien à usage
        unique déjà servi ET expiré est « expiré », jamais « utilisé ». Les
        quatre états partitionnent la table — toute réservation en porte un et
        un seul — ce dont `_search_link_state` se sert pour nier.
        """
        # ⚠️ Un instant par appel ferait mentir la partition : dans un OU
        # multi-états, deux branches calculées de part et d'autre d'une
        # frontière de seconde peuvent laisser un lien dans AUCUNE. Le
        # chercheur passe donc le sien, et ne le lit qu'une fois.
        maintenant = maintenant or fields.Datetime.now()
        onetime = [("bf_source", "=", "onetime")]
        encore_valide = ["|", ("link_expires_at", "=", False),
                         ("link_expires_at", ">", maintenant)]
        if etat == "none":
            return [("bf_source", "!=", "onetime")]
        if etat == "expired":
            return onetime + [("link_expires_at", "!=", False),
                              ("link_expires_at", "<=", maintenant)]
        if etat == "used":
            return onetime + encore_valide + [("link_single_use", "=", True),
                                              ("link_used_at", "!=", False)]
        if etat == "active":
            # Ni expiré, ni consommé. La négation de « usage unique ET déjà
            # servi » s'écrit en clair plutôt qu'avec un « ! » devant un ET
            # implicite, qui est le genre de domaine qu'on relit de travers.
            return onetime + encore_valide + [
                "|", ("link_single_use", "=", False),
                ("link_used_at", "=", False)]
        raise ValueError("état de lien inconnu : %s" % (etat,))

    def _search_link_state(self, operator, value):
        """Rend « État du lien » filtrable, sans parcours Python.

        ⚠️ Les états étant exhaustifs et exclusifs, la négation se traite par
        COMPLÉMENT (`!= 'active'` devient « none, used ou expired ») plutôt
        qu'en niant les domaines : nier à la main un domaine qui porte un « | »
        se rate une fois sur deux.
        """
        if operator not in ("=", "!=", "in", "not in"):
            raise UserError(_(
                "\"Link status\" is filtered by equality or by membership "
                "(is, is not, is in), not by \"%s\". It is a status "
                "computed at the current time, not a text.", operator))
        cibles = set(value if isinstance(value, (list, tuple)) else [value])
        connues = cibles & set(self.ETATS_DU_LIEN)
        inconnues = {c for c in cibles - connues if c not in (False, None, "")}
        if inconnues:
            raise NotImplementedError(
                "État de lien inconnu au filtre : %s"
                % (sorted(str(c) for c in inconnues),))
        # Un « sans valeur » (`= False`) ne désigne aucune réservation : chacune
        # porte un des quatre états. Son contraire les désigne toutes.
        if operator in ("!=", "not in"):
            connues = set(self.ETATS_DU_LIEN) - connues
        if not connues:
            return list(expression.FALSE_DOMAIN)
        if connues == set(self.ETATS_DU_LIEN):
            return list(expression.TRUE_DOMAIN)
        maintenant = fields.Datetime.now()
        return expression.OR([
            self._bf_domaine_link_state(etat, maintenant=maintenant)
            for etat in sorted(connues)])

    @api.model
    def _bf_find_onetime_to_reuse(self, booking_type, partner):
        """La réservation en attente que ce visiteur devrait reprendre.

        Un lien personnel EST une réservation en attente : le titre écrit par
        l'organisateur dans l'assistant vit sur CET enregistrement, pas sur le
        type de rendez-vous. Quand la personne réserve par la page publique au
        lieu de suivre son lien, le contrôleur ouvrait une réservation neuve,
        titrée par le calcul par défaut « Type - Organisation x Marque » : le
        sujet écrit à la main disparaissait, et le lien restait ouvert à côté,
        prêt à produire une SECONDE rencontre.

        Vécu sur une réservation réelle. La relance portait
        deux liens de réservation : le bouton personnel dans le corps, et celui
        de la signature juste en dessous. C'est celui de la signature qui a été
        cliqué, et l'agenda a affiché le titre générique au lieu du sujet de la
        rencontre. Ce n'est pas une maladresse de rédaction à corriger une
        fois : la signature accompagne TOUS les courriels partis d'Odoo, donc
        tout lien personnel part avec un concurrent dans le même message.

        Le plus récent d'abord : quand l'organisateur a fabriqué plusieurs
        liens pour la même personne, c'est le dernier qu'il vient d'envoyer.

        ⚠️ La correspondance se fait sur le courriel saisi au formulaire, sans
        le jeton. Quelqu'un qui connaît l'adresse d'une autre personne peut
        donc lui reprendre son lien et voir le titre de la rencontre. Le prix
        est accepté : le formulaire public accepte déjà n'importe quelle
        adresse, et une réservation orpheline qui traîne coûte plus cher, elle
        finit en rencontre fantôme dans l'agenda.
        """
        if not booking_type or not partner:
            return self.browse()
        candidats = self.sudo().search(
            [
                ("type_id", "=", booking_type.id),
                ("bf_source", "=", "onetime"),
                ("state", "=", "pending"),
                ("partner_ids", "in", partner.ids),
                ("start", "=", False),
                ("meeting_id", "=", False),
            ],
            order="id desc",
        )
        for candidat in candidats:
            # `link_state` est calculé, donc pas interrogeable en base : le
            # tri des liens morts (expirés, déjà consommés) se fait ici.
            if candidat._link_is_usable():
                return candidat
        return self.browse()

    def action_copy_one_time_url(self):
        """Ouvre la fenêtre de copie du lien."""
        self.ensure_one()
        return self._bf_action_show_link()

    def _bf_action_show_link(self):
        """Fenêtre minimale : le lien, avec le bouton copier natif d'Odoo.

        Une notification affichait bien l'adresse, mais il fallait la
        sélectionner à la souris — sur une URL de 90 caractères, c'est raté une
        fois sur deux. Le widget `CopyClipboardURL` d'Odoo fait le travail, et
        la copie part d'un clic de l'usager, ce que les navigateurs exigent.
        """
        self.ensure_one()
        # `url` et `expires_display` se déduisent de `booking_id` : ils ne sont
        # plus recopiés dans la table de l'assistant (le lien vaut jeton).
        assistant = self.env["bf.appointment.onetime.wizard"].create({
            "type_id": self.type_id.id,
            "partner_id": self.partner_id.id or False,
            "state": "done",
            "booking_id": self.id,
        })
        return {
            "type": "ir.actions.act_window",
            "name": _("Booking link"),
            "res_model": "bf.appointment.onetime.wizard",
            "res_id": assistant.id,
            "view_mode": "form",
            "target": "new",
        }

    # ------------------------------------------------------------------
    # Invités additionnels (2.45.0)
    # ------------------------------------------------------------------

    @api.depends("guest_ids.state")
    def _compute_guest_state(self):
        for booking in self:
            etats = set(booking.guest_ids.mapped("state"))
            if not etats:
                booking.guest_state = "none"
            elif "pending" in etats:
                booking.guest_state = "pending"
            elif "confirmed" in etats:
                booking.guest_state = "confirmed"
            else:
                booking.guest_state = "declined"

    def _bf_pending_guests(self):
        self.ensure_one()
        return self.guest_ids.filtered(lambda g: g.state == "pending")

    @api.private
    def bf_guest_key(self):
        """Clé de confirmation des invités (2.65.0).

        🔴 Le jeton de la réservation ne prouve rien : le formulaire public
        retrouve la fiche par l'adresse TAPÉE et remet aussitôt le jeton au
        navigateur. S'il suffisait à confirmer les invités, n'importe qui
        taperait l'adresse d'un tiers, mettrait la sienne (ou n'importe
        laquelle) en invitée et ferait partir les invitations sans posséder
        aucune adresse : le formulaire servirait de relais d'envoi.

        Cette clé ne part que dans la demande de confirmation, adressée au
        demandeur (`mail_template_guest_confirmation_request`). Elle est
        dérivée du secret de la base (`database.secret`) et de la réservation :
        rien n'est stocké, donc rien ne se lit par RPC, export ou fil, et elle
        existe dès qu'une réservation existe, quel que soit le chemin qui crée
        ses invités. Distincte par réservation : celle d'une réservation n'en
        ouvre aucune autre.

        Sans underscore : le gabarit l'appelle. `api.private` la retire du RPC.
        """
        self.ensure_one()
        return hmac_base(self.env(su=True), "bf_appointment.guest_confirmation", self.id)

    def _bf_guests_for_key(self, cle):
        """Invités en attente que cette requête peut confirmer ou écarter.

        Rend (invités, la clé est-elle bonne). Comparaison en temps constant,
        sur des octets : `hmac.compare_digest` refuse deux `str` non ASCII.

        Sans la clé, seuls les invités marqués par la migration 18.0.2.65.0
        (`bf_confirm_by_token`) : leur demande était partie avant la pose, avec
        un lien sans clé. Population finie, que personne ne peut agrandir (un
        invité créé ensuite n'est jamais marqué), et seulement tant que la
        rencontre n'est pas passée.
        """
        self.ensure_one()
        en_attente = self._bf_pending_guests()
        attendue = self.bf_guest_key().encode("ascii")
        if cle and hmac.compare_digest(attendue, str(cle).encode("utf-8")):
            return en_attente, True
        if self.stop and self.stop > fields.Datetime.now():
            return en_attente.filtered("bf_confirm_by_token"), False
        return en_attente.browse(), False

    # --- Fil de la réservation au portail (2.65.0) ----------------------------

    @api.model
    def _get_thread_with_access(self, thread_id, mode="read", **kwargs):
        """🔴 Le jeton (ni la signature `hash`/`pid`) n'ouvre plus le fil.

        Le portail d'Odoo ouvre le fil d'un enregistrement à qui présente son
        `access_token` (ou la signature `hash`/`pid` des liens de notification) :
        `/portal/chatter_init`, `/mail/chatter_fetch`, `/mail/thread/data`,
        `/mail/message/post`, les réactions, l'envoi de pièces jointes et
        l'avatar des messages passent tous par ici. Pour une réservation, ce
        jeton est celui que le formulaire public remet au navigateur sur la
        seule adresse tapée : il livrait le nom et l'avatar du `partner_id`
        (la fiche du carnet, que le cœur désigne par `_mail_get_partner_fields`)
        et laissait publier sous son nom.

        Fermé ici, au modèle, plutôt que route par route : seul l'accès propre
        (droits et règles de la personne connectée) ouvre le fil. Le demandeur
        connecté et l'équipe gardent le leur. Les pages à jeton de ce module
        n'affichent pas de fil, et le portail du cœur ouvert par le jeton
        renvoie à elles (`controllers/portal.py`).
        """
        for cle in ("token", "hash", "pid"):
            kwargs.pop(cle, None)
        return super()._get_thread_with_access(thread_id, mode, **kwargs)

    def action_bf_confirm_guests(self):
        """Confirme les invités depuis le back-office (même effet que le lien)."""
        for booking in self:
            booking._bf_pending_guests()._bf_confirm()
        return True

    def action_bf_decline_guests(self):
        for booking in self:
            booking._bf_pending_guests()._bf_decline()
        return True

    # ------------------------------------------------------------------
    # Consentements (2.49.0)
    # ------------------------------------------------------------------

    # ⚠️ L'accroche des consentements à la confirmation vit dans
    # `action_confirm` (plus haut, avec le reste de la confirmation) et NON
    # ici. Elle y a d'abord été écrite en second `def action_confirm` dans ce
    # même corps de classe : Python garde le dernier, silencieusement, et la
    # méthode d'origine — génération de la salle visio, retrait des ressources
    # non retenues d'un K-of-N — a cessé d'exister sans qu'aucun test ni
    # aucun avertissement ne le dise. Une seule définition, désormais.

    def _bf_consent_subject(self):
        """La personne dont le consentement est en jeu.

        Le premier demandeur, comme partout ailleurs dans le module
        (`_bf_action_show_link` prend la même). Les invités additionnels ne
        sont PAS inclus : ils n'ont pas choisi le créneau, ils ne voient pas
        la page, et leur poser la question suppose un canal qui n'existe pas
        encore ici.
        """
        self.ensure_one()
        # 18.0.3.3.1 : `partner_id`, qui écarte les invités ; `partner_ids[:1]`
        # suivait l'ordre alphabétique et pouvait rendre un invité.
        return self.partner_id

    def _bf_required_consents(self):
        """Les consentements que ce type de rendez-vous exige, en une liste.

        Une liste et non un booléen : le jour où un type exigera autre chose
        que l'enregistrement, les quatre chemins de création suivent sans
        retouche.

        Volontairement PAS l'infolettre : c'est un opt-in offert sur le
        formulaire d'accueil, pas une exigence du type. Et pas le
        consentement de collecte non plus — voir `_bf_ensure_consents`.
        """
        self.ensure_one()
        asks = []
        if self.type_id.requires_recording_consent:
            asks.append({
                "code": "recording",
                "notice": self.type_id.recording_notice_id,
            })
        return asks

    def _bf_consent_status(self, code, notice):
        """État d'un consentement pour le demandeur : au dossier, demandé,
        refusé, ou manquant.

        « Au dossier » réutilise `res.partner._bf_active_consent`, donc
        exactement la même définition d'actif que le formulaire public : ni
        expiré, ni révoqué, et rattaché à l'avis courant.
        """
        self.ensure_one()
        partner = self._bf_consent_subject()
        if not partner:
            return "missing"
        notice_id = notice.id if notice else False
        if partner._bf_active_consent(code, notice_id):
            return "granted"
        Consent = self.env["privacy.consent"].sudo()
        base = [
            ("subject_partner_id", "=", partner.id),
            ("purpose_id.code", "=", code),
            ("active", "=", True),
        ]
        if notice_id:
            base.append(("notice_id", "=", notice_id))
        if Consent.search_count(base + [("status", "in", ("draft", "pending"))]):
            return "requested"
        if Consent.search_count(base + [("status", "=", "refused")]):
            return "refused"
        return "missing"

    def _bf_missing_consents(self):
        """Ce qui reste à obtenir : ni au dossier, ni déjà demandé, ni refusé.

        Un refus est une réponse. Le redemander à chaque réservation est
        exactement le harcèlement que le consentement est censé empêcher.
        """
        self.ensure_one()
        return [
            ask for ask in self._bf_required_consents()
            if self._bf_consent_status(ask["code"], ask["notice"]) == "missing"
        ]

    @api.depends("type_id.requires_recording_consent",
                 "type_id.recording_notice_id", "partner_ids")
    def _compute_bf_consent_state(self):
        """Le pire état parmi les consentements exigés.

        « Pire » au sens de ce qui appelle une action : manquant d'abord,
        puis refusé, puis demandé. Une rencontre à deux consentements dont un
        seul manque doit se lire « manquant ».
        """
        # ⚠️ Ces dépendances sont INCOMPLÈTES, et volontairement : le reste de
        # la vérité vit dans `privacy.consent`, qui ne pointe pas vers la
        # réservation. Aucune chaîne de `depends` ne peut voir un consentement
        # accordé ailleurs. Le calcul est donc juste à la LECTURE, et les deux
        # écrivains du module invalident explicitement après écriture — sans
        # quoi la valeur reste en cache dans la même transaction, et l'on
        # relit « manquant » sur un consentement qu'on vient de consigner.
        ordre = ("missing", "refused", "requested", "granted")
        for booking in self:
            asks = booking._bf_required_consents()
            if not asks:
                booking.bf_consent_state = "none"
                continue
            etats = {
                booking._bf_consent_status(ask["code"], ask["notice"])
                for ask in asks
            }
            booking.bf_consent_state = next(e for e in ordre if e in etats)

    def _search_bf_consent_state(self, operator, value):
        """Filtrable, au prix d'un calcul en Python.

        L'état n'est pas exprimable en domaine : il croise le type, le
        contact, et des consentements qui ne pointent pas vers la réservation.

        ⚠️ Le calcul est fait une fois par COUPLE (demandeur, type), pas une
        fois par réservation. `bf_consent_state` est une fonction pure de ces
        deux-là — `_bf_required_consents` ne lit que le type,
        `_bf_consent_status` que le contact et l'avis — donc deux réservations
        du même client sur le même type donnent forcément le même état.
        Réservation par réservation, c'était deux `search_count` chacune : un
        client fidèle avec vingt rendez-vous en payait vingt fois le prix pour
        vingt fois la même réponse.
        """
        if operator not in ("=", "!=", "in", "not in"):
            raise NotImplementedError(
                "Filtre non pris en charge sur bf_consent_state : %s" % operator
            )
        cibles = set(value if isinstance(value, (list, tuple)) else [value])
        negatif = operator in ("!=", "not in")
        # Seuls les types qui exigent quelque chose peuvent sortir de « none ».
        domaine = [] if "none" in cibles or negatif else [
            ("type_id.requires_recording_consent", "=", True)
        ]
        connus = {}
        ids = []
        for booking in self.sudo().search(domaine):
            # « informé » tient à la réservation, pas au couple.
            cle = (booking.partner_id.id, booking.type_id.id,
                   bool(booking.bf_recording_informed_at))
            if cle not in connus:
                connus[cle] = booking.bf_consent_state
            if (connus[cle] in cibles) != negatif:
                ids.append(booking.id)
        return [("id", "in", ids)]

    def action_bf_request_consents(self):
        """Envoyer la demande de consentement depuis le back-office.

        Doublon volontaire de ce que fait `action_confirm` : une réservation
        peut avoir été confirmée avant ce lot, ou la personne peut avoir changé
        d'adresse depuis. Le bouton n'apparaît que sur l'état « manquant », et
        la demande reste idempotente — un consentement déjà en attente ne
        repart pas.
        """
        for booking in self:
            # Le bouton est un geste humain, délibéré, sur une fiche ouverte :
            # il n'a pas à attendre l'interrupteur des envois automatiques.
            crees = booking.with_context(
                bf_force_consent_request=True)._bf_request_missing_consents()
            if not crees:
                raise UserError(_(
                    "Nothing to ask for \"%s\": either the consent is "
                    "already on file or pending, or the requester has no "
                    "email address, or the type has no notice template "
                    "attached.", booking.display_name))
        return True

    def _bf_consent_evidence_from_request(self):
        """Contexte de preuve tiré de la requête HTTP courante, ou vide.

        Rendu séparément pour que le modèle reste appelable hors requête (cron,
        shell, satellite) sans que la preuve devienne un mensonge : pas de
        requête, pas d'IP inventée.
        """
        try:
            from odoo.http import request
        except ImportError:  # pragma: no cover
            return {}
        if not request or not getattr(request, "httprequest", None):
            return {}
        env_meta = request.httprequest.environ
        return {
            # ⚠️ `remote_addr` et RIEN d'autre. `proxy_mode` est actif dans ce
            # déploiement : werkzeug a déjà réécrit l'adresse depuis le nombre
            # de sauts de confiance configuré. Lire soi-même
            # X-Forwarded-For / X-Real-IP rendrait la preuve FALSIFIABLE par
            # celui-là même qu'elle est censée engager — un en-tête est
            # attaquant-contrôlé dès que le point d'entrée est joignable
            # directement. Même règle que `_client_ip()` du contrôleur, dont
            # ceci est le pendant côté modèle.
            "ip_address": request.httprequest.remote_addr or "unknown",
            "user_agent": env_meta.get("HTTP_USER_AGENT", "")[:512],
            "accept_language": env_meta.get("HTTP_ACCEPT_LANGUAGE", "")[:128],
            "referer_url": env_meta.get("HTTP_REFERER", "")[:512],
            "request_method": request.httprequest.method,
            "session_id": (
                request.session.sid if hasattr(request, "session") else False
            ),
        }

    def _bf_record_consent(self, code, notice, granted, evidence=None,
                           collection_method="portal", source_note=""):
        """Écrit le `privacy.consent` et sa preuve. Écrivain UNIQUE.

        Le formulaire d'accueil, la page de choix de créneau et le back-office
        passent tous par ici. Trois copies de cette séquence divergeraient au
        premier ajustement, et une preuve qui diverge ne prouve plus rien.

        `context_ref` reste ancré sur le CONTACT : la sélection de
        `privacy.consent` n'accepte que projet ou contact. La réservation
        d'origine est tracée dans `notes`, sous un préfixe cherchable.
        """
        self.ensure_one()
        partner = self._bf_consent_subject()
        if not partner:
            return False
        Consent = self.env["privacy.consent"].sudo()
        Purpose = self.env["privacy.purpose"].sudo()
        purpose = Purpose.search([("code", "=", code)], limit=1)
        if not purpose:
            _logger.warning("privacy.purpose code=%s absent, consentement non écrit", code)
            return False
        version = self._bf_notice_version(notice)
        marqueur = "resource.booking=%d" % self.id
        maintenant = fields.Datetime.now()
        consent = Consent.create({
            "subject_partner_id": partner.id,
            "purpose_id": purpose.id,
            "notice_id": notice.id if notice else False,
            "notice_version_id": version.id if version else False,
            "status": "granted" if granted else "refused",
            "collection_method": collection_method,
            "context_ref": "res.partner,%d" % partner.id,
            "active": True,
            "granted_at": maintenant if granted else False,
            "refused_at": False if granted else maintenant,
            "notes": "Source: %s (type=%s)\n%s" % (
                marqueur, self.type_id.slug or self.type_id.id, source_note,
            ),
        })
        preuve = dict(evidence or {})
        preuve.update({
            "consent_id": consent.id,
            "evidence_type": "portal_log",
            "consent_action": "grant" if granted else "refuse",
            "timestamp_utc": maintenant,
            "consent_snapshot": (version.body if version else "")
            + "\n<!-- %s granted=%s -->" % (marqueur, granted),
            "note": preuve.pop("note", "") or "Collecté via %s (%s)" % (
                source_note or "réservation", marqueur,
            ),
        })
        self.env["privacy.consent.evidence"].sudo().create(preuve)
        self.invalidate_recordset(["bf_consent_state"])
        return consent

    def _bf_notice_version(self, notice):
        """Version courante d'un avis, ou rien.

        La plus récente EN VIGUEUR : une version datée dans le futur n'est pas
        encore le texte de l'avis. Même règle que
        `privacy.notice.current_version_id`.
        """
        if not notice:
            return False
        return self.env["privacy.notice.version"].sudo().search(
            [("notice_id", "=", notice.id),
             ("effective_date", "<=", fields.Date.context_today(self))],
            order="effective_date desc, version desc",
            limit=1,
        )

    def _bf_request_missing_consents(self):
        """Repli hors bande : demander par courriel ce qu'on n'a pas pu
        demander sur place.

        Sert les chemins qui n'ont AUCUNE page à afficher — sondage, saisie au
        back-office, satellite. Le mécanisme est celui de `privacy_consent`
        (consentement en attente + courriel avec lien public de réponse), pas
        une deuxième implémentation.

        ⚠️ Jamais bloquant. Un envoi qui échoue ne doit pas empêcher une
        réservation d'exister : la trace de ce qui manque vit dans
        `bf_consent_state`, pas dans la réussite de cet appel.
        """
        self.ensure_one()
        # ⚠️ Interrupteur, par défaut FERMÉ. Ce chemin écrit à un CLIENT sans
        # que personne ne relise le courriel, et il se déclenche sur une
        # simple confirmation. Un envoi sortant automatique se gouverne : le
        # paramètre système `bf_appointment.consent_auto_request` l'ouvre,
        # locataire par locataire, quand la personne responsable l'a décidé.
        # La collecte SUR PLACE et l'état `bf_consent_state`, eux, ne
        # dépendent pas de ce réglage — ils ne sortent rien.
        if not self.env.context.get("bf_force_consent_request"):
            actif = self.env["ir.config_parameter"].sudo().get_param(
                "bf_appointment.consent_auto_request", "")
            if str(actif).strip().lower() not in ("1", "true", "yes", "on"):
                return self.env["privacy.consent"]
        partner = self._bf_consent_subject()
        if not partner or not partner.email:
            return self.env["privacy.consent"]
        Consent = self.env["privacy.consent"].sudo()
        Purpose = self.env["privacy.purpose"].sudo()
        crees = Consent
        for ask in self._bf_missing_consents():
            notice = ask["notice"]
            if not notice:
                _logger.info(
                    "Réservation %s : consentement « %s » exigé par le type mais "
                    "aucun modèle d'avis n'y est rattaché, demande impossible.",
                    self.id, ask["code"],
                )
                continue
            purpose = Purpose.search([("code", "=", ask["code"])], limit=1)
            if not purpose:
                continue
            version = self._bf_notice_version(notice)
            consent = Consent.create({
                "subject_partner_id": partner.id,
                "purpose_id": purpose.id,
                "notice_id": notice.id,
                "notice_version_id": version.id if version else False,
                "status": "pending",
                "collection_method": "email",
                "context_ref": "res.partner,%d" % partner.id,
                "requested_at": fields.Datetime.now(),
                "notes": "Demande déclenchée par resource.booking=%d" % self.id,
            })
            crees |= consent
            try:
                consent._send_consent_request_email()
            except Exception:
                _logger.exception(
                    "Envoi de la demande de consentement « %s » (réservation %s)",
                    ask["code"], self.id,
                )
        if crees:
            self.invalidate_recordset(["bf_consent_state"])
        return crees

    def _bf_ensure_consents(self, collected=None, evidence=None,
                            source_note="", allow_request=True):
        """Point d'entrée UNIQUE. Les quatre chemins de création s'y branchent.

        `collected` : ce que la personne vient de répondre sur place, par code
        d'objet (`{"recording": True}`). Une valeur présente est une RÉPONSE,
        y compris `False` : une case vue et laissée décochée est un refus, pas
        une absence. C'est déjà la règle du formulaire d'accueil.

        Ce qui n'a pas été demandé sur place part en demande par courriel,
        sauf `allow_request=False` (le formulaire d'accueil, qui a déjà tout
        demandé, et les essais qui ne veulent pas d'envoi).

        ⚠️ Le consentement de COLLECTE (C1) n'est pas traité ici. Il porte sur
        les renseignements saisis dans le formulaire d'accueil; un lien
        personnel ne collecte rien de neuf, le contact et les invités ayant
        été saisis à la création du lien.
        """
        self.ensure_one()
        collected = collected or {}
        evidence = evidence if evidence is not None else self._bf_consent_evidence_from_request()
        for ask in self._bf_required_consents():
            code = ask["code"]
            if code not in collected:
                continue
            if self._bf_consent_status(code, ask["notice"]) == "granted":
                # Déjà au dossier : on n'en fabrique pas un doublon. Tous les
                # autres états cèdent devant une réponse donnée à l'instant —
                # une demande en attente à qui la personne vient de répondre
                # sur place doit être RÉPONDUE, pas ignorée.
                continue
            self._bf_record_consent(
                code, ask["notice"], bool(collected[code]),
                evidence=evidence, source_note=source_note,
            )
        if allow_request and not self.env.context.get("bf_no_consent_request"):
            try:
                self._bf_request_missing_consents()
            except Exception:
                _logger.exception(
                    "Demande de consentement hors bande (réservation %s)", self.id,
                )
        return True
