from odoo import models


class ResUsers(models.Model):
    _inherit = "res.users"

    def bf_action_my_startpages(self):
        """Open the calling user's own start pages, from My Preferences."""
        action = self.env["ir.actions.act_window"]._for_xml_id(
            "bf_startpage.action_bf_startpage_mine"
        )
        # Always the caller's rows, whatever record the button was pressed on.
        action["domain"] = [("user_id", "=", self.env.uid)]
        action["context"] = {"default_user_id": self.env.uid}
        return action
