from odoo import _, api, fields, models
from odoo.exceptions import ValidationError


class AppointmentIntakeField(models.Model):
    _name = "appointment.intake.field"
    _description = "Appointment Intake Form Field"
    _order = "sequence, id"

    type_id = fields.Many2one(
        "resource.booking.type",
        string="Appointment type",
        required=True,
        ondelete="cascade",
    )
    name = fields.Char(string="Label", required=True, translate=True)
    field_type = fields.Selection(
        [
            ("text", "Text"),
            ("textarea", "Text (multiline)"),
            ("email", "Email"),
            ("phone", "Phone"),
            ("number", "Number"),
            ("select", "Dropdown"),
        ],
        string="Field type",
        default="text",
        required=True,
    )
    required = fields.Boolean(string="Mandatory", default=False)
    placeholder = fields.Char(string="Placeholder text", translate=True)
    select_options = fields.Text(
        string="Options (one per line)",
        help="For dropdowns, enter one option per line.",
    )
    sequence = fields.Integer(default=10)
    # 18.0.3.2.0 : la réponse à ce champ devient le lien de visio de la
    # rencontre. Faux par défaut : aucun champ existant ne change de rôle.
    is_meeting_link = fields.Boolean(
        string="Requester's meeting link",
        default=False,
        help="The answer to this field, an https address, becomes the "
             "meeting's video call link, in place of the one from the "
             "type's provider. Field left empty: the usual link.",
    )

    @api.constrains("is_meeting_link", "field_type", "type_id")
    def _check_meeting_link_field(self):
        for field in self.filtered("is_meeting_link"):
            if field.field_type != "text":
                raise ValidationError(_(
                    "Field \"%s\" serves as the requester's meeting link: "
                    "its type must be \"Text\".", field.name))
            autres = self.search_count([
                ("type_id", "=", field.type_id.id),
                ("is_meeting_link", "=", True),
                ("id", "!=", field.id),
            ])
            if autres:
                raise ValidationError(_(
                    "Only one field per appointment type can serve as the "
                    "requester's meeting link."))


class AppointmentIntakeAnswer(models.Model):
    _name = "appointment.intake.answer"
    _description = "Appointment Intake Form Answer"

    booking_id = fields.Many2one(
        "resource.booking",
        string="Booking",
        required=True,
        ondelete="cascade",
    )
    field_id = fields.Many2one(
        "appointment.intake.field",
        string="Field",
        required=True,
        ondelete="cascade",
    )
    value = fields.Text(string="Answer")
    field_name = fields.Char(related="field_id.name", string="Question")

    # La description de l'événement d'agenda est construite à partir de ces
    # réponses (`resource.booking._bf_meeting_description`). Elle est posée à la
    # synchro de l'événement ; une réponse écrite ou corrigée après coup doit
    # donc la rafraîchir elle-même, sinon l'agenda garde l'ancien texte.

    @api.model_create_multi
    def create(self, vals_list):
        answers = super().create(vals_list)
        answers.booking_id._bf_sync_meeting_description()
        return answers

    def write(self, vals):
        bookings = self.booking_id
        result = super().write(vals)
        (bookings | self.booking_id)._bf_sync_meeting_description()
        return result

    def unlink(self):
        bookings = self.booking_id
        result = super().unlink()
        bookings.exists()._bf_sync_meeting_description()
        return result
