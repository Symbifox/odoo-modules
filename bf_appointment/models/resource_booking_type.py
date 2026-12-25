import logging
import re
import unicodedata
from datetime import timedelta

from odoo import _, api, fields, models
from odoo.exceptions import UserError, ValidationError

_logger = logging.getLogger(__name__)


class ResourceBookingType(models.Model):
    _inherit = "resource.booking.type"

    project_id = fields.Many2one(
        "project.project",
        string="Linked project",
        help="The Odoo project where the tasks coming from the Meeting "
             "Processor will be created.",
    )
    is_public = fields.Boolean(
        string="Public page reachable",
        default=False,
        help="Makes this type reachable through its public URL "
             "(/appointment/{slug}). Independent of visibility on the "
             "landing page — see \"List on the landing page\".",
    )
    listed_on_landing = fields.Boolean(
        string="List on the landing page",
        default=True,
        help="Shows this type in the list on the /appointment page. Turn "
             "it off for an \"unlisted\" type: reachable only through a "
             "direct link.",
    )
    slug = fields.Char(
        string="URL identifier (slug)",
        index=True,
        copy=False,
        help="The readable identifier used in the public URL of the "
             "appointment page.",
    )
    public_description = fields.Html(
        string="Public description",
        translate=True,
        sanitize=True,
        help="The description shown to visitors on the public appointment "
             "page.",
    )
    public_image = fields.Image(
        string="Public image",
        max_width=512,
        max_height=512,
    )
    sequence = fields.Integer(default=10)
    video_provider = fields.Selection(
        [
            ("none", "None"),
            ("jitsi", "Jitsi Meet"),
            ("nextcloud_talk", "Nextcloud Talk"),
        ],
        string="Video call provider",
        default="nextcloud_talk",
    )
    is_in_person = fields.Boolean(
        string="In-person appointment possible",
        default=False,
        help="States that this appointment type can take place in person.",
    )
    collect_company = fields.Boolean(
        string="Ask for the organization name",
        # Faux par défaut À DESSEIN. Les locataires qui collectaient déjà
        # l'organisation portent la colonne et gardent leurs valeurs : un
        # déploiement n'y touche pas. Un défaut à vrai ferait, lui,
        # apparaître un champ sur des formulaires publics en service.
        default=False,
        help="Shows an optional \"Organization\" field on the public form "
             "and keeps it on the requester's contact record (the "
             "organization name). Useful when the organizer has to know "
             "which organization the person represents, and not only "
             "their name.",
    )
    # 18.0.3.2.0 : quatre réglages du formulaire public, PAR TYPE. Chacun
    # est inerte à son défaut : un type qui n'y touche pas sert la même page qu'avant.
    company_required = fields.Boolean(
        string="Organization required",
        default=False,
        help="Makes the \"Organization\" field mandatory on the public "
             "form. No effect if the organization name is not asked for.",
    )
    company_before_name = fields.Boolean(
        string="Organization above the name",
        default=False,
        help="Places the \"Organization\" field above the full name, "
             "rather than after the form fields.",
    )
    form_title = fields.Char(
        string="Form title",
        translate=True,
        help="Title of the public form header. Empty: \"Your details\".",
    )
    guests_label = fields.Char(
        string="Guests field label",
        translate=True,
        help="Label of the guests field on the public form. Empty: "
             "\"Other guests (optional)\". Filled in, it replaces the "
             "whole label, \"(optional)\" included.",
    )
    reminder_hours = fields.Float(
        string="Reminder before the appointment (hours)",
        default=24.0,
        help="The number of hours before the appointment for sending a "
             "reminder email.",
    )
    # Pas de défaut : vide, la page publique prend la couleur principale de
    # l'organisation (Identité de marque). Le défaut « #714B67 » passait devant
    # elle, et chaque nouveau type sortait au mauve d'Odoo.
    color_hex = fields.Char(
        string="Accent colour",
        help="Colour (hex) of the accent on this type's public page. "
             "Empty: the organization's primary colour (Settings → "
             "General → Brand identity).",
    )
    duration_options = fields.Char(
        string="Durations offered (minutes)",
        help="A comma-separated list of selectable durations in minutes, "
             "e.g. \"15,30,45,60\". Leave empty to use the fixed duration.",
    )
    default_duration = fields.Float(
        string="Default duration (hours)",
        help="The duration pre-selected on the public page. It has to "
             "match one of the durations offered (in hours, e.g. 0.5 = 30 "
             "min).",
    )

    def get_duration_choices(self):
        """Return list of (hours_float, display_label) tuples for the template."""
        self.ensure_one()
        if not self.duration_options:
            return []
        choices = []
        for raw in self.duration_options.split(","):
            raw = raw.strip()
            if not raw:
                continue
            try:
                minutes = int(raw)
            except ValueError:
                continue
            hours = minutes / 60.0
            if minutes >= 60:
                h = minutes // 60
                m = minutes % 60
                label = f"{h}h{m:02d}" if m else f"{h}h"
            else:
                label = f"{minutes} min"
            choices.append((hours, label))
        return choices
    slot_capacity = fields.Integer(
        string="People per slot",
        default=1,
        help="The number of bookings accepted on the same slot. 1 (the "
             "default) gives the usual behaviour: a booked slot "
             "disappears. Above that, the slot stays on offer until the "
             "cap is reached, which is what an open house or a group "
             "welcome session needs.",
    )

    @api.constrains("slot_capacity")
    def _check_slot_capacity(self):
        for rec in self:
            if rec.slot_capacity < 1:
                raise ValidationError(
                    _("\"People per slot\" is at least 1.")
                )

    allow_guests = fields.Boolean(
        string="Allow inviting other people",
        default=False,
        help="Adds an \"Other guests\" field to the public form. Nothing "
             "is sent to those people until the requester has confirmed "
             "it through the link in the email received at their own "
             "address: the booking link alone is not enough.",
    )
    max_guests = fields.Integer(
        string="Maximum additional guests",
        default=5,
        help="The cap on what a requester can enter. Without a cap, the "
             "form becomes a way of writing to a lot of people at once — "
             "even with the confirmation, we do not want that.",
    )
    guests_see_intake = fields.Boolean(
        string="Guests see the form answers",
        default=False,
        help="The calendar event description repeats the requester's "
             "answers, and that description goes out in the invitation "
             "received by ALL the attendees. Unticked, the answers are "
             "removed from the description as soon as an additional guest "
             "is confirmed: what the requester wrote is not necessarily "
             "the others' business.",
    )

    intake_field_ids = fields.One2many(
        "appointment.intake.field",
        "type_id",
        string="Intake form fields",
    )
    email_schedule_ids = fields.One2many(
        "appointment.email.schedule",
        "type_id",
        string="Scheduled emails",
    )
    requires_recording_consent = fields.Boolean(
        string="Ask for recording consent",
        default=True,
        help="Shows a separate checkbox for consent to recording and AI "
             "transcription. Required for meetings processed by the "
             "Meeting Processor (automatic meeting report). Turn it off "
             "for short technical appointments (Synchro 2FA, support) "
             "where nothing is recorded.",
    )
    recording_notice_id = fields.Many2one(
        "privacy.notice",
        string="Recording consent notice",
        domain="[('purpose_id.code', 'in', ['recording', 'recording_audio'])]",
        help="Law 25 notice used when recording consent is asked for.",
    )
    offers_newsletter_signup = fields.Boolean(
        string="Offer the newsletter signup",
        default=True,
        help="Shows an OPTIONAL checkbox (not pre-ticked) to subscribe to "
             "the Blue Fox newsletter. Turn it off on support "
             "appointments where it would be tacky (Synchro 2FA, etc.).",
    )
    newsletter_notice_id = fields.Many2one(
        "privacy.notice",
        string="Newsletter consent notice",
        domain="[('purpose_id.code', '=', 'marketing')]",
        help="CASL/Law 25 notice used when the newsletter signup is offered.",
    )
    sends_intake_acknowledgement = fields.Boolean(
        string="Send an acknowledgement",
        default=False,
        help="Sends an email as soon as the form is submitted (before the "
             "slot is chosen). Gives the requester a written trace + a "
             "link to resume the selection if they closed the tab, and "
             "provides time-stamped proof of consent for audit purposes. "
             "Off by default, to be turned on by hand type by type when "
             "the acknowledgement is useful.",
    )
    public_url = fields.Char(
        string="Public URL",
        compute="_compute_public_url",
        help="The full link to share. Active only when the type is published.",
    )

    # --- Ventilation du délai de modification du cœur (champ surchargé) ---
    # Le cœur utilise un seul champ pour DEUX comportements distincts. On les
    # sépare : `modifications_deadline` conserve le rôle de PLANCHER DE
    # DISPONIBILITÉ (préavis minimum avant réservation, lu tel quel par
    # `_get_available_slots` du cœur), et le nouveau
    # `modification_lock_hours` pilote le VERROU DE MODIFICATION/ANNULATION
    # (voir ResourceBooking._compute_is_overdue, surchargé). On garde
    # required/default du cœur sur le champ existant pour ne rien casser.
    modifications_deadline = fields.Float(
        string="Minimum notice before booking (hours)",
        required=True,
        default=24,
        help="Prevents booking a slot that is too close: no slot is "
             "offered within this number of hours from now. E.g. 2 = no "
             "availability in the next 2 hours.",
    )
    modification_lock_hours = fields.Float(
        string="Deadline for changes/cancellation (hours)",
        default=2.0,
        help="Past this deadline before the appointment, the client can "
             "no longer change or cancel it themselves (only a manager "
             "can); a booking that is not confirmed is cancelled "
             "automatically.",
    )

    @api.depends("slug")
    def _compute_public_url(self):
        base = self.env["ir.config_parameter"].sudo().get_param("web.base.url", "")
        for record in self:
            record.public_url = (
                f"{base}/appointment/{record.slug}" if record.slug else ""
            )

    _sql_constraints = [  # noqa: RUF012 — forme attendue par l'ORM
        (
            "slug_unique",
            "UNIQUE(slug)",
            "The URL slug must be unique.",
        ),
    ]

    @api.onchange("name")
    def _onchange_name_set_slug(self):
        for record in self:
            if record.name and not record.slug:
                record.slug = self._generate_slug(record.name)

    @api.model_create_multi
    def create(self, vals_list):
        for vals in vals_list:
            if vals.get("is_public") and not vals.get("slug") and vals.get("name"):
                vals["slug"] = self._generate_slug(vals["name"])
        records = super().create(vals_list)
        for record in records:
            if record.is_public and not record.email_schedule_ids:
                record._create_default_email_schedules()
        return records

    def write(self, vals):
        result = super().write(vals)
        if vals.get("is_public"):
            for record in self:
                if not record.email_schedule_ids:
                    record._create_default_email_schedules()
        return result

    def _create_default_email_schedules(self):
        """Create default email schedules for a public booking type.

        The 48h/2h/1h pre-reminders are intentionally absent : keeping a
        single 24h-before reminder avoids spamming the booker. Three
        post-meeting touchpoints stay on by design (immediate thanks,
        +1h check-in, +2h summary).
        """
        self.ensure_one()
        Schedule = self.env["appointment.email.schedule"]
        defaults = [
            ("before", 24, "bf_appointment.mail_template_reminder_1d"),
            ("after", 0, "bf_appointment.mail_template_followup_immediate"),
            ("after", 1, "bf_appointment.mail_template_followup_1h"),
            ("after", 2, "bf_appointment.mail_template_followup_2h"),
        ]
        for trigger, hours, xmlid in defaults:
            template = self.env.ref(xmlid, raise_if_not_found=False)
            if template:
                Schedule.create({
                    "type_id": self.id,
                    "trigger": trigger,
                    "hours": hours,
                    "template_id": template.id,
                })

    @api.model
    def _generate_slug(self, name):
        r"""Generate a URL-friendly slug from name.

        ⚠️ Les accents sont REPLIÉS, pas conservés. `\w` est unicode en
        Python 3 : « Rencontre découverte » sortait `rencontre-découverte`,
        donc une adresse publique accentuée, qui se recopie mal, se cite mal
        dans un courriel et se pourcent-encode dès qu'elle passe par un client
        de messagerie. Les slugs déjà en service ne bougent pas — cette
        méthode ne sert qu'à en fabriquer de nouveaux.

        ⚠️ L'unicité se vérifie avec `active_test=False`. La contrainte SQL
        `UNIQUE(slug)`, elle, ne connaît pas l'archivage : chercher sans ce
        contexte laissait choisir un slug déjà porté par un type ARCHIVÉ, et
        l'erreur ressortait en violation de contrainte au moment d'enregistrer,
        au lieu d'un suffixe silencieux.
        """
        slug = unicodedata.normalize("NFKD", name or "")
        slug = "".join(c for c in slug if not unicodedata.combining(c))
        slug = slug.lower().strip()
        slug = re.sub(r"[^a-z0-9\s-]", "", slug)
        slug = re.sub(r"[-\s]+", "-", slug)
        slug = slug.strip("-")
        # Un nom entièrement hors alphabet latin ne doit pas rendre une adresse
        # vide : la contrainte d'unicité s'en chargerait, mais en levant.
        slug = slug or "rendez-vous"
        # Ensure uniqueness
        base_slug = slug
        counter = 1
        Type = self.with_context(active_test=False)
        while Type.search_count([("slug", "=", slug)]):
            slug = f"{base_slug}-{counter}"
            counter += 1
        return slug

    def action_view_public_page(self):
        """Open the public appointment page for this type."""
        self.ensure_one()
        return {
            "type": "ir.actions.act_url",
            "url": f"/appointment/{self.slug}",
            "target": "new",
        }

    # ------------------------------------------------------------------
    # Lot d'ouverture (2.40.0) — surface stable pour les modules satellites
    #
    # `bf_appointment` ne connaît AUCUN de ses satellites : rien dans cette
    # section ne référence un modèle enfant, ni par un champ typé, ni par un
    # import. Un champ relationnel vers un modèle d'un autre module est une
    # dépendance DURE, résolue au chargement du registre, et le défaut ne se
    # voit que sur une installation neuve. Voir la note du même nom dans
    # `resource_booking.py` (bf_source_ref).
    # ------------------------------------------------------------------

    def _bf_candidate_slots(self, start_dt, end_dt, tz=None, limit=0,
                            combination=None):
        """Grille des créneaux libres de CE TYPE, sans réservation persistée.

        `resource.booking._get_available_slots` est une méthode d'instance :
        elle a besoin d'une réservation portant le type, la durée et la
        combinaison de ressources. Un appelant qui veut seulement *proposer*
        des créneaux (un sondage de disponibilités, un courriel de démarchage)
        n'a pas de réservation à créer, et n'en veut surtout pas : elle
        occuperait le créneau et déclencherait les courriels.

        On passe donc par un enregistrement EN MÉMOIRE (`new()`), jamais écrit
        en base. `_get_intervals` gère déjà ce cas : `self.id` d'un `NewId` est
        faux, la méthode retombe sur `booking_id = -1` et aucune réservation
        n'est exclue du calcul.

        :param start_dt: datetime aware, début de la fenêtre
        :param end_dt: datetime aware, fin de la fenêtre
        :param tz: nom de fuseau pour le regroupement par jour local. À
            défaut, le fuseau d'affichage habituel du demandeur.
        :param limit: nombre maximal de créneaux rendus (0 = tous). Les
            créneaux sont rendus en ordre chronologique, donc une limite
            garde les plus proches.
        :param combination: restreindre le calcul à CETTE combinaison de
            ressources, au lieu de l'union de toutes celles du type. Un
            satellite qui offre une page par objet réservable (une adresse à
            visiter, un local) en a besoin : sans elle, la grille répond pour
            n'importe laquelle des combinaisons du type, donc pour n'importe
            quelle autre adresse.
        :return: liste de datetimes aware, triée.
        """
        self.ensure_one()
        booking = self.env["resource.booking"].new({
            "type_id": self.id,
            "duration": self.duration,
        })
        if combination:
            # `combination_id` sur l'enregistrement en mémoire suffit :
            # `_get_intervals` le lit avant de retomber sur les combinaisons
            # du type.
            booking.combination_id = combination
        if tz:
            booking = booking.with_context(tz=tz)
        grid = booking._get_available_slots(start_dt, end_dt)
        slots = sorted(slot for day_slots in grid.values() for slot in day_slots)
        return slots[:limit] if limit else slots

    def _bf_create_booking(self, start, partners=None, vals=None, confirm=True):
        """Crée une réservation pour ce type depuis une source externe.

        Point d'entrée unique pour tout module qui aboutit à un rendez-vous
        sans passer par le formulaire public : le sondage de disponibilités à
        sa clôture, un lien unique, une reprise depuis le CRM. L'appelant
        obtient une réservation qui a suivi exactement le même chemin qu'une
        réservation publique — événement d'agenda, jeton d'accès, salle visio,
        rappels programmés — sans avoir à réimplémenter la séquence.

        Les notifications de création sont supprimées comme dans le
        contrôleur public : ce sont les gabarits du module qui écrivent aux
        participants, pas le fil de discussion d'Odoo.

        :param start: datetime naïf UTC, début du rendez-vous
        :param partners: recordset res.partner des demandeurs
        :param vals: valeurs additionnelles (name, location, duration, user_id…)
        :param confirm: confirmer immédiatement (défaut) ou laisser en attente
        :return: la réservation créée
        """
        self.ensure_one()
        Booking = self.env["resource.booking"].sudo().with_context(
            no_mail_to_attendees=True,
            mail_create_nolog=True,
            mail_create_nosubscribe=True,
            tracking_disable=True,
            mail_notrack=True,
        )
        partners = partners or self.env["res.partner"]
        organizer = (vals or {}).get("user_id")
        booking_vals = {
            "type_id": self.id,
            "partner_ids": [(6, 0, partners.ids)],
            "start": start,
        }
        if not organizer:
            booking_vals["user_id"] = self.env.user.id
        if partners and "name" not in (vals or {}):
            booking_vals["name"] = Booking._bf_build_title(
                self,
                partner=partners[0],
                booker_name=partners[0].name,
                lang=partners[0].lang or self.env.user.lang,
            )
        booking_vals.update(vals or {})
        if start:
            self._bf_assert_slot_available(start, booking_vals.get("duration"))
        booking = Booking.create(booking_vals)
        booking._portal_ensure_token()
        if confirm:
            # Ce chemin n'a AUCUNE page à montrer : le sondage se clôt tout
            # seul, le satellite tourne dans un cron. Les consentements
            # manquants partent en demande par courriel depuis
            # `action_confirm`, accroche unique des quatre chemins.
            booking.action_confirm()
        return booking

    def _bf_assert_slot_available(self, start, duration=None):
        """Refuse une heure qui n'est pas réellement réservable.

        ⚠️ Le contrôle doit avoir lieu AVANT la création, et pas après.

        Le cœur affecte la combinaison de ressources par un calcul sur `start`.
        Hors des disponibilités, ce calcul ne trouve rien et la réservation
        naît sans ressource. Vérifier après coup ne marche pas : lire
        `combination_id` déclenche le recalcul, donc la validation du cœur, qui
        lève une `ValidationError` avant qu'on ait pu dire quoi que ce soit —
        et l'enregistrement corrompu reste dans la transaction pour exploser
        plus loin, sur une opération sans rapport. Constaté au QA du
        2026-08-19 : le message pointait une création de calendrier, à des
        centaines de lignes de l'appel fautif.
        """
        self.ensure_one()
        import pytz
        heures = duration or self.duration or 1.0
        debut = start if start.tzinfo else pytz.utc.localize(start)
        fin = debut + timedelta(hours=heures + 1)
        offerts = {
            c.astimezone(pytz.utc).replace(tzinfo=None)
            for c in self._bf_candidate_slots(debut, fin)
        }
        nu = start.replace(tzinfo=None) if start.tzinfo else start
        if nu not in offerts:
            raise UserError(_(
                "No resource is available on %(quand)s for \"%(type)s\". "
                "Go through _bf_candidate_slots() to get a time that is "
                "really bookable.",
                quand=nu, type=self.display_name,
            ))

    def _bf_create_onetime_link(self, partner, guests=None, expires_in_days=14,
                                single_use=True, vals=None):
        """Fabrique un lien de réservation personnel et rend la réservation.

        Point d'entrée unique : l'assistant, le compositeur de courriel et la
        fiche de contact passent tous par ici. Sans ça, trois copies de la même
        séquence divergeraient au premier ajustement.

        Pas de `start` : c'est tout l'objet du lien, la personne choisit son
        créneau. On ne passe donc pas par `_bf_create_booking`, dont le
        garde-fou porte justement sur l'heure demandée.
        """
        self.ensure_one()
        if not self.is_public:
            raise UserError(_(
                "Type \"%s\" is not publicly reachable: the slot-picking "
                "page would refuse the link. Tick \"Public page "
                "reachable\" on the type, and leave \"List on the landing "
                "page\" unticked so that it stays reserved for this link.",
                self.display_name,
            ))
        Booking = self.env["resource.booking"].with_context(
            no_mail_to_attendees=True,
            mail_create_nolog=True,
            mail_create_nosubscribe=True,
            tracking_disable=True,
            mail_notrack=True,
        )
        participants = partner | (guests or self.env["res.partner"])
        booking_vals = {
            "type_id": self.id,
            "partner_ids": [(6, 0, participants.ids)],
            "user_id": self.env.user.id,
            "name": Booking._bf_build_title(
                self, partner=partner, booker_name=partner.name,
                lang=partner.lang or self.env.user.lang,
            ),
            "bf_source": "onetime",
            "link_single_use": single_use,
        }
        if expires_in_days:
            booking_vals["link_expires_at"] = (
                fields.Datetime.now() + timedelta(days=expires_in_days))
        booking_vals.update(vals or {})
        booking = Booking.create(booking_vals)
        booking._portal_ensure_token()
        return booking
