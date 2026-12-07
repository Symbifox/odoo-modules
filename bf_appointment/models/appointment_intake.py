from odoo import _, api, fields, models
from odoo.exceptions import ValidationError


class AppointmentIntakeField(models.Model):
    _name = "appointment.intake.field"
    _description = "Appointment Intake Form Field"
    _order = "sequence, id"

    type_id = fields.Many2one(
        "resource.booking.type",
        string="Type de rendez-vous",
        required=True,
        ondelete="cascade",
    )
    name = fields.Char(string="Libellé", required=True, translate=True)
    field_type = fields.Selection(
        [
            ("text", "Texte"),
            ("textarea", "Texte (multiligne)"),
            ("email", "Courriel"),
            ("phone", "Téléphone"),
            ("number", "Nombre"),
            ("select", "Liste déroulante"),
        ],
        string="Type de champ",
        default="text",
        required=True,
    )
    required = fields.Boolean(string="Obligatoire", default=False)
    placeholder = fields.Char(string="Texte indicatif", translate=True)
    select_options = fields.Text(
        string="Options (une par ligne)",
        help="Pour les listes déroulantes, saisir une option par ligne.",
    )
    sequence = fields.Integer(default=10)
    # 18.0.3.2.0 : la réponse à ce champ devient le lien de visio de la
    # rencontre. Faux par défaut : aucun champ existant ne change de rôle.
    is_meeting_link = fields.Boolean(
        string="Lien de visio du demandeur",
        default=False,
        help="La réponse à ce champ, une adresse https, devient le lien de "
             "visioconférence de la rencontre, à la place de celui du fournisseur "
             "du type. Champ laissé vide : le lien habituel.",
    )

    @api.constrains("is_meeting_link", "field_type", "type_id")
    def _check_meeting_link_field(self):
        for field in self.filtered("is_meeting_link"):
            if field.field_type != "text":
                raise ValidationError(_(
                    "Le champ « %s » sert de lien de visio du demandeur : son "
                    "type doit être « Texte ».", field.name))
            autres = self.search_count([
                ("type_id", "=", field.type_id.id),
                ("is_meeting_link", "=", True),
                ("id", "!=", field.id),
            ])
            if autres:
                raise ValidationError(_(
                    "Un seul champ par type de rendez-vous peut servir de lien "
                    "de visio du demandeur."))


class AppointmentIntakeAnswer(models.Model):
    _name = "appointment.intake.answer"
    _description = "Appointment Intake Form Answer"

    booking_id = fields.Many2one(
        "resource.booking",
        string="Réservation",
        required=True,
        ondelete="cascade",
    )
    field_id = fields.Many2one(
        "appointment.intake.field",
        string="Champ",
        required=True,
        ondelete="cascade",
    )
    value = fields.Text(string="Réponse")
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
