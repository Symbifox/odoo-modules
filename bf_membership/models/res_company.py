from odoo import fields, models


class ResCompany(models.Model):
    """Les réglages vivent sur la société : un regroupement qui tient plusieurs
    sociétés dans la même base peut renouveler dans l'une et pas dans l'autre.

    🔴 Tout est éteint d'office. Installer le module ne doit envoyer aucun
    courriel à personne, et importer une liste non plus.
    """

    _inherit = "res.company"

    membership_auto_renewal = fields.Boolean(
        string="Prepare renewals",
        help="Creates the membership for the next period, to pay, a few "
             "days before the due date (lead time set per category).",
    )
    membership_reminders = fields.Boolean(
        string="Send renewal reminders",
    )
    membership_reminder_first_days = fields.Integer(string="First "
                                                           "reminder "
                                                           "(days before)", default=30)
    membership_reminder_second_days = fields.Integer(string="Second "
                                                            "reminder "
                                                            "(days before)", default=7)
