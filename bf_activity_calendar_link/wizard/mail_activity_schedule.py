from odoo import api, fields, models


class MailActivitySchedule(models.TransientModel):
    _inherit = "mail.activity.schedule"

    calendar_event_id = fields.Many2one(
        "calendar.event",
        string="Calendar event",
        help="Link this activity to an existing calendar event",
    )
    calendar_event_start = fields.Datetime(
        related="calendar_event_id.start",
        string="Start",
    )
    calendar_event_stop = fields.Datetime(
        related="calendar_event_id.stop",
        string="End",
    )
    calendar_event_location = fields.Char(
        related="calendar_event_id.location",
        string="Location",
    )
    calendar_event_sync_source = fields.Selection(
        related="calendar_event_id.x_sync_source",
        string="Sync source",
    )

    calendar_event_day = fields.Date(
        string="Event day filled in",
        help="Technical: the deadline last filled in from the event, so that "
        "changing the assignee recomputes it without touching a date chosen "
        "by hand.",
    )

    @api.onchange("calendar_event_id", "activity_user_id", "activity_type_id")
    def _onchange_calendar_event_id(self):
        if self.calendar_event_id:
            # Dates qu'on peut remplacer : vide, aujourd'hui, celle que le type
            # d'activité propose d'office (aujourd'hui + son délai) ou le jour
            # déjà rempli depuis l'événement. Jamais une date choisie à la main.
            replaceable = {
                False,
                fields.Date.context_today(self),
                self.calendar_event_day,
            }
            if self.activity_type_id:
                replaceable.add(self.activity_type_id._get_date_deadline())
            if self.calendar_event_id.start and self.date_deadline in replaceable:
                day = self.calendar_event_id._bf_day_for_user(
                    self.activity_user_id or self.env.user
                )
                self.date_deadline = day
                self.calendar_event_day = day
            if not self.summary:
                self.summary = self.calendar_event_id.name

    def _action_schedule_activities(self):
        activities = super()._action_schedule_activities()
        if self.calendar_event_id and activities:
            activities.write({"calendar_event_id": self.calendar_event_id.id})
        return activities
