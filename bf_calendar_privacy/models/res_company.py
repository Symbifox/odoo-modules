from odoo import fields, models

MODE_LEGACY = "legacy"
MODE_NOTICE = "notice"


class ResCompany(models.Model):
    _inherit = "res.company"

    # ⚠️ Déclaré À L'IDENTIQUE dans `bf_appointment` : aucun des deux modules ne
    # dépend de l'autre, et les deux lisent ce nom. Le changer ici le change
    # là-bas.
    bf_recording_consent_mode = fields.Selection(
        selection=[
            (MODE_LEGACY, "Ask for consent (as before)"),
            (MODE_NOTICE, "Notice in the invitation and refusal link"),
        ],
        string="Recording of meetings: consent mode",
        default=MODE_LEGACY,
        required=True,
        help="Ask for consent: guests are asked to agree to the recording (a "
             "checkbox when booking, two buttons on the invitation page). "
             "Notice and refusal link: the invitation informs the guest, a "
             "personal link lets them refuse, and going ahead without refusing "
             "is recorded as an implied consent once the meeting has started.",
    )
