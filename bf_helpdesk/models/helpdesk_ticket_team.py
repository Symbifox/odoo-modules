import re

from odoo import _, api, fields, models
from odoo.tools import is_html_empty as html_is_empty


def _format_hour(value, en=False):
    """8.5 → « 8 h 30 » ; en anglais, « 8:30 a.m. ». 17.0 → « 17 h », « 5 p.m. »."""
    hours = int(value)
    minutes = int(round((value - hours) * 60))
    if minutes == 60:
        hours, minutes = hours + 1, 0
    if en:
        suffix = "a.m." if hours < 12 else "p.m."
        h12 = hours % 12 or 12
        return f"{h12}:{minutes:02d} {suffix}" if minutes else f"{h12} {suffix}"
    return f"{hours} h {minutes:02d}" if minutes else f"{hours} h"


# Les courriels et le portail parlent la langue du client ; ce module est
# écrit en français, et l'anglais ne peut pas passer par un .po (le français
# occupe la case source). Les phrases montrées au client ont donc leurs deux
# versions ici.
_DAYS = {
    "fr": ["lundi", "mardi", "mercredi", "jeudi", "vendredi", "samedi", "dimanche"],
    "en": ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"],
}


class HelpdeskTicketTeam(models.Model):
    _inherit = "helpdesk.ticket.team"

    slug = fields.Char(
        string="Short URL (slug)",
        copy=False,
        index=True,
        help="URL slug of the public support form: /support/<slug>.",
    )

    public_form_enabled = fields.Boolean(
        string="Public form enabled",
        default=False,
        help="Opens the /support/<short address> form: a visitor without "
             "an account can submit a request there.",
    )
    public_form_intro_html = fields.Html(
        string="Public form introduction",
        sanitize=True,
        help="Optional introduction text, shown above the public form.",
    )
    public_form_success_html = fields.Html(
        string="Public form confirmation message",
        sanitize=True,
    )

    hour_bank_id = fields.Many2one(
        comodel_name="hour.bank.client",
        string="Hour bank",
        help="The customer's hour bank. The team's tickets show its "
             "balance and deduct logged hours from it, through the "
             "project linked to this bank.",
        groups="base.group_user",
    )
    hour_bank_alert_threshold_hours = fields.Float(
        string="Low balance threshold (h)",
        default=5.0,
        groups="base.group_user",
    )

    ntfy_critical_enabled = fields.Boolean(
        string="ntfy alert for critical tickets",
        default=False,
        help="Sends a priority ntfy alert when a team ticket is created "
             "or moves to Very High priority.",
        groups="base.group_user",
    )
    ntfy_priority_threshold = fields.Selection(
        selection=[
            ("2", "High"),
            ("3", "Very High"),
        ],
        string="Minimum priority for ntfy",
        default="3",
        groups="base.group_user",
    )

    public_form_url = fields.Char(
        string="Public form URL",
        compute="_compute_public_form_url",
    )

    # --- CSAT survey ---
    csat_survey_id = fields.Many2one(
        comodel_name="survey.survey",
        string="CSAT survey",
        domain="[('active', '=', True)]",
        help="Survey sent automatically when a request of this team is closed.",
    )

    # --- Satisfaction v2 (18.0.4.7.0) ---
    # « survey » garde l'ancien envoi par survey.survey, immédiat à la
    # fermeture ; « native » est le sondage d'une question de bf_helpdesk.
    csat_mode = fields.Selection(
        [
            ("none", "No survey"),
            ("native", "One-question survey"),
            ("survey", "Survey (Surveys app)"),
        ],
        string="Satisfaction",
        default="none",
        required=True,
    )
    csat_delay_hours = fields.Integer(
        string="Send after (h)",
        default=24,
        help="Delay between closing and sending. A ticket reopened in the "
             "meantime is not surveyed. 0 = at closing.",
    )
    csat_expiry_days = fields.Integer(
        string="Response accepted for (days)", default=28,
    )
    csat_ces_enabled = fields.Boolean(
        string="Effort question (CES)",
        help="Adds “The team made it easy for me” to the response page, "
             "optional for the customer.",
    )
    csat_followup_user_id = fields.Many2one(
        "res.users", string="Negative rating follow-up",
        domain="[('share', '=', False)]",
        help="Receives the follow-up activity for a rating of 1 or 2. "
             "Empty = the ticket's agent.",
        groups="base.group_user",
    )

    # --- SLA ---
    sla_response_hours = fields.Float(
        string="SLA — First response (h)",
        default=0.0,
        help="Maximum time before the first response. 0 = no SLA.",
    )
    sla_resolve_hours = fields.Float(
        string="SLA — Resolution (h)",
        default=0.0,
        help="Maximum time before the ticket is closed. 0 = no SLA.",
    )
    sla_calendar_id = fields.Many2one(
        comodel_name="resource.calendar",
        string="Business hours (SLA)",
        default=lambda self: self.env.company.resource_calendar_id,
        help="Deadlines are counted in business hours of this schedule, "
             "taking holidays into account. Empty = calendar hours, 24 "
             "hours a day.",
    )

    # --- Accusé de réception, tous canaux (18.0.4.7.0) ---
    # Remplace `public_form_auto_ack`, qui ne couvrait que /support/<slug>.
    # Une équipe existante garde ce qu'elle avait (le canal Web si l'accusé
    # était coché) : la migration ne met aucun nouveau courriel en route.
    ack_channel_ids = fields.Many2many(
        comodel_name="helpdesk.ticket.channel",
        relation="helpdesk_team_ack_channel_rel",
        column1="team_id",
        column2="channel_id",
        string="Acknowledgement for",
        help="Channels whose new tickets receive an acknowledgement, once "
             "per ticket. Empty = no acknowledgement. Empty by default, "
             "even for a new team: nothing is sent without configuration.",
    )
    ack_notice_html = fields.Html(
        string="Temporary notice",
        sanitize=True,
        translate=True,
        help="Added to the acknowledgement, for example to announce "
             "longer response times during holidays.",
    )
    ack_notice_until = fields.Date(
        string="Notice shown until",
        help="Last day the temporary notice is added. Empty = no end.",
    )
    business_hours_text = fields.Char(
        string="Hours announced to the customer",
        translate=True,
        help="For example “Monday to Friday, 8:30 a.m. to 5 p.m.”. Empty "
             "= summary taken from the team's business hours.",
    )

    # --- Relances d'un billet en attente du client ---
    # Désactivées par défaut : les activer met des courriels en route.
    reminder_enabled = fields.Boolean(
        string="Remind the waiting customer",
        default=False,
        help="Two automatic reminders for a ticket waiting on the "
             "customer, then its announced closing. A reply from the "
             "customer stops everything.",
    )
    reminder_first_days = fields.Integer(
        string="First reminder after (days)", default=3,
        help="Business days if the team has business hours.",
    )
    reminder_second_days = fields.Integer(
        string="Second reminder after (days)", default=4,
    )
    reminder_close_days = fields.Integer(
        string="Close after (days)", default=3,
    )
    reminder_close_stage_id = fields.Many2one(
        comodel_name="helpdesk.ticket.stage",
        string="Closing stage",
        domain="[('closed', '=', True)]",
        help="Stage the ticket moves to when there is no reply after both "
             "reminders. Empty = the agent gets an activity instead.",
    )

    business_hours_summary = fields.Char(
        string="Announced hours",
        compute="_compute_business_hours_summary",
    )
    ack_notice_active = fields.Boolean(
        string="Temporary notice active",
        compute="_compute_ack_notice_active",
    )

    @api.model
    def _default_ack_channels(self):
        channels = self.env["helpdesk.ticket.channel"]
        for xmlid in (
            "helpdesk_mgmt.helpdesk_ticket_channel_web",
            "helpdesk_mgmt.helpdesk_ticket_channel_email",
        ):
            channels |= self.env.ref(xmlid, raise_if_not_found=False) or channels
        return channels

    @api.depends("ack_notice_html", "ack_notice_until")
    def _compute_ack_notice_active(self):
        today = fields.Date.context_today(self)
        for team in self:
            until = team.ack_notice_until
            team.ack_notice_active = bool(
                not html_is_empty(team.ack_notice_html)
                and (not until or until >= today)
            )

    @api.depends(
        "business_hours_text",
        "sla_calendar_id.two_weeks_calendar",
        "sla_calendar_id.attendance_ids",
    )
    @api.depends_context("lang")
    def _compute_business_hours_summary(self):
        for team in self:
            team.business_hours_summary = team._business_hours_summary()

    def _business_hours_summary(self):
        """L'horaire annoncé : le texte saisi, sinon un résumé du calendrier.

        Le résumé prend, pour chaque jour, la première arrivée et le dernier
        départ (la pause du midi ne s'annonce pas), puis regroupe les jours
        consécutifs qui ont les mêmes heures. Un horaire en semaines paires
        et impaires ne se résume pas : on n'annonce rien plutôt que le faux.
        """
        self.ensure_one()
        if self.business_hours_text:
            return self.business_hours_text
        calendar = self.sla_calendar_id
        if not calendar or calendar.two_weeks_calendar:
            return ""
        spans = {}
        for att in calendar.attendance_ids:
            if att.day_period == "lunch" or att.display_type:
                continue
            day = int(att.dayofweek)
            start, end = spans.get(day, (att.hour_from, att.hour_to))
            spans[day] = (min(start, att.hour_from), max(end, att.hour_to))
        if not spans:
            return ""
        en = (self.env.lang or "").startswith("en")
        days = _DAYS["en" if en else "fr"]
        groups = []
        for day in sorted(spans):
            if groups and groups[-1][1] == day - 1 and groups[-1][2] == spans[day]:
                groups[-1][1] = day
            else:
                groups.append([day, day, spans[day]])
        parts = []
        for first, last, (start, end) in groups:
            # Phrases entières : les noms de jours et le format de l'heure
            # suivent la langue, la tournure passe par le catalogue.
            hours = {"start": _format_hour(start, en), "end": _format_hour(end, en)}
            if first == last:
                parts.append(self.env._(
                    "%(day)s, %(start)s to %(end)s", day=days[first], **hours))
            else:
                parts.append(self.env._(
                    "%(first)s to %(last)s, %(start)s to %(end)s",
                    first=days[first], last=days[last], **hours))
        return ("; " if en else " ; ").join(parts)

    # --- Auto-tag rules ---
    auto_tag_rule_ids = fields.One2many(
        comodel_name="helpdesk.auto.tag.rule",
        inverse_name="team_id",
        string="Auto-tag rules",
        groups="base.group_user",
    )

    public_form_tag_ids = fields.Many2many(
        comodel_name="helpdesk.ticket.tag",
        relation="helpdesk_team_public_form_tag_rel",
        column1="team_id",
        column2="tag_id",
        string="Public form tags",
        help="Tags offered as a selector on the public form. The visitor "
             "picks one, which is applied to the ticket. Often used for a "
             "'Department' selector (e.g. Management, Operations, "
             "Finance, HR, Admin, Other).",
    )
    public_form_tag_label = fields.Char(
        string="Tag choice label",
        default=lambda self: self.env._("Department"),
        help="Label shown above the tag selector on the public form.",
    )
    public_form_tag_required = fields.Boolean(
        string="Tag choice required",
        default=False,
    )

    @api.depends("slug", "public_form_enabled")
    def _compute_public_form_url(self):
        base_url = self.env["ir.config_parameter"].sudo().get_param("web.base.url", "")
        for team in self:
            if team.public_form_enabled and team.slug:
                team.public_form_url = f"{base_url}/support/{team.slug}"
            else:
                team.public_form_url = False

    @api.model_create_multi
    def create(self, vals_list):
        for vals in vals_list:
            # Une équipe créée avec un sondage survey garde ce mode.
            if vals.get("csat_survey_id") and "csat_mode" not in vals:
                vals["csat_mode"] = "survey"
            if not vals.get("slug") and vals.get("name"):
                vals["slug"] = self._slugify(vals["name"])
        teams = super().create(vals_list)
        teams._ensure_unique_slugs()
        return teams

    def write(self, vals):
        if vals.get("name") and not vals.get("slug"):
            # Une équipe sans adresse courte en reçoit une tirée du nom ; les
            # autres s'écrivent normalement. L'ancien code rendait True sans rien
            # écrire pour elles : renommer une équipe ne faisait rien, et les
            # autres valeurs du même enregistrement étaient perdues.
            sans_slug = self.filtered(lambda t: not t.slug)
            for team in sans_slug:
                super(HelpdeskTicketTeam, team).write(
                    dict(vals, slug=self._slugify(vals.get("name"))))
            reste = self - sans_slug
            res = super(HelpdeskTicketTeam, reste).write(vals) if reste else True
            if sans_slug:
                sans_slug._ensure_unique_slugs()
            return res
        res = super().write(vals)
        if "slug" in vals:
            self._ensure_unique_slugs()
        return res

    @staticmethod
    def _slugify(value):
        value = (value or "").lower().strip()
        value = re.sub(r"[^a-z0-9]+", "-", value)
        return value.strip("-") or False

    def _ensure_unique_slugs(self):
        for team in self:
            if not team.slug:
                continue
            dup = self.search([
                ("slug", "=", team.slug),
                ("id", "!=", team.id),
            ], limit=1)
            if dup:
                team.slug = f"{team.slug}-{team.id}"
