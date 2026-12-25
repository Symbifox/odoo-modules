from odoo import _, api, fields, models
from odoo.exceptions import ValidationError

from . import _sms_text


class AppointmentEmailSchedule(models.Model):
    _name = "appointment.email.schedule"
    _description = "Appointment Email Schedule"
    _order = "trigger desc, hours"

    type_id = fields.Many2one(
        "resource.booking.type",
        string="Appointment type",
        required=True,
        ondelete="cascade",
    )
    trigger = fields.Selection(
        [("before", "Before the appointment"), ("after", "After the appointment")],
        string="Trigger",
        required=True,
    )
    hours = fields.Float(
        string="Delay (hours)",
        required=True,
        help="The number of hours before/after the appointment.",
    )
    channel = fields.Selection(
        [
            ("email", "Email"),
            ("sms", "SMS"),
            ("both", "Email + SMS"),
        ],
        string="Channel",
        required=True,
        default="email",
        help="\"SMS\" requires a known number for the requester; failing "
             "that, email automatically takes over, so a reminder is "
             "never lost. \"Email + SMS\" sends both.",
    )
    template_id = fields.Many2one(
        "mail.template",
        string="Email template",
        required=True,
        domain="[('model_id.model', '=', 'resource.booking')]",
        help="Always required, including on an SMS channel: it is the "
             "safety net when the SMS cannot go out.",
    )
    sms_body = fields.Char(
        string="SMS message",
        help="One segment only, 150 characters max, GSM-7 alphabet. The "
             "appointment fields are inserted with {{ object.… }}, e.g. "
             "{{ object.type_id.name }}.",
    )
    bf_only_if_unconfirmed = fields.Boolean(
        string="Only without attendance confirmation",
        default=False,
        help="When ticked, this send is skipped once the requester has "
             "already confirmed their attendance. Meant for notices to "
             "the organizer: being told that nobody has answered, without "
             "receiving an email for every appointment already confirmed.",
    )
    active = fields.Boolean(string="Active", default=True)
    name = fields.Char(compute="_compute_name", store=True)

    @api.depends("trigger", "hours", "channel")
    def _compute_name(self):
        for rec in self:
            # 18.0.3.4.0 : nom écrit dans la langue de qui le calcule (la source est anglaise).
            avant = rec.trigger == "before"
            if rec.hours >= 24:
                quand = f"{rec.hours / 24:g}"
                nom = _("%s day(s) before", quand) if avant else _("%s day(s) after", quand)
            else:
                quand = f"{rec.hours:g}"
                nom = _("%sh before", quand) if avant else _("%sh after", quand)
            if rec.channel == "sms":
                nom = _("%s (SMS)", nom)
            elif rec.channel == "both":
                nom = _("%s (email + SMS)", nom)
            rec.name = nom

    @api.constrains("channel", "sms_body")
    def _check_sms_body(self):
        """An SMS channel must carry a body VoIP.ms will actually accept.

        Screened here rather than at send time because the cron only learns
        of a refusal as a bare ``False``, long after the author has moved on.
        """
        for rec in self:
            if rec.channel in ("sms", "both"):
                if not (rec.sms_body or "").strip():
                    raise ValidationError(_(
                        "An SMS channel requires an SMS message."
                    ))
                error = _sms_text.check(rec.sms_body, rec.env)
                if error:
                    raise ValidationError(error)
