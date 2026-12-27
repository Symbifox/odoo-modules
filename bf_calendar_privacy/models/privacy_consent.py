"""Ce qu'un refus d'enregistrement porte en plus : le choix fait, et la rencontre.

Deux champs posés par le pont sur `privacy.consent`, sans rien changer à
`privacy_consent` lui-même. Ils vivent sur le consentement parce que c'est lui
qui porte le dernier mot de la personne : le choix se lit là où le refus se lit.
"""

from odoo import fields, models

CHOICE_NO_REPORT = "no_report"
CHOICE_MANUAL_REPORT = "manual_report"
CHOICE_UNSPECIFIED = "unspecified"
REFUSAL_CHOICES = (CHOICE_NO_REPORT, CHOICE_MANUAL_REPORT)


class PrivacyConsent(models.Model):
    _inherit = "privacy.consent"

    bf_recording_refusal_choice = fields.Selection(
        selection=[
            (CHOICE_NO_REPORT, "No meeting report"),
            (CHOICE_MANUAL_REPORT, "Meeting report written by hand"),
        ],
        string="Choice made when refusing the recording",
        copy=False,
        readonly=True,
        help="What the person chose when refusing the recording of a meeting. "
             "Empty when the refusal was given elsewhere, without a choice.",
    )
    bf_recording_event_id = fields.Many2one(
        comodel_name="calendar.event",
        string="Meeting of the decision",
        ondelete="set null",
        copy=False,
        readonly=True,
        index="btree_not_null",
        help="The meeting on whose invitation page, or during which, this "
             "decision about the recording was recorded.",
    )
