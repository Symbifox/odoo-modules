from odoo import api, fields, models

from .notice_parts import PART_INVITATION, PART_REFUSAL, notice_part


class ResConfigSettings(models.TransientModel):
    _inherit = "res.config.settings"

    bf_recording_consent_mode = fields.Selection(
        related="company_id.bf_recording_consent_mode", readonly=False,
    )
    bf_recording_notice_status = fields.Char(
        string="Recording notice",
        compute="_compute_bf_recording_notice_status",
        help="What the notice mode would show today: the sealed notice version "
             "and the parts found in it.",
    )

    @api.depends("company_id")
    def _compute_bf_recording_notice_status(self):
        Event = self.env["calendar.event"]
        for settings in self:
            company = settings.company_id or self.env.company
            notice = Event._bf_recording_notice(company)
            version = notice.current_version_id
            if not version:
                settings.bf_recording_notice_status = self.env._(
                    "No recording notice with a current version: the notice mode "
                    "cannot inform anyone.")
                continue
            missing = [
                label for part, label in (
                    (PART_INVITATION, self.env._("invitation text")),
                    (PART_REFUSAL, self.env._("refusal page text")),
                ) if not notice_part(version.body, part, "")[0]
            ]
            if missing:
                settings.bf_recording_notice_status = self.env._(
                    "%(notice)s, version %(version)s: missing %(parts)s. The notice "
                    "mode stays off until the current version carries them.",
                    notice=notice.display_name, version=version.version,
                    parts=", ".join(missing))
            else:
                settings.bf_recording_notice_status = self.env._(
                    "%(notice)s, version %(version)s: invitation text and refusal "
                    "page text found.",
                    notice=notice.display_name, version=version.version)

    @api.model
    def default_get(self, fields_list):
        """La page Paramètres est bâtie par `onchange` : un champ calculé que
        `default_get` ne rend pas y est semé à `False` et ne se calcule jamais
        à l'affichage. On le rend donc ici."""
        values = super().default_get(fields_list)
        if "bf_recording_notice_status" in fields_list:
            settings = self.new({"company_id": self.env.company.id})
            values["bf_recording_notice_status"] = settings.bf_recording_notice_status
        return values
