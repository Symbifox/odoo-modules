from odoo import _, api, fields, models
from odoo.exceptions import UserError
from odoo.tools import email_normalize


class WorkChoices(models.TransientModel):
    _inherit = "bf.work.choices"

    digest_enabled = fields.Boolean(string="In my daily digest", compute="_compute_enabled")
    digest_covered = fields.Boolean(string="A daily digest reaches me", compute="_compute_enabled")
    digest_moved = fields.Boolean(string="My address changed", compute="_compute_enabled")

    @api.model
    def _bf_state(self):
        state = super()._bf_state()
        me = self.env["res.users"].browse(self.env.uid)
        Digest = self.env["bf.work.digest"]
        choice = Digest.search([("user_id", "=", me.id)], limit=1)
        state["digest_enabled"] = bool(choice)
        state["digest_moved"] = bool(choice) and not Digest._bf_same_address(choice, me)
        # Does a daily digest reach this person at all, as the sending picks its recipients
        # (template, company, active accounts)? Otherwise the choice has no effect.
        state["digest_covered"] = any(user.id == me.id for user, _config
                                      in self.env["daily.digest.config"].sudo()._resolve_recipients())
        return state

    def action_digest_on(self):
        if not self._bf_enabled("hours"):
            raise UserError(_("Turn on “Propose my hours” first: the digest shows your hours."))
        if not email_normalize(self.env["res.users"].browse(self.env.uid).sudo().email or ""):
            raise UserError(_("Your account has no email address: the digest has nowhere to go."))
        Digest = self.env["bf.work.digest"]
        choice = Digest.search([("user_id", "=", self.env.uid)], limit=1)
        me = self.env["res.users"].browse(self.env.uid)
        if choice and not Digest._bf_same_address(choice, me):
            # Turned on again, to the address the person has now.
            choice.unlink()
            choice = Digest
        if not choice:
            Digest.create({"user_id": self.env.uid})
        return self._bf_page()

    def action_digest_off(self):
        self.env["bf.work.digest"].search([("user_id", "=", self.env.uid)]).unlink()
        return self._bf_page()
