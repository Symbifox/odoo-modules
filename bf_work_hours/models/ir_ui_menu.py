from odoo import api, models

from .tools import impersonating

SHARED_MENU = "bf_work_hours.menu_bf_work_shared"


class IrUiMenu(models.Model):
    _inherit = "ir.ui.menu"

    @api.model
    def load_menus(self, debug):
        """"Shared with me" only for someone a colleague shares their days with.

        A convenience, not a guard: the record rules decide what is read. Filtered
        AFTER Odoo's cache of the menus, which is per user: inside it, the menus of
        someone impersonating the person would be those the person loaded, and would
        tell whether a colleague shares with them. Under an impersonation the menu
        stays, as it always did. Nothing to clear when a share changes: each load
        asks again.
        """
        menus = super().load_menus(debug)
        menu = self.env.ref(SHARED_MENU, raise_if_not_found=False)
        if not menu or menu.id not in menus or impersonating() \
                or self.env["bf.work.share"].sudo()._bf_owner_ids_for(self.env.uid):
            return menus
        # 🔴 A copy: the dict returned is the cache itself, shared by every request of the user.
        menus = dict(menus)
        parent = menus.get(menu.parent_id.id)
        if parent:
            menus[menu.parent_id.id] = dict(parent, children=[c for c in parent["children"] if c != menu.id])
        del menus[menu.id]
        return menus
