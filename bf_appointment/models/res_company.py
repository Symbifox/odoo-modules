from odoo import fields, models


# No brand is built in. A company that sets nothing sends its appointment e-mails
# under its own name, its own website and the logo its own Odoo serves; its
# privacy and terms links appear only once it sets its own (see the templates).
# Only neutral values keep a default: colours, and example.com placeholders that
# nobody can mistake for a real address.
_BF_DEFAULT_PRIMARY = "#714B67"
_BF_DEFAULT_DARK = "#212529"
_BF_DEFAULT_SUPPORT_EMAIL = "service@example.com"
_BF_DEFAULT_SUPPORT_PHONE = "+15555555555"
_BF_DEFAULT_SUPPORT_PHONE_DISPLAY = "555-555-5555"


class ResCompany(models.Model):
    _inherit = "res.company"

    appointment_quick_link_type_id = fields.Many2one(
        "resource.booking.type",
        string="Type for quick links",
        domain="[('is_public', '=', True)]",
        help="The type used by the \"Appointment link\" button of the "
             "email composer and of the contact record. Without this "
             "setting, the button takes the first listed public type — "
             "which works, but choosing explicitly avoids surprises.",
    )

    appointment_brand_name = fields.Char(
        string="Brand name (appointments)",
        help="The name shown in the appointment emails (subject, signatures).",
    )
    appointment_brand_logo_url = fields.Char(
        string="Logo URL (appointments)",
        help="The public URL of the logo embedded in the appointment "
             "emails. It has to be reachable without authentication.",
    )
    appointment_brand_website_url = fields.Char(
        string="Brand website (appointments)",
        help="The address the email logo points to.",
    )
    appointment_brand_primary = fields.Char(
        string="Brand primary colour (appointments)",
        default=_BF_DEFAULT_PRIMARY,
        help="Colour (hex) of the accents (buttons, links) on the "
             "appointment pages and emails.",
    )
    appointment_brand_dark = fields.Char(
        string="Brand dark colour (appointments)",
        default=_BF_DEFAULT_DARK,
        help="Colour (hex) of the dark headers/footers of the appointment "
             "emails.",
    )
    appointment_brand_support_email = fields.Char(
        string="Support email (appointments)",
        default=_BF_DEFAULT_SUPPORT_EMAIL,
        help="Contact email shown in the appointment emails for client "
             "questions.",
    )
    appointment_brand_support_phone = fields.Char(
        string="Support phone (E.164 format)",
        default=_BF_DEFAULT_SUPPORT_PHONE,
        help="Phone in E.164 format (e.g. +15145551212), used in tel: links.",
    )
    appointment_brand_support_phone_display = fields.Char(
        string="Support phone (display)",
        default=_BF_DEFAULT_SUPPORT_PHONE_DISPLAY,
        help="Phone in readable format (e.g. 514-555-1212) shown to readers.",
    )
    appointment_brand_privacy_url = fields.Char(
        string="Privacy policy URL (appointments)",
        help="The privacy policy URL shown in the email footers and on "
             "the public form.",
    )
    appointment_brand_terms_url = fields.Char(
        string="Terms of use URL (appointments)",
        help="The terms of use URL shown in the email footers.",
    )
    appointment_brand_tagline = fields.Char(
        string="Brand tagline (appointments)",
        help="Short tagline shown under the brand name in the email footers.",
    )
    # 18.0.3.1.0 : la case d'enregistrement décrivait en dur une chaîne précise
    # (« transcrite localement à Montréal, votre voix ne quitte pas notre
    # infrastructure »), fausse chez une organisation qui enregistre autrement.
    # Vide, le texte d'origine reste; rempli, il le remplace mot pour mot.
    appointment_recording_consent_fr = fields.Text(
        string="Recording checkbox (French)",
        help="Text of the \"I agree the meeting may be recorded\" "
             "checkbox on the booking pages. Empty: default text (local "
             "transcription). The \"Details\" link to the privacy policy "
             "is added after it.",
    )
    appointment_recording_consent_en = fields.Text(
        string="Recording checkbox (English)",
        help="Same text, for the pages in English. Empty: the French text "
             "above if it is filled in, otherwise the default text.",
    )
