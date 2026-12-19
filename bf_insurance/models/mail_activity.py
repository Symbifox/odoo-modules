from odoo import models
from odoo.tools import SQL


class MailActivity(models.Model):
    _inherit = "mail.activity"

    def action_archive(self):
        res = super().action_archive()
        self._bf_insurance_release_links()
        return res

    def _bf_insurance_activity_links(self):
        """(model, field) of every insurance reminder link to an activity. A
        bridge that adds one extends this list."""
        return [
            ("bf.insurance.policy", "renewal_activity_id"),
            ("bf.insurance.certificate", "reminder_activity_id"),
            ("bf.insurance.certificate.issued", "reminder_activity_id"),
            ("bf.insurance.certificate.issued", "obtain_activity_id"),
            ("bf.insurance.subcontract", "end_activity_id"),
        ]

    def _bf_insurance_release_links(self):
        """A done activity whose type keeps done activities is archived, not
        deleted: a reminder link still pointing to it would read as a reminder
        in progress and block the next one. Empty those links."""
        if not self:
            return
        for model_name, fname in self._bf_insurance_activity_links():
            Model = self.env[model_name]
            # A link still waiting in the write buffer would come back after.
            Model.flush_model([fname])
            self.env.cr.execute(
                SQL(
                    "UPDATE %s SET %s = NULL WHERE %s IN %s",
                    SQL.identifier(Model._table),
                    SQL.identifier(fname),
                    SQL.identifier(fname),
                    tuple(self.ids),
                )
            )
            Model.invalidate_model([fname])
